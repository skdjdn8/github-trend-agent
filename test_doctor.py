"""--doctor 就绪检查测试:状态正确且绝不泄露密钥。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import config
import doctor


class _FakeAdapter:
    name = "fake"
    def configured(self):
        return True


class DoctorCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "doctor.db")
        self.cfg = config.AgentConfig(
            db_path=self.db,
            llm_providers=[{"name": "deepseek", "base_url": "https://api.deepseek.com/v1",
                            "api_key_env": "DeepSeek",
                            "models": {"cheap": "deepseek-flash", "strong": "deepseek-v4-pro"}}],
            llm_stage={"cheap": "deepseek:deepseek-flash", "strong": "deepseek:deepseek-v4-pro"},
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_report_is_correct_and_does_not_leak_keys(self):
        env = {"GH_TOKEN": "gh-secret-abc", "DeepSeek": "sk-secret-xyz"}
        with mock.patch.object(doctor.github_api, "gh_rate_limit", return_value={
                "core": {"limit": 5000, "remaining": 4999, "reset": 123},
                "search": {"limit": 30, "remaining": 29, "reset": 456}}), \
                mock.patch.object(doctor.adapters, "get_dependents_adapter",
                                  return_value=_FakeAdapter()):
            report = doctor.collect_report(self.cfg, env=env)
        self.assertEqual(report["gh"]["token"], "configured")
        self.assertEqual(report["llm"]["status"], "configured")
        self.assertEqual(report["llm"]["provider"], "registry")
        self.assertEqual(report["adoption"]["name"], "fake")
        self.assertEqual(report["db"]["status"], "ok")
        self.assertEqual(doctor.exit_code(report), 0)

        text = json.dumps(report, ensure_ascii=False, default=str)
        self.assertNotIn("gh-secret-abc", text)
        self.assertNotIn("sk-secret-xyz", text)
        buf = io.StringIO()
        with redirect_stdout(buf):
            doctor.print_report(report)
        self.assertNotIn("gh-secret-abc", buf.getvalue())
        self.assertNotIn("sk-secret-xyz", buf.getvalue())

    def test_missing_credentials_is_nonzero(self):
        env = {}
        with mock.patch.object(doctor.github_api, "gh_rate_limit",
                               side_effect=RuntimeError("offline")), \
                mock.patch.object(doctor.adapters, "get_dependents_adapter",
                                  return_value=_FakeAdapter()):
            report = doctor.collect_report(self.cfg, env=env)
        self.assertEqual(report["gh"]["token"], "missing")
        self.assertEqual(report["llm"]["status"], "unavailable")
        self.assertEqual(doctor.exit_code(report), 1)


if __name__ == "__main__":
    unittest.main()
