"""M3 飞轮(晋升/降级/淘汰 + 探索预算)离线测试:临时 DB,fixture 明确标记。"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import config
import feedback
import flywheel
import main
import profile as profile_mod
import storage
import watchlist

DATE = "2026-12-21"


class FlywheelCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "fw.db")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)
        self.cfg = config.AgentConfig()

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def _repo(self, name, lang="Go"):
        return storage.upsert_repo(self.conn, {"full_name": name, "lang": lang,
                                               "lang_bucket": "Go", "age_bucket": "0-30d",
                                               "stars": 100})

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def _budget(self):
        return (profile_mod.get_profile(self.conn) or {}).get("explore_budget")


class TestFlywheel(FlywheelCase):
    def test_promotion_threshold_event_and_idempotent(self):
        rid = self._repo("go/promote")
        feedback.record(self.conn, "go/promote", "up", date=DATE, source="offline_fixture")
        # 1 个正向不足默认门槛 2 → 不晋升
        r0 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r0["counts"]["promote"], 0)
        self.assertEqual(watchlist.list_watchlist(self.conn), [])
        feedback.record(self.conn, "go/promote", "star", date=DATE, source="offline_fixture")
        r1 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r1["counts"]["promote"], 1)
        wl = watchlist.list_watchlist(self.conn)
        self.assertEqual([w["full_name"] for w in wl], ["go/promote"])
        self.assertEqual(wl[0]["source"], "flywheel")
        self.assertIn("flywheel:promote", wl[0]["note"])
        evs = watchlist.list_events(self.conn, date=DATE)
        self.assertEqual([(e["full_name"], e["action"]) for e in evs], [("go/promote", "added")])
        fwe = flywheel.list_flywheel_events(self.conn, date=DATE)
        self.assertEqual([(e["full_name"], e["action"]) for e in fwe], [("go/promote", "promote")])
        # 重复运行幂等:不重复加事件
        r2 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r2["counts"]["promote"], 0)
        self.assertEqual(len(watchlist.list_events(self.conn)), 1)
        self.assertEqual(len(flywheel.list_flywheel_events(self.conn)), 1)
        self.assertEqual(len(watchlist.list_watchlist(self.conn)), 1)
        self.assertEqual(len(watchlist.list_watchlist(self.conn, active_only=False)), 1)

    def test_negative_feedback_eliminates_keeps_history_and_reduces_budget(self):
        self._repo("php/bad", "PHP")
        watchlist.add(self.conn, "php/bad", date="2026-12-01", source="manual", note="keep-me")
        feedback.record(self.conn, "php/bad", "down", date="2026-12-20", source="offline_fixture")
        # 1 个 down 不足门槛(此次运行会建立默认画像预算)
        r0 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r0["counts"]["eliminate"], 0)
        before = self._budget()
        self.assertEqual(before, self.cfg.explore_budget_default)
        feedback.record(self.conn, "php/bad", "down", date="2026-12-21", source="offline_fixture")
        r1 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r1["counts"]["eliminate"], 1)
        self.assertEqual(watchlist.list_watchlist(self.conn), [])
        all_rows = watchlist.list_watchlist(self.conn, active_only=False)
        self.assertEqual(len(all_rows), 1)                       # 保留历史行,不静默删数据
        self.assertFalse(all_rows[0]["active"])
        self.assertIsNotNone(all_rows[0]["removed_at"])
        self.assertIn("keep-me", all_rows[0]["note"])
        self.assertIn("[flywheel eliminate", all_rows[0]["note"])
        rem = [e for e in watchlist.list_events(self.conn) if e["action"] == "removed"]
        self.assertEqual(len(rem), 1)
        self.assertIn("flywheel:eliminate", rem[0]["detail"])
        fwe = flywheel.list_flywheel_events(self.conn, date=DATE)
        self.assertEqual([e["action"] for e in fwe], ["eliminate"])
        self.assertLess(self._budget(), before)
        self.assertEqual(self._budget(), max(self.cfg.flywheel_explore_budget_min, before - 1))
        # 重复运行幂等:不再产生动作/事件
        r2 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r2["counts"]["eliminate"], 0)
        self.assertEqual(len(flywheel.list_flywheel_events(self.conn)), 1)
        self.assertEqual(self._budget(), max(self.cfg.flywheel_explore_budget_min, before - 1))

    def test_idle_demotion_without_interaction(self):
        self._repo("old/idle", "Rust")
        self._repo("new/fresh", "Rust")
        watchlist.add(self.conn, "old/idle", date="2026-12-01", source="manual")
        watchlist.add(self.conn, "new/fresh", date="2026-12-18", source="manual")
        # 把 old/idle 的加入时间改到 20 天前(模拟长期零互动)
        self.conn.execute(
            "UPDATE watchlist SET added_at = ? WHERE repo_id = (SELECT id FROM repos WHERE full_name = ?)",
            ("2026-12-01T00:00:00+00:00", "old/idle"))
        self.conn.commit()
        r = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r["counts"]["demote"], 1)
        self.assertEqual(r["counts"]["eliminate"], 0)
        active = [w["full_name"] for w in watchlist.list_watchlist(self.conn)]
        self.assertEqual(active, ["new/fresh"])
        all_rows = {w["full_name"]: w for w in watchlist.list_watchlist(self.conn, active_only=False)}
        self.assertFalse(all_rows["old/idle"]["active"])
        self.assertIn("[flywheel demote", all_rows["old/idle"]["note"])
        fwe = flywheel.list_flywheel_events(self.conn, date=DATE)
        self.assertEqual([e["action"] for e in fwe], ["demote"])
        # 有近期互动的关注池项目不被降级(即使无反馈,加入仅 3 天)
        r2 = flywheel.run(self.conn, date=DATE, cfg=self.cfg)
        self.assertEqual(r2["counts"]["demote"], 0)

    def test_window_and_custom_thresholds(self):
        cfg = config.AgentConfig(flywheel_window_days=7, flywheel_promote_min_positive=1,
                                 flywheel_negative_eliminate=1, flywheel_idle_days=5)
        self._repo("go/one")
        feedback.record(self.conn, "go/one", "up", date="2026-12-01", source="manual")  # 窗口外
        r0 = flywheel.run(self.conn, date=DATE, cfg=cfg)
        self.assertEqual(r0["counts"]["promote"], 0)
        feedback.record(self.conn, "go/one", "up", date="2026-12-20", source="manual")  # 窗口内
        r1 = flywheel.run(self.conn, date=DATE, cfg=cfg)
        self.assertEqual(r1["counts"]["promote"], 1)
        # 负向门槛 1 → 一个 down 即淘汰
        feedback.record(self.conn, "go/one", "down", date="2026-12-21", source="manual")
        r2 = flywheel.run(self.conn, date=DATE, cfg=cfg)
        self.assertEqual(r2["counts"]["eliminate"], 1)
        # 窗口外旧 down 不再阻止晋升/触发淘汰
        self._repo("go/two")
        feedback.record(self.conn, "go/two", "down", date="2026-11-01", source="manual")
        feedback.record(self.conn, "go/two", "up", date="2026-12-20", source="manual")
        r3 = flywheel.run(self.conn, date=DATE, cfg=cfg)
        self.assertEqual(r3["counts"]["promote"], 1)

    def test_dry_run_does_not_write(self):
        self._repo("go/p")
        self._repo("php/n", "PHP")
        watchlist.add(self.conn, "php/n", date="2026-12-01", source="manual")
        feedback.record(self.conn, "go/p", "up", date=DATE, source="offline_fixture")
        feedback.record(self.conn, "go/p", "star", date=DATE, source="offline_fixture")
        feedback.record(self.conn, "php/n", "down", date=DATE, source="offline_fixture")
        feedback.record(self.conn, "php/n", "down", date="2026-12-20", source="offline_fixture")
        plan = flywheel.run(self.conn, date=DATE, cfg=self.cfg, dry_run=True)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["counts"]["promote"], 1)
        self.assertEqual(plan["counts"]["eliminate"], 1)
        self.assertEqual(plan["budget"]["delta"], -1)
        # 未写任何状态
        self.assertEqual([w["full_name"] for w in watchlist.list_watchlist(self.conn)], ["php/n"])
        self.assertEqual(flywheel.list_flywheel_events(self.conn), [])
        self.assertIsNone(profile_mod.get_profile(self.conn))
        self.assertEqual(len([e for e in watchlist.list_events(self.conn)
                              if e["action"] == "added"]), 1)

    def test_budget_floor_and_ceiling(self):
        cfg = config.AgentConfig(flywheel_explore_budget_min=1, flywheel_explore_budget_max=3)
        for i in range(3):
            self._repo(f"php/n{i}", "PHP")
            watchlist.add(self.conn, f"php/n{i}", date="2026-12-01", source="manual")
            feedback.record(self.conn, f"php/n{i}", "down", date="2026-12-20", source="manual")
            feedback.record(self.conn, f"php/n{i}", "down", date="2026-12-21", source="manual")
        r = flywheel.run(self.conn, date=DATE, cfg=cfg)
        self.assertEqual(r["counts"]["eliminate"], 3)
        self.assertEqual(self._budget(), 1)                     # 不会低于下限 1
        self.assertLessEqual(self._budget(), cfg.flywheel_explore_budget_max)

    def test_flywheel_cli_and_daily_change_event(self):
        self._repo("go/cli")
        feedback.record(self.conn, "go/cli", "up", date=DATE, source="offline_fixture")
        feedback.record(self.conn, "go/cli", "star", date=DATE, source="offline_fixture")
        rc, out = self._run(["--flywheel-dry-run", "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("飞轮(dry-run)", out)
        self.assertIn("promote: go/cli", out)
        self.assertIn("探索预算: 2 -> 2", out)
        # dry-run 未晋升
        self.assertEqual(watchlist.list_watchlist(self.conn), [])
        rc, out = self._run(["--flywheel", "--date", DATE, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("飞轮(applied)", out)
        self.assertIn("promote: go/cli", out)
        self.assertEqual([w["full_name"] for w in watchlist.list_watchlist(self.conn)], ["go/cli"])
        # 晋升事件进入 daily 关注池变化口径
        changes = watchlist.daily_changes(self.conn, date=DATE, state_by_name={})
        self.assertIn("go/cli", [x["full_name"] for x in changes["added"]])
        # 再跑一次无动作
        rc, out = self._run(["--flywheel", "--date", DATE, "--db", self.db])
        self.assertIn("(无动作)", out)


if __name__ == "__main__":
    unittest.main()
