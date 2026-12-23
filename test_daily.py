"""daily v5 输出离线测试:四栏/配额/幂等/探索轮转/关注池/LLM 不可用/CLI。全部临时 DB,不联网。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import config
import daily_report
import explore
import llm
import main
import storage
import watchlist

DATE = "2026-12-21"
DATE2 = "2026-12-22"
MARKET = {
    "Rust": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "Go": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "TypeScript": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"},
    "PHP": {"level": "declining", "source": "seed", "updated_at": "2026-12-20"},
}

BASE_SPECS = [
    # full_name, lang, stars, forks, gate, trend
    ("ziglang/zig", "Zig", 1200, 1, "unknown", 0.90),
    ("JetBrains/kotlin", "Kotlin", 420, 1, "unknown", 0.80),
    ("tauri-apps/tauri", "Rust", 900, 3, "pass", 0.70),
    ("tree-sitter/tree-sitter", "Rust", 400, 2, "pass", 0.65),
    ("vitejs/vite", "TypeScript", 600, 2, "pass", 0.60),
    ("ollama/ollama", "Go", 3000, 10, "pass", 0.55),
    ("laravel/laravel", "PHP", 900, 4, "pass", 0.50),
    ("composer/composer", "PHP", 260, 1, "fail", 0.20),
]


def tier2_for(name):
    return {
        "unique_contributors": 8, "commits_30d": 20, "issues_total": 5,
        "issue_close_rate": 0.6, "issue_response_hours": 12.0, "release_count": 2,
        "downloads": 500, "dependents": 12, "dependents_source": "fixture",
        "readme_chars": 100, "readme_excerpt": f"# {name}\nfixture readme",
        "readme_sha": f"rsha-{name}", "latest_commit_sha": f"csha-{name}",
        "missing": [], "errors": {},
    }


def write_day(conn, date, specs=None):
    specs = specs or BASE_SPECS
    for name, lang, stars, forks, gate, trend in specs:
        rid = storage.upsert_repo(conn, {
            "full_name": name, "lang": lang, "lang_bucket": "其他", "age_bucket": "0-30d",
            "stars": stars, "forks": forks, "gate_result": gate, "trend_score": trend,
        })
        storage.write_snapshot(conn, rid, date, stars=stars, forks=forks,
                               tier2=tier2_for(name), meta={"topics": ["fixture"]})
        storage.write_score(conn, rid, date, {
            "v30": 10.0, "v7": 8.0, "a": 0.8, "pulse": 0.2, "growth": 0.5,
            "adoption_growth": 0.4, "community": 0.3, "pulse_penalty": 1.0,
            "trend_score": trend, "is_proxy": 0, "detail": {"missing": []},
        })


class DailyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "daily.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)
        storage.import_market_signals(self.conn, MARKET)
        write_day(self.conn, DATE)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def _generate(self, date=DATE, cfg=None, provider=None, mock_llm=True):
        cfg = cfg or config.AgentConfig()
        return daily_report.generate_daily(
            self.conn, date, cfg=cfg, provider=provider, market=MARKET,
            report_dir=self.report_dir, mock_llm=mock_llm)


class TestDailyOutput(DailyCase):
    def test_four_columns_llm_flow_picks_and_files(self):
        provider = llm.MockLLMProvider()
        report = self._generate(provider=provider)
        cols = report["columns"]
        self.assertEqual(report["llm_status"], "mock")
        self.assertFalse(report["replayed"])
        # P0:分栏按 trend_score 名次(与 gate 无关)
        # 新热点 = 热度前 5
        self.assertEqual([x["full_name"] for x in cols["new_faces"]],
                         ["ziglang/zig", "JetBrains/kotlin", "tauri-apps/tauri",
                          "tree-sitter/tree-sitter", "vitejs/vite"])
        # 值得关注 = 接下来 3 个(LLM 深判),按 LLM quality 降序
        fam = cols["familiar"]
        self.assertEqual(len(fam), 3)
        self.assertEqual({x["full_name"] for x in fam},
                         {"ollama/ollama", "laravel/laravel", "composer/composer"})
        qualities = [x["quality_score"] for x in fam]
        self.assertEqual(qualities, sorted(qualities, reverse=True))
        self.assertTrue(all(x["llm_verdict"] in llm.STRONG_VERDICTS for x in fam))
        self.assertTrue(all(x["evidence"] for x in fam))
        # 8 行全部被新热点(5)+值得关注(3)吃掉,长尾为空 → 观察中为空
        self.assertEqual(cols["explore"], [])
        # shortfall:仅观察中(候选池为空)
        sf = {s["channel"]: s for s in report["shortfalls"]}
        self.assertNotIn("unknown", sf)
        self.assertNotIn("pass", sf)
        self.assertEqual(sf["explore"]["quota"], 2)
        self.assertEqual(sf["explore"]["actual"], 0)
        # LLM 只评判值得关注候选:3 个 × 2 stages
        self.assertEqual(len(provider.calls), 6)
        self.assertEqual({c["full_name"] for c in provider.calls},
                         {"ollama/ollama", "laravel/laravel", "composer/composer"})
        # picks 持久化
        picks = storage.list_picks(self.conn, date=DATE)
        self.assertEqual({p["channel"] for p in picks}, {"unknown", "pass"})
        self.assertEqual(len(picks), 8)
        self.assertTrue(all(p["reason"] for p in picks))
        # 探索池:长尾为空,池为空
        self.assertEqual(explore.list_pool(self.conn), [])
        # 报告文件
        files = report["files"]
        self.assertTrue(os.path.exists(files["json"]))
        self.assertTrue(os.path.exists(files["markdown"]))
        with open(files["json"], encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["date"], DATE)
        self.assertEqual(saved["stats"]["selected"],
                         {"new_faces": 5, "familiar": 3, "explore": 0})
        with open(files["markdown"], encoding="utf-8") as f:
            md = f.read()
        for text in ["新热点", "值得关注", "观察中", "关注池变化", "候选不足", "mock"]:
            self.assertIn(text, md, text)
        # LLM 结果持久化
        self.assertEqual(storage.count_llm_cache(self.conn, "strong"), 3)
        self.assertEqual(len(storage.list_llm_judgments(self.conn, date=DATE, stage="strong")), 3)

    def test_idempotent_same_day_replay(self):
        # seed 一个不在热点/值得关注里的观察项,验证同日重放不重复抽取
        explore.add_repo(self.conn, "x/extra", source="seed")
        provider = llm.MockLLMProvider()
        r1 = self._generate(provider=provider)
        n_calls = len(provider.calls)
        picks1 = storage.list_picks(self.conn, date=DATE)
        r2 = self._generate(provider=provider)
        self.assertTrue(r2["replayed"])
        self.assertEqual(r2["columns"], r1["columns"])
        self.assertEqual(r2["picks"], r1["picks"])
        self.assertEqual(len(provider.calls), n_calls)             # 未重复调用 LLM
        self.assertEqual(storage.list_picks(self.conn, date=DATE), picks1)
        pool = explore.list_pool(self.conn)
        self.assertEqual(pool[0]["full_name"], "x/extra")
        self.assertEqual(pool[0]["draw_count"], 1)                  # 未重复抽取探索池

    def test_llm_unavailable_degrades_without_fabrication(self):
        provider = llm.UnavailableProvider()
        report = self._generate(provider=provider)
        self.assertEqual(report["llm_status"], "unavailable")
        fam = report["columns"]["familiar"]
        self.assertEqual(len(fam), 3)
        # 回退 trend_score 降序;不伪造 LLM 分数/verdict
        trends = [x["trend_score"] for x in fam]
        self.assertEqual(trends, sorted(trends, reverse=True))
        self.assertTrue(all(x["quality_score"] is None for x in fam))
        self.assertTrue(all(x["llm_verdict"] is None for x in fam))
        self.assertEqual(storage.count_llm_cache(self.conn), 0)
        self.assertEqual(storage.list_llm_judgments(self.conn, date=DATE, stage="strong"), [])
        self.assertTrue(report["picks"])

    def test_quotas_override_and_shortfall_annotation(self):
        # 8 行候选,新热点配额 9 → 取全部 8 并标 shortfall;值得关注/观察中无剩余
        cfg = config.AgentConfig(daily_new_faces=9, daily_familiar=1, daily_explore=1)
        report = self._generate(cfg=cfg)
        self.assertEqual(report["quotas"], {"new_faces": 9, "familiar": 1, "explore": 1})
        self.assertEqual(len(report["columns"]["new_faces"]), 8)
        self.assertEqual(len(report["columns"]["familiar"]), 0)
        self.assertEqual(len(report["columns"]["explore"]), 0)
        sf = {s["channel"]: s for s in report["shortfalls"]}
        self.assertIn("unknown", sf)
        self.assertEqual(sf["unknown"]["quota"], 9)
        self.assertEqual(sf["unknown"]["actual"], 8)
        self.assertIn("pass", sf)
        self.assertIn("explore", sf)

    def test_forks_never_affect_routing_or_trend(self):
        # forks 只用于展示:改 forks 不应改变分栏/trend_score/gate
        report_a = self._generate()
        names_a = {k: [x["full_name"] for x in report_a["columns"][k]]
                   for k in ("new_faces", "familiar", "explore")}
        with tempfile.TemporaryDirectory() as td:
            conn2 = storage.connect(os.path.join(td, "t.db"))
            storage.init_db(conn2)
            try:
                specs = [list(s) for s in BASE_SPECS]
                for s in specs:
                    if s[0] == "composer/composer":
                        s[3] = 999999
                    if s[0] == "tauri-apps/tauri":
                        s[3] = 0
                write_day(conn2, DATE, [tuple(s) for s in specs])
                report_b = daily_report.generate_daily(
                    conn2, DATE, cfg=config.AgentConfig(), provider=llm.MockLLMProvider(),
                    market=MARKET, report_dir=td, mock_llm=True)
            finally:
                conn2.close()
        names_b = {k: [x["full_name"] for x in report_b["columns"][k]]
                   for k in ("new_faces", "familiar", "explore")}
        self.assertEqual(names_a, names_b)

    def test_cached_explore_draw_overlapping_top_is_filtered(self):
        # 模拟同日重生成:last_draw 缓存了已在热点里的项目 → 不应跨栏重复
        explore._set_last_draw(self.conn, DATE, [{
            "repo_id": 1, "full_name": "ziglang/zig", "lang": "Zig", "lang_bucket": "其他",
            "seed_rank": None, "draw_count": 1, "cycle": 0, "last_drawn_date": DATE,
            "source": "seed",
        }])
        report = self._generate()
        names = [x["full_name"] for x in report["columns"]["explore"]]
        self.assertNotIn("ziglang/zig", names)

    def test_empty_data_report(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "empty.db")
            conn = storage.connect(db)
            storage.init_db(conn)
            try:
                report = daily_report.generate_daily(
                    conn, DATE, cfg=config.AgentConfig(), provider=llm.MockLLMProvider(),
                    market={}, report_dir=td)
                self.assertEqual(report["stats"]["unknown"], 0)
                self.assertEqual(report["picks"], [])
                self.assertEqual(report["columns"]["new_faces"], [])
                self.assertTrue(os.path.exists(report["files"]["json"]))
            finally:
                conn.close()


class TestDailyRotationAndWatchlist(DailyCase):
    def test_explore_rotation_across_days_and_excludes_pass(self):
        specs = list(BASE_SPECS) + [
            ("f/one", "PHP", 100, 1, "fail", 0.1),
            ("f/two", "PHP", 100, 1, "fail", 0.1),
            ("f/three", "PHP", 100, 1, "fail", 0.1),
        ]
        write_day(self.conn, DATE, specs)
        write_day(self.conn, DATE2, specs)
        # 显式 seed 探索池(故意把 pass 项目也放进去,验证不会混入熟悉项)
        explore.seed_pool(self.conn, ["tauri-apps/tauri", "f/one", "f/two", "f/three",
                                      "composer/composer"], source="seed", reset=True)
        r1 = self._generate(date=DATE)
        day1 = [x["full_name"] for x in r1["columns"]["explore"]]
        self.assertEqual(day1, ["f/one", "f/two"])
        self.assertNotIn("tauri-apps/tauri", day1)
        r2 = self._generate(date=DATE2)
        day2 = [x["full_name"] for x in r2["columns"]["explore"]]
        self.assertEqual(day2, ["f/three"])     # 不重复 day1;composer 已在「值得关注」被排除
        self.assertTrue(set(day1).isdisjoint(set(day2)))
        for name in day1 + day2:
            self.assertNotIn(name, [x["full_name"] for x in r1["columns"]["familiar"]])

    def test_watchlist_changes_added_removed_changed(self):
        watchlist.add(self.conn, "tauri-apps/tauri", date=DATE, note="track")
        watchlist.add(self.conn, "ollama/ollama", date=DATE, note="track2")
        r1 = self._generate(date=DATE)
        wl1 = r1["columns"]["watchlist_changes"]
        self.assertEqual(sorted(x["full_name"] for x in wl1["added"]),
                         ["ollama/ollama", "tauri-apps/tauri"])
        self.assertEqual(wl1["removed"], [])
        self.assertEqual(wl1["changed"], [])
        # 第二天:rust-tool stars/trend 变化,agent-kit 移出
        specs2 = []
        for s in BASE_SPECS:
            if s[0] == "tauri-apps/tauri":
                specs2.append((s[0], s[1], 1500, s[3], s[4], 0.95))
            else:
                specs2.append(s)
        write_day(self.conn, DATE2, specs2)
        watchlist.remove(self.conn, "ollama/ollama", date=DATE2)
        r2 = self._generate(date=DATE2)
        wl2 = r2["columns"]["watchlist_changes"]
        self.assertEqual([x["full_name"] for x in wl2["removed"]], ["ollama/ollama"])
        self.assertEqual([x["full_name"] for x in wl2["changed"]], ["tauri-apps/tauri"])
        self.assertIn("stars", wl2["changed"][0]["diffs"])
        self.assertEqual(wl2["added"], [])
        # 关注池持久化
        names = [x["full_name"] for x in watchlist.list_watchlist(self.conn)]
        self.assertEqual(names, ["tauri-apps/tauri"])


class TestDailyCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "cli.db")
        self.report_dir = os.path.join(self._tmp.name, "reports")
        conn = storage.connect(self.db)
        storage.init_db(conn)
        storage.import_market_signals(conn, MARKET)
        write_day(conn, DATE)
        write_day(conn, DATE2)
        conn.close()

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_daily_cli_with_mock_llm(self):
        rc, out = self._run(["--daily", "--db", self.db, "--date", DATE,
                             "--report-dir", self.report_dir, "--llm-mock"])
        self.assertEqual(rc, 0)
        for text in ["v5 四栏", "新热点(按热度分 · 主角)", "值得关注(热度列前 · LLM 深判)",
                     "观察中(探索池轮转)", "关注池变化", "LLM 状态: mock",
                     "统计: unknown=2 pass=5 fail=1", "报告文件:"]:
            self.assertIn(text, out, text)
        self.assertTrue(os.path.exists(os.path.join(self.report_dir, f"daily-{DATE}.md")))
        self.assertTrue(os.path.exists(os.path.join(self.report_dir, f"daily-{DATE}.json")))
        # unknown 来源拆解:Zig / Kotlin 不在 MARKET(seed 未覆盖)→ coverage_gap=2
        conn = storage.connect(self.db)
        try:
            report = storage.get_daily_report(conn, DATE)
        finally:
            conn.close()
        ub = report.get("unknown_breakdown") or {}
        self.assertEqual(ub.get("coverage_gap"), 2)
        self.assertEqual(ub.get("languages"), {"Kotlin": 1, "Zig": 1})
        self.assertEqual(ub.get("stale_signal"), 0)

    def test_daily_cli_without_key_reports_unavailable(self):
        env = dict(os.environ)
        env.pop("LLM_API_KEY", None)
        with mock.patch.dict(os.environ, env, clear=True):
            rc, out = self._run(["--daily", "--db", self.db, "--date", DATE,
                                 "--report-dir", self.report_dir])
        self.assertEqual(rc, 0)
        self.assertIn("LLM 状态: unavailable", out)
        self.assertIn("未伪造", out)
        conn = storage.connect(self.db)
        try:
            report = storage.get_daily_report(conn, DATE)
            self.assertEqual(report["llm_status"], "unavailable")
            self.assertEqual(storage.count_llm_cache(conn), 0)
        finally:
            conn.close()

    def test_daily_cli_invalid_date(self):
        rc, _ = self._run(["--daily", "--db", self.db, "--date", "2026/12/21"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
