"""离线自动化测试(纯 mock,不联网)。运行: python -m unittest -v"""
import io, os, json, email.message, unittest, urllib.error
from datetime import datetime, timezone, timedelta
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

import main

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)

def load_seed():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)

def make_http_error(code, reason="Error", headers=None, body=b"{}"):
    hdrs = email.message.Message()
    for k, v in (headers or {}).items():
        hdrs[k] = str(v)
    return urllib.error.HTTPError("https://api.github.com/test", code, reason, hdrs, io.BytesIO(body))

class FakeResp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode()
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def read(self, n=-1):
        return self._data

class TestGate(unittest.TestCase):
    def setUp(self):
        self.market = load_seed()

    def test_three_states(self):
        self.assertEqual(main.gate({"lang": "Rust"}, self.market, NOW), "pass")
        self.assertEqual(main.gate({"lang": "Java"}, self.market, NOW), "pass")      # neutral -> pass
        self.assertEqual(main.gate({"lang": "PHP"}, self.market, NOW), "fail")       # declining -> fail
        self.assertEqual(main.gate({"lang": "Zig"}, self.market, NOW), "unknown")    # 栈缺失 -> unknown
        self.assertEqual(main.gate({"lang": None}, self.market, NOW), "unknown")

    def test_stale_signal_becomes_unknown(self):
        m = {"Rust": {"level": "rising", "updated_at": "2026-11-01"}}                # 50d > 30d
        self.assertEqual(main.gate({"lang": "Rust"}, m, NOW), "unknown")
        m = {"Rust": {"level": "rising", "updated_at": "2026-11-21"}}                # 恰好 30d,未过期
        self.assertEqual(main.gate({"lang": "Rust"}, m, NOW), "pass")
        m = {"PHP": {"level": "declining", "updated_at": "2026-11-20"}}              # 31d 过期
        self.assertEqual(main.gate({"lang": "PHP"}, m, NOW), "unknown")
        m = {"Rust": {"level": "rising"}}                                            # 缺 updated_at
        self.assertEqual(main.gate({"lang": "Rust"}, m, NOW), "unknown")

    def test_forks_never_change_route(self):
        for lang, expected in [("Zig", "unknown"), ("PHP", "fail"), ("Rust", "pass")]:
            routes = {main.gate({"lang": lang, "forks": f}, self.market, NOW) for f in (0, 5, 100000)}
            self.assertEqual(routes, {expected}, f"{lang} 路由不应随 forks 变化")

    def test_seed_keys_are_language_level_not_bucket(self):
        # 同桶不共享信号:JS/TS 同桶,但 seed 只有 TypeScript
        self.assertEqual(main.lang_bucket("JavaScript"), "JS/TS")
        self.assertEqual(main.gate({"lang": "JavaScript"}, self.market, NOW), "unknown")
        self.assertEqual(main.gate({"lang": "TypeScript"}, self.market, NOW), "pass")
        # C/C++ 同桶,但 seed 只有 C++
        self.assertEqual(main.gate({"lang": "C"}, self.market, NOW), "unknown")
        self.assertEqual(main.gate({"lang": "C++"}, self.market, NOW), "pass")
        # PHP 必须 fail,Zig 必须 unknown
        self.assertEqual(main.gate({"lang": "PHP"}, self.market, NOW), "fail")
        self.assertEqual(main.gate({"lang": "Zig"}, self.market, NOW), "unknown")
        # 语言桶只用于 trend_score
        self.assertEqual(main.lang_bucket("PHP"), "其他")
        self.assertEqual(main.lang_bucket("C++"), "C/C++/系统")
        self.assertEqual(main.lang_bucket("Java"), "JVM")

