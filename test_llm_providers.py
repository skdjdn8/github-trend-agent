"""LLM 底座(多 provider)测试:key 只是调用凭证,cheap/strong 可路由到不同 provider。"""
import json
import unittest

import config
import llm


class _FakeResp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeOpener:
    def __init__(self):
        self.calls = []

    def __call__(self, req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        model = body["model"]
        self.calls.append({
            "url": req.full_url,
            "model": model,
            "auth": req.headers.get("Authorization"),
        })
        content = json.dumps({"ok": True, "model": model})
        return _FakeResp({"choices": [{"message": {"content": content}}]})


def _two_providers(**stage):
    return config.AgentConfig(
        llm_providers=[
            {"name": "a", "base_url": "https://a.test/v1", "api_key_env": "A_KEY",
             "models": {"cheap": "a-cheap", "strong": "a-strong"}},
            {"name": "b", "base_url": "https://b.test/v1", "api_key_env": "B_KEY",
             "models": {"cheap": "b-cheap", "strong": "b-strong"}},
        ],
        llm_stage=stage,
    )


class LLMProvidersCase(unittest.TestCase):
    def test_routes_cheap_and_strong_to_different_providers(self):
        cfg = _two_providers(cheap="a:a-cheap", strong="b:b-strong")
        opener = _FakeOpener()
        hub = llm.get_provider(env={"A_KEY": "a-secret", "B_KEY": "b-secret"},
                               cfg=cfg, urlopen_fn=opener)
        self.assertEqual(hub.name, "registry")
        self.assertEqual(hub.cheap_model, "a:a-cheap")
        self.assertEqual(hub.strong_model, "b:b-strong")
        self.assertTrue(hub.available())
        self.assertEqual(llm.llm_status(hub), "configured")

        hub.chat([{"role": "user", "content": "x"}], model=hub.cheap_model)
        hub.chat([{"role": "user", "content": "x"}], model=hub.strong_model)
        self.assertEqual([c["model"] for c in opener.calls], ["a-cheap", "b-strong"])
        self.assertTrue(opener.calls[0]["url"].startswith("https://a.test/v1"))
        self.assertTrue(opener.calls[1]["url"].startswith("https://b.test/v1"))
        self.assertEqual(opener.calls[0]["auth"], "Bearer a-secret")
        self.assertEqual(opener.calls[1]["auth"], "Bearer b-secret")

    def test_single_provider_allows_bare_model_ref(self):
        cfg = config.AgentConfig(
            llm_providers=[{"name": "deepseek", "base_url": "https://api.deepseek.com/v1",
                            "api_key_env": "DEEPSEEK_API_KEY",
                            "models": {"cheap": "deepseek-flash", "strong": "deepseek-v4-pro"}}],
            llm_stage={"cheap": "deepseek-flash", "strong": "deepseek-v4-pro"},
        )
        hub = llm.get_provider(env={"DEEPSEEK_API_KEY": "sk"}, cfg=cfg)
        self.assertEqual(hub.cheap_model, "deepseek:deepseek-flash")
        self.assertEqual(hub.strong_model, "deepseek:deepseek-v4-pro")

    def test_multi_provider_requires_explicit_prefix(self):
        cfg = _two_providers(cheap="a-cheap", strong="b-strong")
        with self.assertRaises(llm.LLMError):
            llm.get_provider(env={"A_KEY": "a", "B_KEY": "b"}, cfg=cfg)

    def test_missing_keys_is_unavailable(self):
        cfg = _two_providers(cheap="a:a-cheap", strong="b:b-strong")
        hub = llm.get_provider(env={}, cfg=cfg)
        self.assertFalse(hub.available())
        self.assertEqual(llm.llm_status(hub), "unavailable")

    def test_legacy_single_provider_still_works(self):
        opener = _FakeOpener()
        cfg = config.AgentConfig()
        provider = llm.get_provider(env={"LLM_API_KEY": "sk", "LLM_API_BASE": "https://x/v1"},
                                    cfg=cfg, urlopen_fn=opener)
        self.assertEqual(provider.name, "openai_compatible")
        self.assertEqual(provider.cheap_model, "gpt-4o-mini")
        self.assertEqual(provider.strong_model, "gpt-4o")
        self.assertTrue(provider.available())


if __name__ == "__main__":
    unittest.main()
