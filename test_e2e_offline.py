"""离线端到端测试:fixture 跑通 T0→Tier1→Tier2→trend_score→gate→输出/落库。不联网。"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import main
import storage


class TestOfflineE2E(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "e2e.db")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_full_offline_pipeline_and_persistence(self):
        rc, out = self._run(["--offline", "--db", self.db])
        self.assertEqual(rc, 0)
        for text in ["市场信号", "T0 fixture", "每语言桶≥2 满足", "Tier1 fixture", "Tier2 fixture",
                     "trend_score:", "统计(gate 标签分布): unknown=2 pass=12 fail=1",
                     "冷启动代理", "落库("]:
            self.assertIn(text, out, text)
        self.assertIn("·adopted", out)
        self.assertIn("·proxy(星/龄)", out)

        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("repos"), 15)
            self.assertEqual(count("snapshots"), 39)       # 15 今日 + 8*3 历史
            self.assertEqual(count("scores"), 15)
            self.assertEqual(count("picks"), 10)       # 新热点5 + 值得关注3 + 观察中2
            self.assertEqual(count("runs"), 1)
            self.assertEqual(count("market_signal_table"), 7)

            # gate:declining + 采用 → pass;declining 无采用 → fail;未知栈 → unknown
            self.assertEqual(storage.get_repo(conn, "laravel/laravel")["gate_result"], "pass")
            self.assertEqual(storage.get_repo(conn, "composer/composer")["gate_result"], "fail")
            self.assertEqual(storage.get_repo(conn, "ziglang/zig")["gate_result"], "unknown")
            self.assertEqual(storage.get_repo(conn, "JetBrains/kotlin")["gate_result"], "unknown")

            scores = {s["repo_id"]: s for s in storage.list_scores(conn)}
            repos = {r["full_name"]: r for r in storage.list_repos(conn)}
            # 真历史 + pulse=0.8 → 0.5 惩罚
            rid_rust = repos["tauri-apps/tauri"]["id"]
            s_rust = scores[rid_rust]
            self.assertEqual(s_rust["is_proxy"], 0)
            self.assertAlmostEqual(s_rust["pulse"], 0.8)
            self.assertEqual(s_rust["pulse_penalty"], 0.5)
            self.assertAlmostEqual(s_rust["v30"], 20.0)
            exp = (0.45 * s_rust["growth"] + 0.45 * s_rust["adoption_growth"]
                   + 0.10 * s_rust["community"]) * 0.5
            self.assertAlmostEqual(s_rust["trend_score"], exp)
            # pulse=0.5 边界不惩罚
            s_fast = scores[repos["tree-sitter/tree-sitter"]["id"]]
            self.assertAlmostEqual(s_fast["pulse"], 0.5)
            self.assertEqual(s_fast["pulse_penalty"], 1.0)
            # 缺失数据不伪造:tailwindlabs/tailwindcss 全缺 → community=0, adoption_growth=0.3, proxy=1
            s_ui = scores[repos["tailwindlabs/tailwindcss"]["id"]]
            self.assertEqual(s_ui["is_proxy"], 1)
            self.assertEqual(s_ui["community"], 0.0)
            self.assertEqual(s_ui["adoption_growth"], 0.3)
            # picks 三通道
            picks = storage.list_picks(conn)
            self.assertEqual({p["channel"] for p in picks}, {"unknown", "pass", "explore"})
            self.assertTrue(all(p["reason"] for p in picks))
        finally:
            conn.close()

    def test_offline_rerun_is_idempotent(self):
        rc1, _ = self._run(["--offline", "--db", self.db])
        rc2, _ = self._run(["--offline", "--db", self.db])
        self.assertEqual((rc1, rc2), (0, 0))
        conn = storage.connect(self.db)
        try:
            count = lambda t: conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            self.assertEqual(count("repos"), 15)
            self.assertEqual(count("snapshots"), 39)
            self.assertEqual(count("scores"), 15)
            self.assertEqual(count("picks"), 10)
            self.assertEqual(count("runs"), 2)              # runs 追加记录
        finally:
            conn.close()

    def test_offline_skip_tier2_and_memory_db(self):
        rc, out = self._run(["--offline", "--skip-tier2", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("已跳过(--skip-tier2)", out)
        conn = storage.connect(self.db)
        try:
            scores = storage.list_scores(conn)
            self.assertEqual(len(scores), 15)
            for s in scores:
                self.assertEqual(s["community"], 0.0)
                self.assertEqual(s["adoption_growth"], 0.3)
        finally:
            conn.close()
        rc_mem, out_mem = self._run(["--offline", "--db", ":memory:"])
        self.assertEqual(rc_mem, 0)
        self.assertIn("今日热度榜", out_mem)


if __name__ == "__main__":
    unittest.main()
