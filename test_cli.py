"""CLI/配置离线测试:临时 DB,不联网。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import config
import main
import storage


class TestConfig(unittest.TestCase):
    def test_env_overrides_thresholds(self):
        cfg = config.load_config(env={"ADOPTION_MIN_DEPENDENTS": "3", "ADOPTION_MIN_DOWNLOADS": "50"})
        self.assertEqual(cfg.adoption_min_dependents, 3)
        self.assertEqual(cfg.adoption_min_downloads, 50)
        self.assertEqual(cfg.window_days, 90)

    def test_json_file_and_env_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "cfg.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"adoption_min_dependents": 7, "window_days": 120, "skip_tier2": True}, f)
            cfg = config.load_config(p, env={"ADOPTION_MIN_DEPENDENTS": "9"})
            self.assertEqual(cfg.adoption_min_dependents, 9)
            self.assertEqual(cfg.window_days, 120)
            self.assertTrue(cfg.skip_tier2)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            config.load_config(env={"ADOPTION_MIN_DEPENDENTS": "abc"})
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "cfg.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"unknown_key": 1}, f)
            with self.assertRaises(ValueError):
                config.load_config(p, env={})

    def test_bool_config_not_silently_inverted(self):
        # 字符串 "false" 必须解析为 False,不能像 bool("false")==True 那样被静默反转
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "cfg.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"skip_tier2": "false"}, f)
            cfg = config.load_config(p, env={})
            self.assertFalse(cfg.skip_tier2)
        # 真布尔与 "true" 字符串都接受;垃圾值报错
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "cfg.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"offline": "true"}, f)
            self.assertTrue(config.load_config(p, env={}).offline)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"skip_tier2": "not-a-bool"}, f)
            with self.assertRaises(ValueError):
                config.load_config(p, env={})


class TestDbCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "cli.db")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()

    def test_init_db_creates_schema(self):
        rc, out = self._run(["--init-db", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("DB 已初始化", out)
        conn = storage.connect(self.db)
        try:
            self.assertEqual(storage.schema_version(conn), storage.SCHEMA_VERSION)
        finally:
            conn.close()

    def test_import_seed_and_set_signal_preserve_fields(self):
        rc, out = self._run(["--import-seed", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("已导入市场信号 7 条", out)
        rc, out = self._run(["--set-signal", "Zig", "--level", "rising",
                             "--source", "手工", "--updated-at", "2026-12-19", "--db", self.db])
        self.assertEqual(rc, 0)
        conn = storage.connect(self.db)
        try:
            sigs = storage.get_market_signals(conn)
        finally:
            conn.close()
        self.assertEqual(sigs["Rust"]["level"], "rising")          # seed level 未被改动
        self.assertEqual(sigs["Zig"], {"level": "rising", "source": "手工", "updated_at": "2026-12-19"})
        rc, out = self._run(["--show-market", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("Zig", out)

    def test_set_signal_requires_valid_level(self):
        rc, _ = self._run(["--set-signal", "Zig", "--db", self.db])
        self.assertEqual(rc, 2)
        rc, _ = self._run(["--set-signal", "Zig", "--level", "boom", "--db", self.db])
        self.assertEqual(rc, 2)

    def test_mock_does_not_touch_default_db(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False), redirect_stdout(out):
            os.environ.pop("TREND_AGENT_DB", None)
            rc = main.main(["--mock"])
        self.assertEqual(rc, 0)
        self.assertIn("统计(gate 标签分布): unknown=1 pass=3 fail=1", out.getvalue())


if __name__ == "__main__":
    unittest.main()
