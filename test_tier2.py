"""Tier2 深挖离线测试:fixture 解析、缺失分支、dependents 适配器、预算。"""
import base64
import os
import tempfile
import unittest
from datetime import datetime, timezone

import adapters
import github_api
import pipeline
import storage
import tier2

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


def make_fetch(mapping, errors=None):
    """按 URL 子串路由的假 fetch;errors: {子串: 异常}。"""
    errors = errors or {}
    calls = []
    def fetch(url, token):
        calls.append(url)
        for sub, exc in errors.items():
            if sub in url:
                raise exc
        for sub, payload in mapping.items():
            if sub in url:
                return payload
        raise github_api.GhError("404 Not Found", status=404)
    fetch.calls = calls
    return fetch


class TestTier2Fetchers(unittest.TestCase):
    def test_contributors_and_commits(self):
        fetch = make_fetch({"/contributors": [{"login": "a"}, {"login": "b"}, {"login": "c"}],
                            "/commits": [{"sha": "1"}, {"sha": "2"}]})
        self.assertEqual(tier2.fetch_contributors("a/r", None, fetch)["value"], 3)
        self.assertEqual(tier2.fetch_commits("a/r", None, NOW, fetch)["value"], 2)
        self.assertIn("since=", fetch.calls[1])
        # 空列表是有效 0
        fetch0 = make_fetch({"/contributors": [], "/commits": []})
        self.assertEqual(tier2.fetch_contributors("a/r", None, fetch0)["value"], 0)
        # 错误是缺失,不是 0
        fetch_err = make_fetch({}, {"/contributors": github_api.GhError("boom", status=500)})
        res = tier2.fetch_contributors("a/r", None, fetch_err)
        self.assertEqual(res["status"], "missing")
        self.assertIsNone(res["value"])

    def test_issues_close_rate_and_response_hours(self):
        issues = [
            {"state": "closed", "created_at": "2026-12-01T00:00:00Z", "closed_at": "2026-12-01T10:00:00Z"},
            {"state": "closed", "created_at": "2026-12-02T00:00:00Z", "closed_at": "2026-12-02T20:00:00Z"},
            {"state": "open", "created_at": "2026-12-03T00:00:00Z", "closed_at": None},
            {"state": "closed", "created_at": "2026-12-03T00:00:00Z", "closed_at": "2026-12-03T01:00:00Z",
             "pull_request": {"url": "x"}},
        ]
        parsed = tier2.parse_issues(issues)
        self.assertEqual(parsed["issues_total"], 3)              # PR 被排除
        self.assertAlmostEqual(parsed["issue_close_rate"], 2 / 3)
        self.assertAlmostEqual(parsed["issue_response_hours"], 15.0)  # median(10, 20)
        # 0 issues -> rate/response 缺失而不是 0
        parsed0 = tier2.parse_issues([])
        self.assertEqual(parsed0["issues_total"], 0)
        self.assertIsNone(parsed0["issue_close_rate"])
        self.assertIsNone(parsed0["issue_response_hours"])

    def test_releases_downloads_and_readme(self):
        fetch = make_fetch({
            "/releases": [
                {"assets": [{"download_count": 10}, {"download_count": 20}]},
                {"assets": [{"download_count": 5}]},
                {"assets": []},
            ],
            "/readme": {"encoding": "base64",
                        "content": base64.b64encode("# Hello\n世界".encode()).decode()},
        })
        rel = tier2.fetch_releases("a/r", None, fetch)
        self.assertEqual(rel["release_count"], 3)
        self.assertEqual(rel["downloads"], 35)
        rd = tier2.fetch_readme("a/r", None, fetch)
        self.assertEqual(rd["readme_chars"], len("# Hello\n世界"))
        self.assertIn("Hello", rd["readme_excerpt"])
        # 404 -> missing
        fetch404 = make_fetch({}, {"/readme": github_api.GhError("404", status=404)})
        rd404 = tier2.fetch_readme("a/r", None, fetch404)
        self.assertEqual(rd404["status"], "missing")
        self.assertIsNone(rd404["value"])
        # releases 空列表有效 0
        empty_rel = tier2.fetch_releases("a/r", None, make_fetch({"/releases": []}))
        self.assertEqual(empty_rel["release_count"], 0)
        self.assertEqual(empty_rel["downloads"], 0)

    def test_pagination_follows_full_pages(self):
        # 第一页满 100 → 翻页;第二页不满 → 汇总 100+30=130,不截断
        calls = []
        def fetch(url, token):
            calls.append(url)
            if "page=2" in url:
                return [{"login": f"p2-{i}"} for i in range(30)]
            return [{"login": f"p1-{i}"} for i in range(100)]
        res = tier2.fetch_contributors("a/r", None, fetch)
        self.assertEqual(res["value"], 130)
        self.assertFalse(res["truncated"])
        self.assertEqual(len(calls), 2)

    def test_pagination_marks_truncated_at_cap(self):
        # 每页都满 100(max_pages=5)→ 计数 500 且标记 truncated
        def fetch(url, token):
            return [{"login": f"u{i}"} for i in range(100)]
        res = tier2.fetch_contributors("a/r", None, fetch)
        self.assertEqual(res["value"], 500)
        self.assertTrue(res["truncated"])

    def test_deep_dive_repo_surfaces_truncated_fields(self):
        def fetch(url, token):
            # contributors 翻页到上限截断,issues 正常
            if "/contributors" in url:
                return [{"login": f"u{i}"} for i in range(100)]
            if "/commits" in url:
                return []
            if "/issues" in url:
                return []
            if "/releases" in url:
                return []
            if "/readme" in url:
                return {"encoding": "base64", "content": base64.b64encode(b"x").decode()}
        d = tier2.deep_dive_repo("a/r", None, NOW, fetch=fetch,
                                 dependents_adapter=adapters.NullDependentsAdapter())
        self.assertIn("contributors", d["truncated_fields"])
        self.assertNotIn("issues", d["truncated_fields"])

    def test_releases_paginate_and_mark_truncated(self):
        # 第一页满 100 → 翻页;第二页不满 → 汇总 downloads,不截断
        calls = []
        def fetch(url, token):
            calls.append(url)
            if "page=2" in url:
                return [{"assets": [{"download_count": 100}]}]
            return [{"assets": [{"download_count": 1}]} for _ in range(100)]
        res = tier2.fetch_releases("a/r", None, fetch)
        self.assertEqual(res["downloads"], 200)        # 100×1 + 1×100
        self.assertEqual(res["release_count"], 101)
        self.assertFalse(res["truncated"])
        self.assertEqual(len(calls), 2)

    def test_deep_dive_missing_is_none_not_zero(self):
        fetch = make_fetch({}, {
            "/contributors": github_api.GhError("403", status=403),
            "/commits": github_api.GhError("403", status=403),
            "/issues": github_api.GhError("403", status=403),
            "/releases": github_api.GhError("403", status=403),
            "/readme": github_api.GhError("404", status=404),
        })
        d = tier2.deep_dive_repo("a/r", None, NOW, fetch=fetch,
                                 dependents_adapter=adapters.NullDependentsAdapter())
        for f in ["unique_contributors", "commits_30d", "issues_total", "issue_close_rate",
                  "issue_response_hours", "release_count", "downloads", "readme_chars",
                  "dependents"]:
            self.assertIsNone(d[f], f)
            self.assertIn(f, d["missing"])
        self.assertEqual(d["dependents_source"], "unavailable")
        self.assertTrue(d["errors"])

    def test_deep_dive_full_fixture(self):
        fetch = make_fetch({
            "/contributors": [{"login": "a"}, {"login": "b"}],
            "/commits": [{"sha": "1"}],
            "/issues": [
                {"state": "closed", "created_at": "2026-12-01T00:00:00Z", "closed_at": "2026-12-01T06:00:00Z"},
                {"state": "open", "created_at": "2026-12-02T00:00:00Z", "closed_at": None},
            ],
            "/releases": [{"assets": [{"download_count": 100}]}],
            "/readme": {"encoding": "base64", "content": base64.b64encode(b"readme").decode()},
        })
        class FakeAdapter:
            name = "fake"
            def configured(self): return True
            def fetch(self, full_name):
                return {"dependents": 42, "source": "fake", "available": True, "error": None}
        d = tier2.deep_dive_repo("a/r", None, NOW, fetch=fetch, dependents_adapter=FakeAdapter())
        self.assertEqual(d["unique_contributors"], 2)
        self.assertEqual(d["commits_30d"], 1)
        self.assertEqual(d["issues_total"], 2)
        self.assertEqual(d["issue_close_rate"], 0.5)
        self.assertEqual(d["issue_response_hours"], 6.0)
        self.assertEqual(d["release_count"], 1)
        self.assertEqual(d["downloads"], 100)
        self.assertEqual(d["readme_chars"], 6)
        self.assertEqual(d["dependents"], 42)
        self.assertEqual(d["missing"], [])

    def test_deep_dive_many_budget_and_limit(self):
        fetch = make_fetch({
            "/contributors": [{"login": "a"}], "/commits": [], "/issues": [], "/releases": [],
            "/readme": {"content": base64.b64encode(b"x").decode()},
        })
        logs = []
        out = tier2.deep_dive_many(["a/1", "a/2", "a/3"], None, NOW, limit=3, fetch=fetch,
                                   dependents_adapter=adapters.NullDependentsAdapter(),
                                   budget_calls=6, log=logs.append)
        self.assertEqual(list(out.keys()), ["a/1"])           # 5 次调用后预算不足
        self.assertTrue(any("预算用尽" in m for m in logs))
        out2 = tier2.deep_dive_many(["a/1", "a/2", "a/3"], None, NOW, limit=2, fetch=fetch,
                                    dependents_adapter=adapters.NullDependentsAdapter())
        self.assertEqual(list(out2.keys()), ["a/1", "a/2"])


