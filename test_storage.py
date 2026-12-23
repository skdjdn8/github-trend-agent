"""存储层离线单测:一律使用临时数据库,不触碰生产 DB。"""
import os
import tempfile
import unittest
from datetime import datetime, timezone

import storage

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "sub", "test.db")
        self.conn = storage.connect(self.db_path)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()


class TestSchema(TempDbCase):
    def test_init_is_idempotent_and_has_v5_tables(self):
        self.assertEqual(storage.schema_version(self.conn), storage.SCHEMA_VERSION)
        storage.init_db(self.conn)
        storage.init_db(self.conn)
        self.assertEqual(storage.schema_version(self.conn), storage.SCHEMA_VERSION)
        names = {
            r["name"] for r in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for t in ["repos", "snapshots", "picks", "labels", "market_signal_table",
                  "profiles", "scores", "runs"]:
            self.assertIn(t, names)

    def test_resolve_db_path_priority(self):
        self.assertEqual(storage.resolve_db_path("x.db", env={"TREND_AGENT_DB": "y.db"}), "x.db")

    def test_v4_drops_dead_repo_columns(self):
        # stock_tier / content_hash 已从 schema 移除(v4 迁移,含老库兼容)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(repos)").fetchall()}
        self.assertNotIn("stock_tier", cols)
        self.assertNotIn("content_hash", cols)
        self.assertIn("full_name", cols)
        self.assertEqual(storage.resolve_db_path(None, env={"TREND_AGENT_DB": "y.db"}), "y.db")
        default = storage.resolve_db_path(None, env={})
        self.assertTrue(default.endswith(os.path.join("data", "trend_agent.db")))


class TestReposAndSnapshots(TempDbCase):
    def test_repo_upsert_preserves_first_seen(self):
        rid = storage.upsert_repo(self.conn, {
            "full_name": "a/tool", "lang": "Rust", "stars": 100, "updated_at": "2026-12-20T00:00:00+00:00",
        })
        row = storage.get_repo(self.conn, "a/tool")
        self.assertEqual(row["id"], rid)
        self.assertEqual(row["first_seen_at"], "2026-12-20T00:00:00+00:00")
        rid2 = storage.upsert_repo(self.conn, {
            "full_name": "a/tool", "stars": 150, "updated_at": "2026-12-21T00:00:00+00:00",
        })
        self.assertEqual(rid, rid2)
        row = storage.get_repo(self.conn, "a/tool")
        self.assertEqual(row["stars"], 150)
        self.assertEqual(row["lang"], "Rust")                       # COALESCE 保留旧值
        self.assertEqual(row["first_seen_at"], "2026-12-20T00:00:00+00:00")
        self.assertEqual(row["last_seen_at"], "2026-12-21T00:00:00+00:00")

    def test_parameterized_sql_keeps_injection_literal(self):
        evil = "x'); DROP TABLE repos; --"
        storage.upsert_repo(self.conn, {"full_name": evil, "description": "d"})
        self.assertIsNotNone(storage.get_repo(self.conn, evil))
        self.assertIsNotNone(storage.get_repo(self.conn, evil))

    def test_snapshot_write_read_and_days_before(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/tool"})
        for d, stars in [("2026-11-21", 100), ("2026-12-14", 130), ("2026-12-18", 160),
                         ("2026-12-21", 200)]:
            storage.write_snapshot(self.conn, rid, d, stars, forks=5)
        snap = storage.get_snapshot(self.conn, rid, "2026-12-21")
        self.assertEqual(snap["stars"], 200)
        s30 = storage.get_snapshot_days_before(self.conn, rid, "2026-12-21", 30)
        s7 = storage.get_snapshot_days_before(self.conn, rid, "2026-12-21", 7)
        s3 = storage.get_snapshot_days_before(self.conn, rid, "2026-12-21", 3)
        self.assertEqual(s30["stars"], 100)
        self.assertEqual(s7["stars"], 130)
        self.assertEqual(s3["stars"], 160)
        # 重写同日 snapshot 是 upsert,不新增行
        storage.write_snapshot(self.conn, rid, "2026-12-21", 210)
        self.assertEqual(len(storage.list_snapshots(self.conn, rid)), 4)
        self.assertEqual(storage.get_snapshot(self.conn, rid, "2026-12-21")["stars"], 210)

    def test_snapshot_missing_tier2_is_null_not_zero(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/tool"})
        storage.write_snapshot(self.conn, rid, "2026-12-21", 10)
        snap = storage.get_snapshot(self.conn, rid, "2026-12-21")
        self.assertIsNone(snap["dependents"])
        self.assertIsNone(snap["downloads"])
        self.assertIsNone(snap["issue_close_rate"])
        storage.write_snapshot(self.conn, rid, "2026-12-21", 10, tier2={
            "dependents": 7, "dependents_source": "github_html", "downloads": 300,
            "unique_contributors": 4, "issue_close_rate": 0.5,
        })
        snap = storage.get_snapshot(self.conn, rid, "2026-12-21")
        self.assertEqual(snap["dependents"], 7)
        self.assertEqual(snap["dependents_source"], "github_html")
        self.assertEqual(snap["tier2"]["unique_contributors"], 4)

    def test_load_repo_history(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/tool"})
        storage.write_snapshot(self.conn, rid, "2026-11-21", 100, tier2={"dependents": 10})
        storage.write_snapshot(self.conn, rid, "2026-12-14", 130)
        storage.write_snapshot(self.conn, rid, "2026-12-18", 160)
        storage.write_snapshot(self.conn, rid, "2026-12-20", 190, tier2={"dependents": 14})
        storage.write_snapshot(self.conn, rid, "2026-12-21", 200, tier2={"dependents": 20})
        h = storage.load_repo_history(self.conn, rid, "2026-12-21")
        self.assertEqual(h["s30"]["stars"], 100)
        self.assertEqual(h["s7"]["stars"], 130)
        self.assertEqual(h["s3"]["stars"], 160)
        self.assertEqual(h["adoption_prev"]["date"], "2026-12-20")
        self.assertEqual(h["adoption_prev"]["dependents"], 14)

    def test_no_history_returns_none(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/new"})
        storage.write_snapshot(self.conn, rid, "2026-12-21", 50)
        h = storage.load_repo_history(self.conn, rid, "2026-12-21")
        self.assertIsNone(h["s30"])
        self.assertIsNone(h["s7"])
        self.assertIsNone(h["s3"])
        self.assertIsNone(h["adoption_prev"])


class TestMarketPicksLabelsProfiles(TempDbCase):
    def test_market_signal_upsert_and_import_preserve_fields(self):
        seed = {
            "Rust": {"level": "rising", "source": "人工快照", "updated_at": "2026-12-20"},
            "PHP": {"level": "declining", "source": "人工快照", "updated_at": "2026-12-20"},
        }
        self.assertEqual(storage.import_market_signals(self.conn, seed), 2)
        got = storage.get_market_signals(self.conn)
        self.assertEqual(got["Rust"]["level"], "rising")
        self.assertEqual(got["Rust"]["source"], "人工快照")
        self.assertEqual(got["Rust"]["updated_at"], "2026-12-20")
        storage.upsert_market_signal(self.conn, "Rust", "neutral", "manual", "2026-12-21")
        got = storage.get_market_signals(self.conn)
        self.assertEqual(got["Rust"], {"level": "neutral", "source": "manual", "updated_at": "2026-12-21"})
        self.assertEqual(got["PHP"]["level"], "declining")

    def test_picks_labels_profiles(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/tool"})
        storage.add_pick(self.conn, rid, "2026-12-21", reason="r1", verdict="unknown", channel="unknown")
        storage.add_pick(self.conn, rid, "2026-12-21", reason="r2", verdict="unknown", channel="unknown")
        picks = storage.list_picks(self.conn, "2026-12-21")
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["reason"], "r2")
        self.assertEqual(picks[0]["full_name"], "a/tool")
        storage.add_label(self.conn, rid, "2026-12-21", "up", dwell_ms=1200, source="cli")
        storage.add_label(self.conn, rid, "2026-12-21", "down", dwell_ms=300, source="cli")
        labels = storage.list_labels(self.conn, repo_id=rid)
        self.assertEqual([l["feedback"] for l in labels], ["up", "down"])
        storage.set_profile(self.conn, "prefs", {"lang": ["Rust"]})
        self.assertEqual(storage.get_profile(self.conn, "prefs"), {"lang": ["Rust"]})
        self.assertIsNone(storage.get_profile(self.conn, "missing"))

    def test_score_and_run_records(self):
        rid = storage.upsert_repo(self.conn, {"full_name": "a/tool"})
        storage.write_score(self.conn, rid, "2026-12-21", {
            "v30": 2.0, "a": 1.5, "pulse": 0.6, "growth": 0.8,
            "adoption_growth": 0.3, "community": 0.1, "pulse_penalty": 0.7,
            "trend_score": 0.45, "is_proxy": True, "detail": {"note": "proxy"},
        })
        scores = storage.list_scores(self.conn, "2026-12-21")
        self.assertEqual(len(scores), 1)
        self.assertEqual(scores[0]["is_proxy"], 1)
        self.assertEqual(scores[0]["detail"], {"note": "proxy"})
        rid_run = storage.record_run(self.conn, "t0", "t1", "offline", "ok", {"n": 1})
        self.assertGreater(rid_run, 0)


if __name__ == "__main__":
    unittest.main()
