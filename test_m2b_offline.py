"""M2b 离线端到端测试:fixture 链路跑到 daily + weekly(mock LLM、缓存、探索池、关注池、报告)。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

import main
import storage


class TestOfflineM2b(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "m2b.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_offline_daily_weekly_persistence_and_files(self):
        rc, out = self._run(["--offline", "--db", self.db, "--report-dir", self.report_dir])
        self.assertEqual(rc, 0)
        for text in ["v5 四栏", "新面孔(unknown · 主角)", "熟悉项(pass · 配角)",
                     "探索(fail/探索池)", "关注池变化", "关注池 fixture: added laravel/laravel",
                     "LLM 状态: mock", "Weekly", "Top10(完整)", "主题(source=deterministic)",
                     "动量(source=snapshot)", "M2b 落库:", "llm_status=mock"]:
            self.assertIn(text, out, text)

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        daily_md = os.path.join(self.report_dir, f"daily-{today}.md")
        daily_json = os.path.join(self.report_dir, f"daily-{today}.json")
        self.assertTrue(os.path.exists(daily_md))
        self.assertTrue(os.path.exists(daily_json))
        with open(daily_json, encoding="utf-8") as f:
            daily = json.load(f)
        self.assertEqual(daily["llm_status"], "mock")
        self.assertEqual(len(daily["columns"]["new_faces"]), 2)
        self.assertEqual(len(daily["columns"]["familiar"]), 3)
        self.assertEqual(len(daily["columns"]["explore"]), 1)
        self.assertEqual([x["full_name"] for x in daily["columns"]["explore"]],
                         ["composer/composer"])
        # 关注池变化:added(明确 fixture 来源)
        self.assertIn("laravel/laravel",
                      [x["full_name"] for x in daily["columns"]["watchlist_changes"]["added"]])
        # mock 结果明确标注,不冒充真实 LLM
        self.assertTrue(all(x["quality_score"] is not None for x in daily["columns"]["familiar"]))
        self.assertTrue(all("mock" in (x.get("reason") or "") for x in daily["columns"]["familiar"]))
        self.assertEqual(daily["llm"]["provider"], "mock")
        self.assertIn("mock", json.dumps(daily["llm"], ensure_ascii=False))
        # 探索项不混入熟悉项
        self.assertNotIn("composer/composer",
                         [x["full_name"] for x in daily["columns"]["familiar"]])

        # weekly 文件与内容
        week = daily["date"]
        from weekly import week_key
        wk = week_key(week)
        weekly_md = os.path.join(self.report_dir, f"weekly-{wk}.md")
        weekly_json = os.path.join(self.report_dir, f"weekly-{wk}.json")
        self.assertTrue(os.path.exists(weekly_md))
        self.assertTrue(os.path.exists(weekly_json))
        with open(weekly_json, encoding="utf-8") as f:
            weekly_rep = json.load(f)
        self.assertEqual(len(weekly_rep["top10"]), 10)          # 完整 top10
        self.assertEqual(weekly_rep["stats"]["repos"], 15)
        self.assertEqual(weekly_rep["momentum"]["source"], "snapshot")
        self.assertTrue(weekly_rep["themes"]["language_buckets"])
        self.assertTrue(weekly_rep["themes"]["topics"])

        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("repos"), 15)
            self.assertEqual(count("snapshots"), 39)
            self.assertEqual(count("scores"), 15)
            self.assertEqual(count("picks"), 6)
            self.assertEqual(count("runs"), 1)
            self.assertEqual(count("explore_pool"), 1)
            self.assertEqual(count("watchlist"), 1)
            self.assertEqual(count("daily_reports"), 1)
            self.assertEqual(count("weekly_reports"), 1)
            self.assertGreaterEqual(count("llm_cache"), 12)
            self.assertGreaterEqual(count("llm_judgments"), 12)
            # 缓存确实包含 cheap + strong 两阶段
            stages = {r["stage"] for r in conn.execute("SELECT DISTINCT stage FROM llm_cache")}
            self.assertEqual(stages, {"cheap", "strong"})
            # 关注池来源如实记录 fixture,不是真实用户反馈
            wl = conn.execute("SELECT * FROM watchlist").fetchone()
            self.assertEqual(wl["source"], "offline_fixture")
            self.assertIn("非真实用户反馈", wl["note"])
        finally:
            conn.close()

    def test_offline_m2b_rerun_idempotent(self):
        rc1, out1 = self._run(["--offline", "--db", self.db, "--report-dir", self.report_dir])
        rc2, out2 = self._run(["--offline", "--db", self.db, "--report-dir", self.report_dir])
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertIn("幂等: 同日报告已存在", out2)
        self.assertIn("幂等: 同周周报已存在", out2)
        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("repos"), 15)
            self.assertEqual(count("snapshots"), 39)
            self.assertEqual(count("scores"), 15)
            self.assertEqual(count("picks"), 6)
            self.assertEqual(count("runs"), 2)
            self.assertEqual(count("daily_reports"), 1)
            self.assertEqual(count("weekly_reports"), 1)
            draw_count = conn.execute("SELECT draw_count FROM explore_pool").fetchone()[0]
            self.assertEqual(draw_count, 1)                     # 同日未重复抽取探索池
            # 同日重跑未重复写 picks
            picks = storage.list_picks(conn)
            self.assertEqual(len(picks), 6)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
