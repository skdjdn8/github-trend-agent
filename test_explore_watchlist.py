"""探索池与最小关注池离线测试:临时 DB,不联网。"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import explore
import main
import storage
import watchlist


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "ew.db")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()


class TestExplorePool(TempDbCase):
    def test_duplicate_injection_is_idempotent(self):
        self.assertTrue(explore.add_repo(self.conn, "a/one", source="seed")["added"])
        self.assertFalse(explore.add_repo(self.conn, "a/one", source="seed")["added"])
        self.assertEqual(len(explore.list_pool(self.conn)), 1)
        added = explore.seed_pool(self.conn, ["a/one", "a/two", "a/one"], source="seed")
        self.assertEqual(added, 1)
        self.assertEqual([x["full_name"] for x in explore.list_pool(self.conn)], ["a/one", "a/two"])

    def test_only_fail_rows_injected_never_pass_or_unknown(self):
        rows = [
            {"full_name": "p/pass", "route": "pass"},
            {"full_name": "u/unknown", "route": "unknown"},
            {"full_name": "f/fail", "route": "fail"},
            {"full_name": "f/fail2", "gate_result": "fail"},
        ]
        self.assertEqual(explore.inject_fail_rows(self.conn, rows), 2)
        self.assertEqual(explore.inject_fail_rows(self.conn, rows), 0)   # 重复注入幂等
        names = [x["full_name"] for x in explore.list_pool(self.conn)]
        self.assertEqual(sorted(names), ["f/fail", "f/fail2"])

    def test_rotation_no_repeat_until_exhausted(self):
        explore.seed_pool(self.conn, ["a/1", "a/2", "a/3"], source="seed")
        d1 = explore.draw(self.conn, "2026-12-18", n=1)
        d2 = explore.draw(self.conn, "2026-12-19", n=1)
        d3 = explore.draw(self.conn, "2026-12-20", n=1)
        self.assertEqual([x["full_name"] for x in d1 + d2 + d3], ["a/1", "a/2", "a/3"])
        self.assertEqual([x["cycle"] for x in d1 + d2 + d3], [0, 0, 0])
        # 耗尽后进入下一周期
        d4 = explore.draw(self.conn, "2026-12-21", n=1)
        self.assertEqual(d4[0]["full_name"], "a/1")
        self.assertEqual(d4[0]["cycle"], 1)
        self.assertEqual(d4[0]["draw_count"], 2)

    def test_partial_exhaustion_does_not_repeat_same_day(self):
        explore.seed_pool(self.conn, ["a/1", "a/2", "a/3"], source="seed")
        d1 = explore.draw(self.conn, "2026-12-18", n=2)
        self.assertEqual([x["full_name"] for x in d1], ["a/1", "a/2"])
        d2 = explore.draw(self.conn, "2026-12-19", n=2)
        self.assertEqual([x["full_name"] for x in d2], ["a/3"])      # 只剩 1 个,不重复
        d3 = explore.draw(self.conn, "2026-12-20", n=2)
        self.assertEqual(sorted(x["full_name"] for x in d3), ["a/1", "a/2"])
        self.assertTrue(all(x["cycle"] == 1 for x in d3))

    def test_empty_pool_draw_returns_empty(self):
        self.assertEqual(explore.draw(self.conn, "2026-12-21", n=2), [])

    def test_deterministic_random_with_seed(self):
        names = [f"r/{i}" for i in range(6)]
        explore.seed_pool(self.conn, names, source="seed")
        a = [x["full_name"] for x in explore.draw(self.conn, "2026-12-21", n=2, seed="alpha")]
        explore.seed_pool(self.conn, names, source="seed", reset=True)
        b = [x["full_name"] for x in explore.draw(self.conn, "2026-12-21", n=2, seed="alpha")]
        self.assertEqual(a, b)                                    # 同 seed 确定性
        sequences = set()
        for s in ["alpha", "beta", "gamma", "delta", "eps", "zeta"]:
            explore.seed_pool(self.conn, names, source="seed", reset=True)
            sequences.add(tuple(x["full_name"] for x in explore.draw(
                self.conn, "2026-12-21", n=2, seed=s)))
        self.assertGreater(len(sequences), 1)                     # 不同 seed 有差异

    def test_reorder_changes_priority(self):
        explore.seed_pool(self.conn, ["a/1", "a/2", "a/3"], source="seed")
        explore.reorder_pool(self.conn, ["a/3", "a/1"])
        got = [explore.draw(self.conn, "2026-12-18", n=1)[0]["full_name"],
               explore.draw(self.conn, "2026-12-19", n=1)[0]["full_name"],
               explore.draw(self.conn, "2026-12-20", n=1)[0]["full_name"]]
        self.assertEqual(got, ["a/3", "a/1", "a/2"])

    def test_remove_disables_item(self):
        explore.seed_pool(self.conn, ["a/1", "a/2"], source="seed")
        self.assertTrue(explore.remove_repo(self.conn, "a/1"))
        self.assertFalse(explore.remove_repo(self.conn, "nope/x"))
        self.assertEqual([x["full_name"] for x in explore.list_pool(self.conn)], ["a/2"])


class TestWatchlist(TempDbCase):
    def _repo(self, name, stars=100, gate="pass", trend=0.5):
        rid = storage.upsert_repo(self.conn, {"full_name": name, "stars": stars,
                                              "gate_result": gate, "trend_score": trend})
        return rid

    def test_add_remove_list_and_events(self):
        self._repo("a/tool")
        r = watchlist.add(self.conn, "a/tool", date="2026-12-20", note="keep", source="manual")
        self.assertEqual(r["action"], "added")
        self.assertEqual(watchlist.add(self.conn, "a/tool", date="2026-12-20")["action"], "unchanged")
        items = watchlist.list_watchlist(self.conn)
        self.assertEqual([x["full_name"] for x in items], ["a/tool"])
        events = watchlist.list_events(self.conn, date="2026-12-20")
        self.assertEqual([(e["full_name"], e["action"]) for e in events], [("a/tool", "added")])
        self.assertEqual(watchlist.remove(self.conn, "a/tool", date="2026-12-20")["action"], "removed")
        self.assertEqual(watchlist.list_watchlist(self.conn), [])
        self.assertEqual(watchlist.remove(self.conn, "a/tool")["action"], "unchanged")
        self.assertEqual(watchlist.remove(self.conn, "no/such")["action"], "not_found")
        # 重新加入 → 新 added 事件
        self.assertEqual(watchlist.add(self.conn, "a/tool", date="2026-12-21")["action"], "added")
        evs = [(e["date"], e["action"]) for e in watchlist.list_events(self.conn)]
        self.assertEqual(evs, [("2026-12-20", "added"), ("2026-12-20", "removed"),
                               ("2026-12-21", "added")])

    def test_daily_changes_added_removed_changed_and_idempotent(self):
        self._repo("a/tool", stars=100, gate="pass", trend=0.5)
        watchlist.add(self.conn, "a/tool", date="2026-12-20")
        c1 = watchlist.daily_changes(self.conn, "2026-12-20",
                                     state_by_name={"a/tool": {"stars": 100, "gate_result": "pass",
                                                               "trend_score": 0.5}})
        self.assertEqual([x["full_name"] for x in c1["added"]], ["a/tool"])
        self.assertEqual(c1["removed"], [])
        self.assertEqual(c1["changed"], [])            # 首次无上一日快照,不算 changed
        # 第二天 stars/gate/trend 变化 → changed
        c2 = watchlist.daily_changes(self.conn, "2026-12-21",
                                     state_by_name={"a/tool": {"stars": 150, "gate_result": "unknown",
                                                               "trend_score": 0.8}})
        self.assertEqual(len(c2["changed"]), 1)
        self.assertIn("stars", c2["changed"][0]["diffs"])
        self.assertIn("gate_result", c2["changed"][0]["diffs"])
        # 同日重算幂等:不新增事件,结果一致
        c2b = watchlist.daily_changes(self.conn, "2026-12-21",
                                      state_by_name={"a/tool": {"stars": 150, "gate_result": "unknown",
                                                                "trend_score": 0.8}})
        self.assertEqual(len(c2b["changed"]), 1)
        changed_events = [e for e in watchlist.list_events(self.conn) if e["action"] == "changed"]
        self.assertEqual(len(changed_events), 1)
        # 第三日 remove → removed
        watchlist.remove(self.conn, "a/tool", date="2026-12-22")
        c3 = watchlist.daily_changes(self.conn, "2026-12-22", state_by_name={})
        self.assertEqual([x["full_name"] for x in c3["removed"]], ["a/tool"])
        self.assertEqual(c3["changed"], [])

    def test_watchlist_cli_commands(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main.main(["--watchlist-add", "a/tool", "--watchlist-note", "n",
                                        "--date", "2026-12-20", "--db", self.db]), 0)
            self.assertEqual(main.main(["--watchlist-list", "--db", self.db]), 0)
        text = out.getvalue()
        self.assertIn("关注池 added: a/tool", text)
        self.assertIn("a/tool", text)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main.main(["--watchlist-remove", "a/tool", "--date", "2026-12-21",
                                        "--db", self.db]), 0)

    def test_explore_cli_commands(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main.main(["--explore-seed", "a/1", "a/2", "a/1",
                                        "--db", self.db]), 0)
            self.assertEqual(main.main(["--explore-add", "a/3", "--db", self.db]), 0)
            self.assertEqual(main.main(["--explore-reorder", "a/2", "a/1", "--db", self.db]), 0)
            self.assertEqual(main.main(["--explore-list", "--db", self.db]), 0)
        text = out.getvalue()
        self.assertIn("探索池 seed", text)
        self.assertIn("探索池重排", text)
        conn = storage.connect(self.db)
        try:
            pool = explore.list_pool(conn)
        finally:
            conn.close()
        self.assertEqual([x["full_name"] for x in pool], ["a/2", "a/1", "a/3"])


if __name__ == "__main__":
    unittest.main()
