"""市场信号/锚定源离线测试:seed 导入 DB、手工更新保留、锚定源接口默认关闭。"""
import json
import os
import tempfile
import unittest

import adapters
import anchors
import storage


def load_seed():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


class TestSeedAndAnchors(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.conn = storage.connect(os.path.join(self._tmp.name, "a.db"))
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_seed_import_preserves_fields_and_does_not_overwrite_manual(self):
        seed = load_seed()
        signals, seeded = anchors.ensure_seed_loaded(self.conn, seed_data=seed)
        self.assertTrue(seeded)
        self.assertEqual(len(signals), 7)
        for stack, sig in seed.items():
            self.assertEqual(signals[stack]["level"], sig["level"])
            self.assertEqual(signals[stack]["source"], sig["source"])
            self.assertEqual(signals[stack]["updated_at"], sig["updated_at"])
        # 手工更新后再次 ensure 不会覆盖
        storage.upsert_market_signal(self.conn, "Rust", "neutral", "manual", "2026-12-21")
        signals2, seeded2 = anchors.ensure_seed_loaded(self.conn, seed_data=seed)
        self.assertFalse(seeded2)
        self.assertEqual(signals2["Rust"]["level"], "neutral")
        self.assertEqual(signals2["Rust"]["source"], "manual")
        self.assertEqual(signals2["PHP"]["level"], "declining")      # 其他行仍保留

    def test_seed_file_untouched(self):
        before = load_seed()
        anchors.ensure_seed_loaded(self.conn, seed_path=os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json"))
        self.assertEqual(load_seed(), before)

    def test_no_external_anchor_enabled_by_default(self):
        self.assertEqual(anchors.enabled_anchors(env={}), [])
        self.assertEqual(anchors.apply_anchor_sources(self.conn, env={}), 0)
        self.assertFalse(anchors.NullAnchorSource().enabled({}))
        # dependents 适配器默认关闭(无 GH_TOKEN 时)
        self.assertIsInstance(adapters.get_dependents_adapter(env={}), adapters.NullDependentsAdapter)

    def test_json_snapshot_anchor_only_when_path_given(self):
        self.assertFalse(anchors.JsonSnapshotAnchor(None).enabled({}))
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "snap.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"Kotlin": {"level": "rising", "source": "手工快照", "updated_at": "2026-12-20"}}, f)
            a = anchors.JsonSnapshotAnchor(p)
            self.assertTrue(a.enabled({}))
            items = a.fetch({})
            self.assertEqual(items[0]["stack"], "Kotlin")
            self.assertEqual(items[0]["source"], "手工快照")
            self.assertEqual(anchors.apply_anchor_sources(self.conn, adapters=[a], env={}), 1)
            got = storage.get_market_signals(self.conn)
            self.assertEqual(got["Kotlin"]["level"], "rising")
            self.assertEqual(got["Kotlin"]["updated_at"], "2026-12-20")


if __name__ == "__main__":
    unittest.main()
