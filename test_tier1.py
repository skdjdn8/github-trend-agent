"""Tier1 元数据层离线测试:GraphQL 构造/解析、REST 回退、快照历史与 v30/a/pulse。"""
import os
import tempfile
import unittest
from datetime import datetime, timezone

import github_api
import metrics
import pipeline
import storage
import tiers

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


class TestGraphqlBuildAndParse(unittest.TestCase):
    def test_build_query_aliases_and_escaping(self):
        query, alias_map = tiers.build_graphql_query(["a/b", 'weird"owner/repo'])
        self.assertEqual(alias_map, {"r0": "a/b", "r1": 'weird"owner/repo'})
        self.assertIn('r0: repository(owner: "a", name: "b")', query)
        self.assertIn('weird\\"owner', query)                 # json 转义
        self.assertIn("stargazerCount", query)
        self.assertIn("primaryLanguage", query)
        with self.assertRaises(ValueError):
            tiers.build_graphql_query(["no-slash"])
        with self.assertRaises(ValueError):
            tiers.build_graphql_query([])

    def test_parse_response_normalizes_and_tolerates_partial_failure(self):
        alias_map = {"r0": "a/one", "r1": "a/two", "r2": "a/missing"}
        payload = {
            "data": {
                "r0": {
                    "databaseId": 123, "nameWithOwner": "a/one", "description": "d",
                    "url": "https://github.com/a/one", "createdAt": "2026-12-01T00:00:00Z",
                    "pushedAt": "2026-12-20T00:00:00Z", "stargazerCount": 500, "forkCount": 3,
                    "isFork": False, "primaryLanguage": {"name": "Rust"},
                    "licenseInfo": {"spdxId": "MIT"},
                    "repositoryTopics": {"nodes": [{"topic": {"name": "cli"}}, {"topic": {"name": "rust"}}]},
                },
                "r1": None,
            },
            "errors": [{"message": "Could not resolve repository", "path": ["r1"]}],
        }
        res = tiers.parse_graphql_response(payload, alias_map)
        self.assertEqual(len(res["repos"]), 1)
        repo = res["repos"][0]
        self.assertEqual(repo["full_name"], "a/one")
        self.assertEqual(repo["language"], "Rust")
        self.assertEqual(repo["stargazers_count"], 500)
        self.assertEqual(repo["forks_count"], 3)
        self.assertEqual(repo["topics"], ["cli", "rust"])
        self.assertEqual(repo["license"], "MIT")
        self.assertEqual(repo["_source"], "graphql")
        msgs = [e["message"] for e in res["errors"]]
        self.assertIn("Could not resolve repository", msgs)
        self.assertTrue(any(e.get("full_name") == "a/missing" for e in res["errors"]))

    def test_parse_invalid_payload(self):
        res = tiers.parse_graphql_response(None, {"r0": "a/b"})
        self.assertEqual(res["repos"], [])
        self.assertTrue(res["errors"])

    def test_tier1_graphql_batches_and_post_payload(self):
        calls = []
        def fake_post(url, token, payload):
            calls.append((url, token, payload))
            # 根据 query 里的别名构造响应
            import re
            owners = re.findall(r'r(\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\)', payload["query"])
            data = {}
            for alias_idx, owner, name in owners:
                data[f"r{alias_idx}"] = {
                    "databaseId": int(alias_idx) + 1, "nameWithOwner": f"{owner}/{name}",
                    "createdAt": "2026-12-01T00:00:00Z", "stargazerCount": 10,
                    "forkCount": 1, "isFork": False, "primaryLanguage": {"name": "Go"},
                }
            return {"data": data}
        res = tiers.tier1_graphql(["a/1", "a/2", "a/3"], "tok", post=fake_post, batch_size=2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], tiers.GRAPHQL_URL)
        self.assertEqual(calls[0][1], "tok")
        self.assertEqual(sorted(r["full_name"] for r in res["repos"]), ["a/1", "a/2", "a/3"])
        self.assertEqual(res["errors"], [])

    def test_tier1_fetch_token_uses_graphql_no_token_uses_rest(self):
        post_calls, rest_calls = [], []
        def fake_post(url, token, payload):
            post_calls.append(payload)
            return {"data": {"r0": {"nameWithOwner": "a/x", "createdAt": "2026-12-01T00:00:00Z",
                                    "stargazerCount": 1, "forkCount": 0, "isFork": False}}}
        def fake_rest(full, token):
            rest_calls.append(full)
            return {"full_name": full, "created_at": "2026-12-01T00:00:00Z",
                    "stargazers_count": 2, "forks_count": 0, "language": "Rust"}
        res1 = tiers.tier1_fetch(["a/x"], "tok", post=fake_post, fetch=fake_rest)
        self.assertEqual(len(post_calls), 1)
        self.assertEqual(rest_calls, [])
        self.assertEqual(res1["repos"][0]["stargazers_count"], 1)
        res2 = tiers.tier1_fetch(["a/y"], None, post=fake_post, fetch=fake_rest)
        self.assertEqual(len(post_calls), 1)
        self.assertEqual(rest_calls, ["a/y"])
        self.assertEqual(res2["repos"][0]["stargazers_count"], 2)

    def test_tier1_rest_aborts_on_rate_limit(self):
        calls = []
        def fake_rest(full, token):
            calls.append(full)
            if full == "a/1":
                raise github_api.GhError("限流", status=403, remaining="0")
            return {"full_name": full}
        res = tiers.tier1_rest(["a/1", "a/2", "a/3"], None, fetch=fake_rest)
        self.assertEqual(calls, ["a/1"])
        self.assertEqual(res["repos"], [])
        self.assertTrue(any(e.get("aborted") for e in res["errors"]))


