"""通知渠道测试:渠道选择、Server酱/PushPlus 发送、摘要生成、趋势解读。"""
import json
import unittest

import llm
import notify


class FakeResp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._data


class TestNotify(unittest.TestCase):
    def test_get_notifier_selects_channel(self):
        self.assertIsInstance(notify.get_notifier(env={}), notify.NullNotifier)
        self.assertIsInstance(
            notify.get_notifier(env={"NOTIFY_CHANNEL": "serverchan", "SERVERCHAN_SEND_KEY": "k"}),
            notify.ServerChanNotifier)
        self.assertIsInstance(
            notify.get_notifier(env={"NOTIFY_CHANNEL": "pushplus", "PUSHPLUS_TOKEN": "t"}),
            notify.PushPlusNotifier)

    def test_serverchan_send_ok(self):
        n = notify.ServerChanNotifier("SCTxxx", urlopen_fn=lambda req, timeout=None: FakeResp({"code": 0, "message": "ok"}))
        self.assertTrue(n.available())
        r = n.send("标题", "内容")
        self.assertTrue(r["ok"])
        self.assertEqual(r["channel"], "serverchan")

    def test_serverchan_send_fail(self):
        n = notify.ServerChanNotifier("SCTxxx", urlopen_fn=lambda req, timeout=None: FakeResp({"code": 40001, "message": "bad key"}))
        self.assertFalse(n.send("t", "c")["ok"])

    def test_pushplus_send_ok(self):
        n = notify.PushPlusNotifier("token", urlopen_fn=lambda req, timeout=None: FakeResp({"code": 200, "msg": "ok"}))
        r = n.send("t", "c")
        self.assertTrue(r["ok"])
        self.assertEqual(r["channel"], "pushplus")

    def test_null_notifier(self):
        r = notify.NullNotifier().send("t", "c")
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("skipped"))

    def test_build_daily_digest(self):
        report = {
            "date": "2026-12-23",
            "stats": {"unknown": 2, "pass": 3, "fail": 1},
            "insight": "今日 Rust 生态在涨,值得关注。",
            "columns": {
                "familiar": [
                    {"full_name": "ollama/ollama", "lang": "Go", "llm_verdict": "strong_yes",
                     "description": "本地运行大语言模型"},
                ],
                "new_faces": [
                    {"full_name": "ziglang/zig", "lang": "Zig"},
                ],
            },
        }
        title, content = notify.build_daily_digest(report)
        self.assertIn("GitHub 趋势日报 2026-12-23", title)
        self.assertIn("今日 Rust 生态在涨", content)  # insight 在最前
        self.assertIn("ollama/ollama", content)
        self.assertIn("https://github.com/ollama/ollama", content)
        self.assertIn("本地运行大语言模型", content)
        self.assertIn("ziglang/zig", content)

    def test_summarize_trends_mock(self):
        mock_provider = llm.get_provider(env={}, mock=True)
        report = {
            "date": "2026-12-23",
            "columns": {"familiar": [], "new_faces": []},
        }
        insight = llm.summarize_trends(report, {}, mock_provider, None)
        self.assertIsNotNone(insight)
        self.assertIn("mock", insight)

    def test_summarize_trends_unavailable_returns_none(self):
        self.assertIsNone(llm.summarize_trends({}, {}, None, None))

    def test_build_weekly_digest(self):
        report = {
            "week": "2026-W52",
            "top10": [
                {"rank": 1, "full_name": "laravel/laravel", "lang": "PHP", "description": "PHP Web 框架"},
            ],
        }
        title, content = notify.build_weekly_digest(report)
        self.assertIn("2026-W52", title)
        self.assertIn("laravel/laravel", content)
        self.assertIn("PHP Web 框架", content)


if __name__ == "__main__":
    unittest.main()
