"""真实 GitHub 路径的本地回归:不联网、不调用真实 LLM、只用临时 DB。"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

import config
import main
import offline_fixtures
import storage


class RealPathPersistenceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "real.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        self.now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
        self.date = self.now.strftime("%Y-%m-%d")

    def tearDown(self):
        self._tmp.cleanup()

    def test_real_scan_persists_scores_and_generates_v5_daily(self):
        fx = offline_fixtures.build(self.now)
        names = ["tauri-apps/tauri", "ollama/ollama", "laravel/laravel"]
        rows = [fx["tier1_by_name"][n] for n in names]
        cands = [{"full_name": n} for n in names]
        cfg = config.AgentConfig(
            top_n=3, skip_tier2=True, db_path=self.db, report_dir=self.report_dir,
            daily_new_faces=2, daily_familiar=2, daily_explore=1,
        )
        env = dict(os.environ)
        env.pop("GH_TOKEN", None)
        env.pop("LLM_API_KEY", None)

        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(main, "gh_rate_limit", return_value={
                    "core": {"remaining": 10, "limit": 60, "reset": 0},
                    "search": {"remaining": 10, "limit": 10, "reset": 0},
                }), \
                mock.patch.object(main, "tier0_search", side_effect=lambda *a, **k: cands), \
                mock.patch.object(main.tiers, "select_candidates",
                                  side_effect=lambda items, top_n, now: items[:top_n]), \
                mock.patch.object(main.tiers, "quota_shortfalls", return_value={}), \
                mock.patch.object(main.tiers, "tier1_rest", return_value={
                    "repos": rows, "errors": [],
                }):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main._run_real(cfg, self.now)
            text = out.getvalue()

        self.assertEqual(rc, 0)
        self.assertIn("v5 落库", text)
        conn = storage.connect(self.db)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM scores WHERE date=?",
                             (self.date,)).fetchone()[0], len(names))
            repos = conn.execute(
                "SELECT full_name, gate_result, trend_score FROM repos").fetchall()
            self.assertEqual(len(repos), len(names))
            for repo in repos:
                self.assertIsNotNone(repo["gate_result"])
                self.assertIsNotNone(repo["trend_score"])
            # 真实路径扫描完必须自己生成 v5 daily,不能再要求用户手工补落库。
            report = storage.get_daily_report(conn, self.date)
            self.assertIsNotNone(report)
            self.assertEqual(report.get("date"), self.date)
        finally:
            conn.close()
        self.assertTrue(os.path.exists(self.report_dir))

    def test_daily_command_consumes_persisted_scores(self):
        """真实扫描的持久化结果必须能被 --daily 正常消费,而非空报告。"""
        # 用 fixture 直接种下 score/gate,确保 daily 命令消费路径有数据。
        conn = storage.connect(self.db)
        storage.init_db(conn)
        try:
            rid = storage.upsert_repo(conn, {
                "full_name": "go/regression", "lang": "Go",
                "lang_bucket": "Go", "age_bucket": "0-30d",
                "stars": 100, "forks": 2, "gate_result": "pass",
                "trend_score": 0.7,
            })
            storage.write_snapshot(conn, rid, self.date, stars=100, forks=2,
                                   tier2={"dependents": 12, "downloads": 1200,
                                          "readme_chars": 100,
                                          "readme_excerpt": "# regression"},
                                   meta={"topics": ["fixture"]})
            storage.write_score(conn, rid, self.date, {
                "v30": 10.0, "v7": 8.0, "a": 0.8, "pulse": 0.2,
                "growth": 0.5, "adoption_growth": 0.4, "community": 0.3,
                "pulse_penalty": 1.0, "trend_score": 0.7, "is_proxy": 0,
                "detail": {"missing": []},
            })
        finally:
            conn.close()
        env = dict(os.environ)
        env.pop("LLM_API_KEY", None)
        with mock.patch.dict(os.environ, env, clear=True):
            rc, _ = self._run_main(["--daily", "--date", self.date,
                                    "--db", self.db, "--report-dir", self.report_dir])
        self.assertEqual(rc, 0)
        conn = storage.connect(self.db)
        try:
            report = storage.get_daily_report(conn, self.date)
        finally:
            conn.close()
        self.assertIsNotNone(report)
        self.assertGreater(report["stats"]["unknown"] + report["stats"]["pass"]
                           + report["stats"]["fail"], 0)

    def _run_main(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()


if __name__ == "__main__":
    unittest.main()
