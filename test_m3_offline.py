"""M3 最终离线闭环测试:fixture→评分→mock LLM→daily/weekly→反馈→画像/飞轮→校准→下一轮。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import calibration
import main
import storage


class TestOfflineM3(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "m3.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_full_loop_and_markers(self):
        rc, out = self._run(["--offline-m3", "--db", self.db, "--report-dir", self.report_dir])
        self.assertEqual(rc, 0)
        for text in [
            "M3 离线闭环", "[闭环 2/6] 反馈导入(offline_fixture, 非真实用户反馈)",
            "[闭环 3/6] 画像:", "[闭环 4/6] 飞轮 dry-run", "飞轮 applied:",
            "[闭环 5/6] 校准: status=ready", "baseline:", "calibrated:",
            "显式启用校准: enabled=True", "[闭环 6/6] 下一轮",
            "M3 离线闭环摘要:", "标记:", "llm_status=mock",
        ]:
            self.assertIn(text, out, text)
        summary_path = os.path.join(self.report_dir, "m3-offline-summary.json")
        self.assertTrue(os.path.exists(summary_path))
        with open(summary_path, encoding="utf-8") as f:
            summary = json.load(f)
        # mock/fixture 标记如实
        self.assertEqual(summary["markers"]["data_source"], "offline_fixture")
        self.assertEqual(summary["markers"]["feedback_source"], "offline_fixture")
        self.assertEqual(summary["markers"]["llm"], "mock")
        self.assertEqual(summary["markers"]["real_external_calls"], 0)
        self.assertIn("非真实", summary["markers"]["note"])
        # 反馈全部 source=offline_fixture
        self.assertEqual(summary["feedback"]["total"], 13)
        self.assertEqual(summary["feedback"]["sources"], {"offline_fixture": 13})
        self.assertEqual(summary["feedback"]["positive"], 9)
        self.assertEqual(summary["feedback"]["negative"], 4)
        # 画像
        self.assertIn("Go", summary["profile"]["preferred_langs"])
        self.assertTrue(summary["profile"]["contains_fixture_samples"])
        self.assertEqual(summary["profile"]["explore_budget"], 1)     # 淘汰后预算下调
        # 飞轮:3 晋升 + 1 淘汰,预算 2→1
        self.assertEqual(summary["flywheel"]["counts"]["promote"], 3)
        self.assertEqual(summary["flywheel"]["counts"]["eliminate"], 1)
        self.assertEqual(summary["flywheel"]["counts"]["demote"], 0)
        self.assertEqual(sorted(summary["flywheel"]["watchlist_active"]),
                         ["duckdb/duckdb", "huggingface/transformers", "ollama/ollama"])
        self.assertEqual(summary["flywheel"]["budget_before"], 2)
        self.assertEqual(summary["flywheel"]["budget_after"], 1)
        # 校准:ready + 显式启用;报告同时保留基线/校准
        cal = summary["calibration"]
        self.assertEqual(cal["status"], "ready")
        self.assertTrue(cal["version"].startswith("cal-"))
        self.assertTrue(cal["enabled"])
        self.assertEqual(cal["baseline_version"], "v5-baseline")
        self.assertIn("+cal.", cal["prompt_version"])
        self.assertEqual(cal["baseline"]["trend_weights"],
                         {"growth": 0.45, "adoption_growth": 0.45, "community": 0.10})
        self.assertEqual(cal["baseline"]["quality_weights"],
                         {"trend": 0.30, "substance": 0.30, "growth": 0.20,
                          "problem": 0.10, "lifecycle": 0.10})
        self.assertTrue(cal["few_shot_ids"])
        # 下一轮 daily 使用校准 + 画像;配额探索=预算 1;LLM 仍 mock
        nr = summary["next_round"]
        self.assertEqual(nr["llm_status"], "mock")
        self.assertTrue(nr["calibration"]["enabled"])
        self.assertEqual(nr["calibration"]["active_version"], cal["version"])
        self.assertTrue(nr["profile"]["present"])
        self.assertTrue(nr["personalization_applied"])
        self.assertEqual(nr["quotas"]["explore"], 1)
        self.assertTrue(nr["weekly_replayed"])          # 同周周报幂等复用
        self.assertGreater(summary["counts"]["llm_cache_delta_day1"], 0)
        # day1 缓存全部为校准版 prompt version;day0 缓存为基线版本
        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("labels"), 13)
            self.assertTrue(all(r["source"] == "offline_fixture"
                                for r in conn.execute("SELECT source FROM labels")))
            self.assertEqual(count("watchlist"), 4)     # 保留历史行(3 active + 1 eliminated)
            eliminated = conn.execute(
                "SELECT w.active, w.removed_at, w.note FROM watchlist w "
                "JOIN repos r ON r.id = w.repo_id WHERE r.full_name = ?",
                ("laravel/laravel",)).fetchone()
            self.assertEqual(eliminated["active"], 0)
            self.assertIsNotNone(eliminated["removed_at"])
            self.assertIn("[flywheel eliminate", eliminated["note"])
            fwe = conn.execute("SELECT action, COUNT(*) AS c FROM flywheel_events "
                               "GROUP BY action").fetchall()
            self.assertEqual({r["action"]: r["c"] for r in fwe},
                             {"promote": 3, "eliminate": 1})
            pvs = {r["prompt_version"] for r in conn.execute(
                "SELECT DISTINCT prompt_version FROM llm_cache")}
            self.assertIn("v5-rubric-1", pvs)
            self.assertTrue(any("+cal." in (p or "") for p in pvs))
            self.assertEqual(count("daily_reports"), 2)
            self.assertEqual(count("weekly_reports"), 1)
            self.assertEqual(count("scores"), 30)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM runs WHERE mode='offline_m3'").fetchone()[0], 1)
            # day0 daily: 校准未启用; day1 daily: 校准已启用
            d0 = storage.get_daily_report(conn, summary["day0"])
            d1 = storage.get_daily_report(conn, summary["day1"])
            self.assertFalse(d0["calibration"]["enabled"])
            self.assertTrue(d1["calibration"]["enabled"])
            self.assertEqual(d0["llm_status"], "mock")
            self.assertEqual(d1["llm_status"], "mock")
            # gate 三态路由不受画像/校准影响(两轮一致)
            self.assertEqual(d0["stats"]["unknown"], d1["stats"]["unknown"])
            self.assertEqual(d0["stats"]["pass"], d1["stats"]["pass"])
            self.assertEqual(d0["stats"]["fail"], d1["stats"]["fail"])
            self.assertEqual((d1["stats"]["unknown"], d1["stats"]["pass"], d1["stats"]["fail"]),
                             (2, 12, 1))
            # 校准生效设置与摘要一致
            s = calibration.active_settings(conn)
            self.assertTrue(s["enabled"])
            self.assertEqual(s["version"], cal["version"])
            self.assertTrue(s["few_shot"])
        finally:
            conn.close()

    def test_m3_loop_rerun_idempotent(self):
        rc1, _ = self._run(["--offline-m3", "--db", self.db, "--report-dir", self.report_dir])
        rc2, out2 = self._run(["--offline-m3", "--db", self.db, "--report-dir", self.report_dir])
        self.assertEqual((rc1, rc2), (0, 0))
        # 数据变化后重生成:重跑重新生成报告,但反馈/labels/飞轮/报告落库仍幂等(下面 count 验证无重复)
        self.assertIn("inserted=0 duplicates=13", out2)
        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("labels"), 13)
            self.assertEqual(count("watchlist"), 4)
            self.assertEqual(count("flywheel_events"), 4)
            self.assertEqual(count("daily_reports"), 2)
            self.assertEqual(count("weekly_reports"), 1)
        finally:
            conn.close()

    def test_offline_m3_rejects_memory_db(self):
        rc, out = self._run(["--offline-m3", "--db", ":memory:"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