class TestRateLimit(unittest.TestCase):
    def test_403_rate_limit_fails_fast_with_details(self):
        err = make_http_error(403, "rate limit exceeded",
                              {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1797852300"},
                              b'{"message":"API rate limit exceeded"}')
        sleeps = []
        with mock.patch.object(main.urllib.request, "urlopen", side_effect=err) as uo:
            with self.assertRaises(main.GhError) as cm:
                main.gh_get("https://api.github.com/search/repositories?q=x", None, sleep=sleeps.append)
        e = cm.exception
        self.assertEqual(e.status, 403)
        self.assertEqual(e.remaining, "0")
        self.assertIn("限流", str(e))
        self.assertIn("remaining=0", str(e))
        self.assertEqual(uo.call_count, 1)      # 限流不盲目重试
        self.assertEqual(sleeps, [])

    def test_tier0_search_filters_forks_and_excluded(self):
        items = [
            {"full_name": "a/awesome-rust", "description": "curated list", "fork": False},
            {"full_name": "b/interview-prep", "description": "questions", "fork": False},
            {"full_name": "c/forked-tool", "description": "tool", "fork": True},
            {"full_name": "d/good-tool", "description": "a fast parser", "fork": False},
        ]
        resp = {"total_count": 4, "items": items}
        out = io.StringIO()
        with mock.patch.object(main, "gh_get", return_value=resp), redirect_stdout(out):
            cands = main.tier0_search(None, NOW)
        self.assertEqual([c["full_name"] for c in cands], ["d/good-tool"])
        self.assertIn("total_count=4", out.getvalue())

    def test_tier0_search_propagates_rate_limit(self):
        err = make_http_error(403, "rate limit exceeded",
                              {"X-RateLimit-Remaining": "0"}, b'{"message":"API rate limit exceeded"}')
        with mock.patch.object(main.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(main.GhError) as cm:
                main.tier0_search(None, NOW)
        self.assertEqual(cm.exception.status, 403)

    def test_5xx_retries_then_succeeds(self):
        sleeps = []
        side = [make_http_error(502, "Bad Gateway"), FakeResp({"ok": 1})]
        with mock.patch.object(main.urllib.request, "urlopen", side_effect=side) as uo:
            data = main.gh_get("https://api.github.com/x", None, sleep=sleeps.append)
        self.assertEqual(data, {"ok": 1})
        self.assertEqual(uo.call_count, 2)
        self.assertEqual(len(sleeps), 1)

    def test_404_clear_error(self):
        err = make_http_error(404, "Not Found", body=b'{"message":"Not Found"}')
        with mock.patch.object(main.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(main.GhError) as cm:
                main.tier1_meta("no/such-repo", None)
        self.assertEqual(cm.exception.status, 404)
        self.assertIn("404", str(cm.exception))

    def test_main_tier0_rate_limited_returns_2(self):
        err = main.GhError("GitHub 限流 HTTP 403 rate limit exceeded: remaining=0 url=x",
                           status=403, remaining="0")
        out, errbuf = io.StringIO(), io.StringIO()
        # 隔离 GH_TOKEN/LLM_API_KEY:否则本机真实 token 会让 main 走 GraphQL 分支,破坏 mock 语义
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(main, "gh_rate_limit", return_value={"core": {}, "search": {}}), \
             mock.patch.object(main, "tier0_search", side_effect=err), \
             redirect_stdout(out), redirect_stderr(errbuf):
            rc = main.main([])
        self.assertEqual(rc, 2)
        self.assertIn("T0 粗筛失败", errbuf.getvalue())
        self.assertIn("remaining=0", errbuf.getvalue())

    def test_main_tier1_core_rate_limit_aborts_loop(self):
        err = main.GhError("GitHub 限流 HTTP 403: remaining=0", status=403, remaining="0")
        cands = [{"full_name": f"a/r{i}"} for i in range(3)]
        out, errbuf = io.StringIO(), io.StringIO()
        # 隔离 GH_TOKEN/LLM_API_KEY:否则本机真实 token 会让 main 走 GraphQL 分支,绕开被 mock 的 tier1_meta
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "LLM_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(main, "gh_rate_limit", return_value={"core": {}, "search": {}}), \
             mock.patch.object(main, "tier0_search", return_value=cands), \
             mock.patch.object(main, "tier1_meta", side_effect=err) as t1, \
             mock.patch.object(main.time, "sleep"), \
             redirect_stdout(out), redirect_stderr(errbuf):
            rc = main.main([])
        self.assertEqual(rc, 0)
        self.assertEqual(t1.call_count, 1)       # 遇 core 限流立即中止
        self.assertIn("中止 Tier1", errbuf.getvalue())

class TestTrendAndMock(unittest.TestCase):
    def test_age_bucket_boundaries(self):
        c = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(main.age_bucket(c, c + timedelta(days=30)), "0-30d")
        self.assertEqual(main.age_bucket(c, c + timedelta(days=31)), "30-90d")
        self.assertEqual(main.age_bucket(c, c + timedelta(days=90)), "30-90d")
        self.assertEqual(main.age_bucket(c, c + timedelta(days=91)), "90-180d")
        self.assertEqual(main.age_bucket(c, c + timedelta(days=181)), ">=180d")

    def test_trend_score_bucket_percentile(self):
        repos = [
            {"full_name": "a/one", "language": "Rust", "created_at": "2026-12-01T00:00:00Z",
             "stargazers_count": 100, "forks_count": 0},
            {"full_name": "a/two", "language": "Rust", "created_at": "2026-12-01T00:00:00Z",
             "stargazers_count": 500, "forks_count": 0},
        ]
        rows = main.trend_score(repos, NOW)
        by = {r["full_name"]: r for r in rows}
        self.assertLess(by["a/one"]["pct"], by["a/two"]["pct"])
        self.assertEqual(by["a/two"]["pct"], 1.0)

    def test_mock_end_to_end(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(["--mock"])
        text = out.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("统计(gate 标签分布): unknown=1 pass=3 fail=1", text)
        self.assertIn("今日热度榜", text)
        self.assertIn("fun/php-blog", text)
        self.assertIn("ziglang/zig", text)

if __name__ == "__main__":
    unittest.main()
