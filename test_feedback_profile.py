"""M3 反馈/标签与用户画像离线测试:临时 DB,不联网,fixture 明确标记。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import config
import daily_report
import explore
import feedback
import gate
import llm
import main
import profile as profile_mod
import storage

DATE = "2026-12-21"
MARKET = {
    "Go": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "Python": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "Rust": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "PHP": {"level": "declining", "source": "seed", "updated_at": "2026-12-20"},
}


def tier2_for(name):
    return {
        "unique_contributors": 8, "commits_30d": 20, "issues_total": 5,
        "issue_close_rate": 0.6, "issue_response_hours": 12.0, "release_count": 2,
        "downloads": 500, "dependents": 12, "dependents_source": "fixture",
        "readme_chars": 100, "readme_excerpt": f"# {name}\nfixture readme",
        "readme_sha": f"rsha-{name}", "latest_commit_sha": f"csha-{name}",
        "missing": [], "errors": {},
    }


def add_repo(conn, name, lang, gate_result="pass", trend=0.5, stars=100):
    rid = storage.upsert_repo(conn, {
        "full_name": name, "lang": lang, "lang_bucket": __import__("buckets").lang_bucket(lang),
        "age_bucket": "0-30d", "stars": stars, "forks": 2,
        "gate_result": gate_result, "trend_score": trend,
    })
    storage.write_snapshot(conn, rid, DATE, stars=stars, forks=2,
                           tier2=tier2_for(name), meta={"topics": ["fixture"]})
    storage.write_score(conn, rid, DATE, {
        "v30": 10.0, "v7": 8.0, "a": 0.8, "pulse": 0.2, "growth": 0.5,
        "adoption_growth": 0.4, "community": 0.3, "pulse_penalty": 1.0,
        "trend_score": trend, "is_proxy": 0, "detail": {"missing": []},
    })
    return rid


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "fb.db")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()


class TestFeedbackCollection(TempDbCase):
    def test_record_validation_and_dedup(self):
        add_repo(self.conn, "a/tool", "Go")
        for bad in [
            dict(signal="love"),
            dict(signal="up", date="2026/12/21"),
            dict(signal="up", dwell_ms=-5),
            dict(signal="up", source=""),
        ]:
            kw = dict(full_name="a/tool", signal=bad.pop("signal"), date=bad.pop("date", DATE),
                      dwell_ms=bad.pop("dwell_ms", None), source=bad.pop("source", "manual"))
            with self.assertRaises(feedback.FeedbackError):
                feedback.record(self.conn, kw["full_name"], kw["signal"], date=kw["date"],
                                dwell_ms=kw["dwell_ms"], source=kw["source"])
        r1 = feedback.record(self.conn, "a/tool", "up", date=DATE, dwell_ms=1200, source="manual")
        self.assertEqual(r1["action"], "added")
        # 同 (repo,date,signal,source) 重复 → 幂等跳过
        r2 = feedback.record(self.conn, "a/tool", "up", date=DATE, dwell_ms=999, source="manual")
        self.assertEqual(r2["action"], "duplicate")
        self.assertEqual(r2["id"], r1["id"])
        # 不同 source / 不同 signal 仍分别记录
        self.assertEqual(feedback.record(self.conn, "a/tool", "up", date=DATE,
                                         source="offline_fixture")["action"], "added")
        self.assertEqual(feedback.record(self.conn, "a/tool", "star", date=DATE)["action"], "added")
        labels = feedback.list_feedback(self.conn)
        self.assertEqual(len(labels), 3)
        self.assertEqual(labels[0]["feedback"], "up")
        self.assertEqual(labels[0]["dwell_ms"], 1200)        # 保留首次
        self.assertEqual({lb["source"] for lb in labels}, {"manual", "offline_fixture"})
        summary = feedback.summarize(self.conn)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["signals"], {"up": 2, "down": 0, "star": 1})
        self.assertEqual(summary["sources"], {"manual": 2, "offline_fixture": 1})

    def test_import_json_csv_idempotent_and_source_honest(self):
        add_repo(self.conn, "a/one", "Go")
        add_repo(self.conn, "a/two", "Python")
        json_path = os.path.join(self._tmp.name, "fb.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"items": [
                {"full_name": "a/one", "signal": "up", "date": DATE, "dwell_ms": 800},
                {"full_name": "a/two", "signal": "star", "date": DATE,
                 "source": "offline_fixture"},
                {"full_name": "a/two", "signal": "boom", "date": DATE},   # invalid
            ]}, f)
        r1 = feedback.import_file(self.conn, json_path, default_source="offline_fixture",
                                  default_date=DATE)
        self.assertEqual((r1["total"], r1["inserted"], r1["duplicates"], r1["invalid"]),
                         (3, 2, 0, 1))
        self.assertIn("非法信号", r1["errors"][0]["error"])
        # 默认 source 如实记录为 offline_fixture,不是 manual
        labels = feedback.list_feedback(self.conn)
        self.assertTrue(all(lb["source"] == "offline_fixture" for lb in labels))
        # 重复导入幂等
        r2 = feedback.import_file(self.conn, json_path, default_source="offline_fixture",
                                  default_date=DATE)
        self.assertEqual((r2["inserted"], r2["duplicates"], r2["invalid"]), (0, 2, 1))
        self.assertEqual(len(feedback.list_feedback(self.conn)), 2)

        csv_path = os.path.join(self._tmp.name, "fb.csv")
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            f.write("full_name,signal,date,dwell_ms,source\n")
            f.write(f"a/one,down,{DATE},300,manual\n")
            f.write(f"a/two,up,{DATE},,offline_fixture\n")
            f.write(f"a/two,sideways,{DATE},,manual\n")
        r3 = feedback.import_file(self.conn, csv_path, default_source="manual", default_date=DATE)
        self.assertEqual((r3["inserted"], r3["invalid"]), (2, 1))
        labels = feedback.list_feedback(self.conn)
        self.assertEqual(len(labels), 4)
        self.assertIn("manual", {lb["source"] for lb in labels})

    def test_feedback_cli_commands(self):
        rc, out = self._run(["--feedback", "cli/tool", "--signal", "up", "--dwell-ms", "500",
                             "--source", "manual", "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("反馈 added: cli/tool", out)
        self.assertIn("source=manual", out)
        # 重复 → duplicate
        rc, out = self._run(["--feedback", "cli/tool", "--signal", "up",
                             "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("反馈 duplicate: cli/tool", out)
        # 非法信号/缺 signal
        rc, _ = self._run(["--feedback", "cli/tool", "--signal", "hate", "--db", self.db])
        self.assertEqual(rc, 2)
        rc, _ = self._run(["--feedback", "cli/tool", "--db", self.db])
        self.assertEqual(rc, 2)
        rc, out = self._run(["--labels-list", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("cli/tool", out)
        self.assertIn("labels 汇总:", out)

    def test_feedback_cli_import_file(self):
        path = os.path.join(self._tmp.name, "cli.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([{"full_name": "imp/one", "signal": "star", "date": DATE},
                       {"full_name": "imp/two", "signal": "down", "date": DATE,
                        "source": "offline_fixture"}], f)
        rc, out = self._run(["--import-feedback", path, "--source", "offline_fixture",
                             "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("反馈导入: total=2 inserted=2 duplicates=0 invalid=0", out)
        rc, out = self._run(["--import-feedback", path, "--source", "offline_fixture",
                             "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("inserted=0 duplicates=2", out)


class TestProfile(TempDbCase):
    def _seed_feedback(self):
        add_repo(self.conn, "go/a", "Go")
        add_repo(self.conn, "py/b", "Python")
        add_repo(self.conn, "php/c", "PHP")
        feedback.record(self.conn, "go/a", "up", date=DATE, dwell_ms=1000, source="offline_fixture")
        feedback.record(self.conn, "go/a", "star", date=DATE, dwell_ms=2000, source="offline_fixture")
        feedback.record(self.conn, "py/b", "up", date=DATE, dwell_ms=600, source="manual")
        feedback.record(self.conn, "php/c", "down", date=DATE, dwell_ms=400, source="manual")

    def test_derivation_explainable_and_fixture_marked(self):
        self._seed_feedback()
        prof = profile_mod.rebuild_profile(self.conn, cfg=config.AgentConfig())
        self.assertEqual(prof["label_count"], 4)
        self.assertEqual(prof["behavior"]["up"], 2)
        self.assertEqual(prof["behavior"]["star"], 1)
        self.assertEqual(prof["behavior"]["down"], 1)
        self.assertEqual(prof["behavior"]["avg_dwell_ms"], 1000.0)
        self.assertEqual(prof["language_weights"]["Go"], 2.0)
        self.assertEqual(prof["language_weights"]["Python"], 1.0)
        self.assertEqual(prof["language_weights"]["PHP"], -1.0)
        self.assertEqual(prof["preferred_langs"], ["Go", "Python"])
        self.assertTrue(prof["data_quality"]["contains_fixture_samples"])
        self.assertIn("offline_fixture", prof["data_quality"]["fixture_like_sources"])
        self.assertIn("不是真实大样本用户画像", prof["data_quality"]["note"])
        self.assertIn("不参与 gate", prof["rules"]["personalization_scope"])
        # 持久化可读回
        again = profile_mod.get_profile(self.conn)
        self.assertEqual(again["preferred_langs"], ["Go", "Python"])

    def test_explore_budget_rules_and_bounds(self):
        cfg = config.AgentConfig()
        for i in range(4):
            add_repo(self.conn, f"neg/{i}", "PHP")
            feedback.record(self.conn, f"neg/{i}", "down", date=DATE, source="manual")
        prof = profile_mod.rebuild_profile(self.conn, cfg=cfg)
        self.assertEqual(prof["explore_budget_base"], 1)      # 负向占比 100% → -1
        self.assertEqual(prof["explore_budget"], 1)
        # 正向充足 → +1 到上限 3
        conn2 = storage.connect(os.path.join(self._tmp.name, "pos.db"))
        storage.init_db(conn2)
        try:
            add_repo(conn2, "pos/go", "Go")
            for i in range(5):
                feedback.record(conn2, "pos/go", "star", date=f"2026-12-{10 + i:02d}",
                                source="manual")
            p2 = profile_mod.rebuild_profile(conn2, cfg=cfg)
            self.assertEqual(p2["explore_budget_base"], 3)
            self.assertEqual(p2["explore_budget"], 3)
            # 飞轮下调有下限
            adj = profile_mod.adjust_explore_budget(conn2, -5, cfg=cfg, reason="test")
            self.assertEqual(adj["after"], cfg.flywheel_explore_budget_min)
            self.assertEqual(adj["before"], 3)
            self.assertEqual(profile_mod.get_profile(conn2)["explore_budget"], 1)
        finally:
            conn2.close()

    def test_profile_empty_no_boost_and_daily_unchanged(self):
        add_repo(self.conn, "go/a", "Go", gate_result="pass", trend=0.5)
        add_repo(self.conn, "py/b", "Python", gate_result="pass", trend=0.4)
        cfg = config.AgentConfig(daily_new_faces=0)   # P0:新热点配额 0,两行都进「值得关注」
        report = daily_report.generate_daily(
            self.conn, DATE, cfg=cfg, provider=llm.MockLLMProvider(),
            market=MARKET, report_dir=os.path.join(self._tmp.name, "r"), mock_llm=True)
        self.assertFalse(report["profile"]["present"])
        self.assertFalse(report["personalization"]["applied"])
        self.assertEqual(report["quotas"]["explore"], cfg.daily_explore)
        self.assertTrue(all(x["profile_boost"] == 0.0 for x in report["columns"]["familiar"]))

    def test_daily_boost_reorders_familiar_but_never_changes_gate(self):
        add_repo(self.conn, "go/a", "Go", gate_result="pass", trend=0.5)
        add_repo(self.conn, "py/b", "Python", gate_result="pass", trend=0.4)
        cfg = config.AgentConfig(daily_new_faces=0)   # P0:两行都进「值得关注」以验证 boost 重排

        def strong(name):
            scores = {"problem": 4, "trend": 4, "substance": 4, "growth": 4, "lifecycle": 4}
            return {"tech_stack": ["x"], "scores": scores,
                    "quality_score": llm.weighted_quality(scores),
                    "evidence": [{"claim": "c", "quote": "q", "level": "SELF"}],
                    "reason": f"fixture {name}", "verdict": "strong_yes",
                    "unverified_flags": []}

        # 相同 quality(80)下:无画像按 full_name 排序 go/a 在前;
        # 画像偏好 Python → py/b 获少量 boost 排前,但 gate 结果不变。
        responses = {("strong", "go/a"): strong("go/a"),
                     ("strong", "py/b"): strong("py/b")}
        profile_mod.set_fields(self.conn, ["preferred_langs=[\"Python\"]",
                                           "language_weights={\"Python\": 3.0, \"Go\": 0.0}"],
                               cfg=cfg)
        prof = profile_mod.get_profile(self.conn)
        self.assertTrue(prof["preferred_langs"])
        report = daily_report.generate_daily(
            self.conn, DATE, cfg=cfg,
            provider=llm.MockLLMProvider(responses=responses),
            market=MARKET, report_dir=os.path.join(self._tmp.name, "r2"), mock_llm=True)
        fam = report["columns"]["familiar"]
        self.assertEqual([x["full_name"] for x in fam], ["py/b", "go/a"])
        self.assertGreater(fam[0]["profile_boost"], 0.0)
        self.assertEqual(fam[1]["profile_boost"], 0.0)
        self.assertTrue(report["personalization"]["applied"])
        self.assertTrue(report["personalization"]["gate_unchanged"])
        # gate 路由未被画像改变:与无画像时 gate 结果一致
        repo_rows = [{"full_name": "go/a", "lang": "Go", "tier2": {"dependents": 12}},
                     {"full_name": "py/b", "lang": "Python", "tier2": {"dependents": 12}}]
        for r in repo_rows:
            self.assertEqual(gate.gate(r, MARKET, config=cfg), "pass")
        self.assertEqual(report["stats"]["pass"], 2)
        self.assertEqual(report["stats"]["unknown"], 0)

    def test_profile_explore_quota_and_preference_ordering(self):
        add_repo(self.conn, "f/go", "Go", gate_result="fail", trend=0.2)
        add_repo(self.conn, "f/py", "Python", gate_result="fail", trend=0.1)
        cfg = config.AgentConfig()
        profile_mod.set_fields(self.conn, ["explore_budget_base=1",
                                           "language_weights={\"Go\": 3.0, \"Python\": 0.0}"],
                               cfg=cfg)
        explore.seed_pool(self.conn, ["f/py", "f/go"], source="seed")
        prof = profile_mod.get_profile(self.conn)
        self.assertEqual(profile_mod.explore_quota(2, prof), 1)
        # pref_fn 让偏好语言优先(仅排序)
        drawn = explore.draw(self.conn, date=DATE, n=1,
                             pref_fn=lambda it: profile_mod.boost_for_row(it, prof))
        self.assertEqual(drawn[0]["full_name"], "f/go")
        # daily 使用画像探索预算上限
        report = daily_report.generate_daily(
            self.conn, DATE, cfg=cfg, provider=llm.MockLLMProvider(),
            market=MARKET, report_dir=os.path.join(self._tmp.name, "r3"), mock_llm=True)
        self.assertEqual(report["quotas"]["explore"], 1)
        self.assertEqual(report["profile"]["explore_budget"], 1)

    def test_profile_cli_show_rebuild_set_import(self):
        add_repo(self.conn, "go/a", "Go")
        feedback.record(self.conn, "go/a", "up", date=DATE, source="manual")
        rc, out = self._run(["--profile-show", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("画像为空", out)
        rc, out = self._run(["--profile-rebuild", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("画像已重建", out)
        self.assertIn("Go", out)
        rc, out = self._run(["--profile-show", "--db", self.db])
        self.assertIn("preferred_langs", out)
        self.assertIn("不是真实大样本用户画像", out)
        rc, out = self._run(["--profile-set", "preferred_langs=[\"Rust\"]", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("Rust", out)
        rc, _ = self._run(["--profile-set", "bogus=1", "--db", self.db])
        self.assertEqual(rc, 2)
        p = os.path.join(self._tmp.name, "profile.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"preferred_langs": ["Python"], "explore_budget": 3}, f)
        rc, out = self._run(["--profile-import", p, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("Python", out)
        conn = storage.connect(self.db)
        try:
            prof = profile_mod.get_profile(conn)
            self.assertEqual(prof["source"], "imported")
            self.assertEqual(prof["preferred_langs"], ["Python"])
            self.assertEqual(prof["explore_budget"], 3)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
