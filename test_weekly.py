"""weekly 周报离线测试:top10 排序/主题提取/动量真实与代理路径/空数据/CLI。全部临时 DB。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import config
import main
import storage
import weekly

WEEK_DATE = "2026-12-18"          # 2026-W51: 2026-12-14 ~ 2026-12-20
PREV_DATE = "2026-12-10"


class WeeklyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "weekly.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def add_repo(self, name, lang, trend, date="2026-12-18", gate="pass", stars=100,
                 topics=None, snapshots=None, pick_channel=None):
        rid = storage.upsert_repo(self.conn, {
            "full_name": name, "lang": lang, "gate_result": gate, "trend_score": trend,
            "stars": stars, "lang_bucket": None,
        })
        storage.write_score(self.conn, rid, date, {
            "v30": 1.0, "v7": 1.0, "a": 1.0, "pulse": 0.1, "growth": 0.5,
            "adoption_growth": 0.4, "community": 0.3, "pulse_penalty": 1.0,
            "trend_score": trend, "is_proxy": 0, "detail": {},
        })
        for sdate, sstars, stopics in (snapshots or []):
            storage.write_snapshot(self.conn, rid, sdate, stars=sstars,
                                   meta={"topics": stopics if stopics is not None else (topics or [])})
        if pick_channel:
            storage.add_pick(self.conn, rid, date, reason="test", verdict="pass",
                             channel=pick_channel)
        return rid


class TestWeekly(WeeklyCase):
    def test_top10_sorting_themes_and_snapshot_momentum(self):
        for i in range(12):
            name = f"org/repo-{i:02d}"
            self.add_repo(
                name, "Rust" if i % 2 == 0 else "Python", round(0.95 - i * 0.05, 2),
                date="2026-12-18", stars=1000 + i,
                snapshots=[(PREV_DATE, 1000, ["cli", "parser"] if i % 2 == 0 else ["llm"]),
                           ("2026-12-18", 1000 + i * 10, ["cli", "parser"] if i % 2 == 0 else ["llm"])],
                pick_channel="pass" if i == 0 else None,
            )
        # 同一 repo 周内多次 score:取最新日期的分数
        self.add_repo("org/latest-only", "Go", 0.10, date="2026-12-15", stars=50,
                      snapshots=[(PREV_DATE, 40, ["go"]), ("2026-12-15", 50, ["go"])])
        rid = storage.get_repo(self.conn, "org/latest-only")["id"]
        storage.write_score(self.conn, rid, "2026-12-18", {
            "trend_score": 0.99, "is_proxy": 0, "detail": {},
        })
        report = weekly.generate_weekly(self.conn, WEEK_DATE,
                                        report_dir=self.report_dir, cfg=config.AgentConfig())
        self.assertEqual(report["week"], "2026-W51")
        self.assertEqual((report["start"], report["end"]), ("2026-12-14", "2026-12-20"))
        top10 = report["top10"]
        self.assertEqual(len(top10), 10)                          # 13 个 repo,完整 top10
        self.assertEqual(top10[0]["full_name"], "org/latest-only")  # 取周内最新 score=0.99
        scores = [e["trend_score"] for e in top10]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual([e["rank"] for e in top10], list(range(1, 11)))
        # picks 汇总进周报
        repo00 = [e for e in top10 if e["full_name"] == "org/repo-00"][0]
        self.assertEqual(repo00["picks"][0]["channel"], "pass")
        self.assertEqual(report["stats"]["picks"], 1)
        # 主题确定性规则
        themes = report["themes"]
        self.assertEqual(themes["source"], "deterministic")
        buckets = {x["theme"]: x["count"] for x in themes["language_buckets"]}
        self.assertEqual(buckets.get("Rust"), 6)
        self.assertEqual(buckets.get("Python/ML"), 6)
        self.assertEqual(buckets.get("Go"), 1)
        topics = {x["theme"]: x["count"] for x in themes["topics"]}
        self.assertEqual(topics.get("cli"), 6)
        self.assertEqual(topics.get("llm"), 6)
        self.assertTrue(themes["highlights"])
        # 动量:有上周快照 → 真实差值
        mom = report["momentum"]
        self.assertEqual(mom["source"], "snapshot")
        self.assertEqual(mom["repos_with_snapshot"], 13)
        repo00m = repo00["momentum"]
        self.assertEqual(repo00m["source"], "snapshot")
        self.assertEqual(repo00m["value"], 0)                     # 1000 → 1000
        repo01 = [e for e in top10 if e["full_name"] == "org/repo-01"][0]
        self.assertEqual(repo01["momentum"]["value"], 10)         # 1000 → 1010
        self.assertIn("真实差值", mom["note"])
        # 文件落盘
        files = report["files"]
        self.assertTrue(os.path.exists(files["json"]))
        self.assertTrue(os.path.exists(files["markdown"]))
        with open(files["markdown"], encoding="utf-8") as f:
            md = f.read()
        for text in ["Top10(完整)", "主题", "动量", "org/latest-only"]:
            self.assertIn(text, md, text)
        self.assertIsNotNone(storage.get_weekly_report(self.conn, "2026-W51"))

    def test_momentum_proxy_when_history_missing(self):
        self.add_repo("a/one", "Rust", 0.8, date="2026-12-18", stars=200,
                      snapshots=[("2026-12-18", 200, ["cli"])])
        self.add_repo("a/two", "Go", 0.4, date="2026-12-18", stars=100, snapshots=[])
        report = weekly.generate_weekly(self.conn, WEEK_DATE,
                                        report_dir=self.report_dir, cfg=config.AgentConfig())
        mom = report["momentum"]
        self.assertEqual(mom["source"], "proxy")
        self.assertEqual(mom["repos_with_snapshot"], 0)
        self.assertIsNone(mom["avg_stars_delta"])
        self.assertIn("非真实差值", mom["note"])
        for e in report["top10"]:
            self.assertEqual(e["momentum"]["source"], "proxy")
            self.assertIsNone(e["momentum"]["value"])
            self.assertEqual(e["momentum"]["proxy_trend_score"], e["trend_score"])
        with open(report["files"]["markdown"], encoding="utf-8") as f:
            self.assertIn("proxy", f.read())

    def test_mixed_momentum_uses_snapshot_for_those_with_history(self):
        self.add_repo("a/real", "Rust", 0.9, stars=300,
                      snapshots=[(PREV_DATE, 250, ["cli"]), ("2026-12-18", 300, ["cli"])])
        self.add_repo("a/proxy", "Rust", 0.5, stars=100,
                      snapshots=[("2026-12-18", 100, ["cli"])])
        report = weekly.generate_weekly(self.conn, WEEK_DATE,
                                        report_dir=self.report_dir, cfg=config.AgentConfig())
        by = {e["full_name"]: e for e in report["top10"]}
        self.assertEqual(by["a/real"]["momentum"]["source"], "snapshot")
        self.assertEqual(by["a/real"]["momentum"]["value"], 50)
        self.assertEqual(by["a/proxy"]["momentum"]["source"], "proxy")
        self.assertEqual(report["momentum"]["source"], "snapshot")
        self.assertEqual(report["momentum"]["repos_with_snapshot"], 1)
        self.assertEqual(report["momentum"]["repos_total"], 2)

    def test_empty_data(self):
        report = weekly.generate_weekly(self.conn, WEEK_DATE,
                                        report_dir=self.report_dir, cfg=config.AgentConfig())
        self.assertEqual(report["top10"], [])
        self.assertEqual(report["themes"]["language_buckets"], [])
        self.assertEqual(report["momentum"]["source"], "none")
        self.assertEqual(report["stats"]["repos"], 0)
        self.assertTrue(os.path.exists(report["files"]["markdown"]))
        self.assertTrue(os.path.exists(report["files"]["json"]))

    def test_theme_llm_optional_fallback(self):
        self.add_repo("a/one", "Rust", 0.8, snapshots=[("2026-12-18", 100, ["cli"])])
        r1 = weekly.generate_weekly(self.conn, "2026-12-18", report_dir=self.report_dir,
                                    theme_llm=lambda themes, top10: (_ for _ in ()).throw(RuntimeError("llm down")))
        self.assertEqual(r1["themes"]["source"], "deterministic_fallback")
        self.assertIn("llm down", r1["themes"]["llm_error"])
        self.assertTrue(r1["themes"]["highlights"])
        # 换一周测试 LLM 摘要成功路径
        self.add_repo("a/two", "Rust", 0.7, date="2026-12-25", snapshots=[("2026-12-25", 100, ["cli"])])
        r2 = weekly.generate_weekly(self.conn, "2026-12-25", report_dir=self.report_dir,
                                    theme_llm=lambda themes, top10: "本周 Rust CLI 主题集中")
        self.assertEqual(r2["themes"]["source"], "llm+deterministic")
        self.assertEqual(r2["themes"]["llm_summary"], "本周 Rust CLI 主题集中")

    def test_replay_same_week_idempotent(self):
        self.add_repo("a/one", "Rust", 0.8, snapshots=[("2026-12-18", 100, ["cli"])])
        r1 = weekly.generate_weekly(self.conn, WEEK_DATE, report_dir=self.report_dir)
        r2 = weekly.generate_weekly(self.conn, WEEK_DATE, report_dir=self.report_dir)
        self.assertFalse(r1["replayed"])
        self.assertTrue(r2["replayed"])
        self.assertEqual(r1["top10"], r2["top10"])
        self.assertEqual(r1["themes"], r2["themes"])


class TestWeeklyCli(WeeklyCase):
    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_weekly_cli(self):
        self.add_repo("a/one", "Rust", 0.8, stars=120,
                      snapshots=[(PREV_DATE, 100, ["cli"]), ("2026-12-18", 120, ["cli"])])
        rc, out = self._run(["--weekly", "--db", self.db, "--date", WEEK_DATE,
                             "--report-dir", self.report_dir])
        self.assertEqual(rc, 0)
        for text in ["Weekly 2026-W51", "Top10(完整)", "主题(source=deterministic)",
                     "动量(source=snapshot)", "报告文件:"]:
            self.assertIn(text, out, text)
        self.assertTrue(os.path.exists(os.path.join(self.report_dir, "weekly-2026-W51.md")))
        self.assertTrue(os.path.exists(os.path.join(self.report_dir, "weekly-2026-W51.json")))
        with open(os.path.join(self.report_dir, "weekly-2026-W51.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["top10"][0]["full_name"], "a/one")
        self.assertEqual(data["momentum"]["source"], "snapshot")

    def test_weekly_cli_invalid_date(self):
        rc, _ = self._run(["--weekly", "--db", self.db, "--date", "bad"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