class TestDependentsAdapters(unittest.TestCase):
    def test_null_adapter_unconfigured(self):
        a = adapters.NullDependentsAdapter()
        self.assertFalse(a.configured())
        res = a.fetch("a/r")
        self.assertIsNone(res["dependents"])
        self.assertFalse(res["available"])

    def test_get_adapter_enabled_only_with_gh_token(self):
        self.assertIsInstance(adapters.get_dependents_adapter(env={}), adapters.NullDependentsAdapter)
        a = adapters.get_dependents_adapter(env={"GH_TOKEN": "secret"})
        self.assertIsInstance(a, adapters.GitHubDependentsAdapter)
        self.assertTrue(a.configured())

    def test_tier2_persisted_into_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            conn = storage.connect(os.path.join(td, "t.db"))
            storage.init_db(conn)
            try:
                rows = [{"full_name": "a/r", "language": "Rust", "created_at": "2026-12-01T00:00:00Z",
                         "stargazers_count": 100, "forks_count": 1}]
                t2 = {"unique_contributors": 4, "commits_30d": 9, "issue_close_rate": 0.5,
                      "issue_response_hours": 12.0, "release_count": 1, "downloads": 300,
                      "dependents": 5, "dependents_source": "github_html", "readme_chars": 100,
                      "missing": [], "errors": {}}
                pipeline.record_tier1(conn, rows, NOW, tier2_by_name={"a/r": t2})
                snap = storage.get_snapshot(conn, 1, "2026-12-21")
                self.assertEqual(snap["dependents"], 5)
                self.assertEqual(snap["downloads"], 300)
                self.assertEqual(snap["issue_close_rate"], 0.5)
                self.assertEqual(snap["tier2"]["commits_30d"], 9)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