class TestSnapshotsAndMetrics(unittest.TestCase):
    def test_compute_velocity_metrics(self):
        history = {
            "s30": {"stars": 100}, "s7": {"stars": 130}, "s3": {"stars": 160},
        }
        m = metrics.compute_velocity_metrics(200, history)
        self.assertAlmostEqual(m["v30"], 100 / 30)
        self.assertAlmostEqual(m["v7"], 10.0)
        self.assertAlmostEqual(m["a"], 3.0)
        self.assertAlmostEqual(m["pulse"], 0.4)

    def test_missing_history_returns_none_not_zero(self):
        m = metrics.compute_velocity_metrics(200, {})
        self.assertIsNone(m["v30"])
        self.assertIsNone(m["a"])
        self.assertIsNone(m["pulse"])
        # v30<=0 时 a 缺失
        m = metrics.compute_velocity_metrics(50, {"s30": {"stars": 100}, "s7": {"stars": 90}})
        self.assertLess(m["v30"], 0)
        self.assertIsNone(m["a"])
        # 无新增 stars 时 pulse 分母<=0 -> None
        m = metrics.compute_velocity_metrics(100, {"s30": {"stars": 100}, "s3": {"stars": 100}})
        self.assertIsNone(m["pulse"])

    def test_growth_rate(self):
        self.assertAlmostEqual(metrics.compute_growth_rate(15, 10), 0.5)
        self.assertIsNone(metrics.compute_growth_rate(15, None))
        self.assertIsNone(metrics.compute_growth_rate(None, 10))
        self.assertIsNone(metrics.compute_growth_rate(5, 0))

    def test_record_tier1_and_load_history_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            conn = storage.connect(os.path.join(td, "t.db"))
            storage.init_db(conn)
            try:
                rid = storage.upsert_repo(conn, {"full_name": "a/tool"})
                storage.write_snapshot(conn, rid, "2026-11-21", 100)
                storage.write_snapshot(conn, rid, "2026-12-14", 130)
                storage.write_snapshot(conn, rid, "2026-12-18", 160)
                rows = [{
                    "full_name": "a/tool", "id": 999, "language": "Rust", "description": "d",
                    "created_at": "2026-10-01T00:00:00Z", "stargazers_count": 200,
                    "forks_count": 7, "pushed_at": "2026-12-20T00:00:00Z", "topics": ["x"],
                }]
                ids = pipeline.record_tier1(conn, rows, NOW)
                self.assertEqual(ids["a/tool"], rid)
                repo = storage.get_repo(conn, "a/tool")
                self.assertEqual(repo["lang_bucket"], "Rust")
                self.assertEqual(repo["stars"], 200)
                snap = storage.get_snapshot(conn, rid, "2026-12-21")
                self.assertEqual(snap["stars"], 200)
                self.assertEqual(snap["meta"]["pushed_at"], "2026-12-20T00:00:00Z")
                histories = pipeline.load_histories(conn, rows, NOW)
                m = metrics.compute_velocity_metrics(200, histories["a/tool"])
                self.assertAlmostEqual(m["v30"], 100 / 30)
                self.assertAlmostEqual(m["pulse"], 0.4)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
