"""LLM 两级评判离线测试:prompt/校验/两级流/缓存/降级/mock/无 key。全部 mock,不联网。"""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout

import config
import llm
import storage

NOW = "2026-12-21"
MARKET = {"Rust": {"level": "rising", "source": "seed", "updated_at": "2026-12-20"}}


class FakeResp:
    def __init__(self, payload):
        self._data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._data


def http_error(code=500, body=b'{"error":"boom"}'):
    return urllib.error.HTTPError("https://llm.local/v1/chat/completions", code, "Err",
                                  {}, io.BytesIO(body))


def make_ctx(name="acme/tool", gate="pass", readme_sha="rsha1", commit_sha="csha1",
             release_count=2, excerpt="# Tool\nReal content here."):
    return {
        "full_name": name,
        "lang": "Rust",
        "topics": ["cli"],
        "gate_result": gate,
        "market_signal": MARKET.get("Rust"),
        "market_signal_text": "stack=Rust level=rising source=seed updated_at=2026-12-20",
        "normalized_metadata": {"trend_score": 0.8, "growth": 0.9, "adoption_growth": 0.7,
                                "community": 0.5, "pulse_label": "normal", "is_proxy": False},
        "readme_excerpt": excerpt,
        "readme_sha": readme_sha,
        "latest_commit_sha": commit_sha,
        "release_count": release_count,
    }


def valid_strong(name="acme/tool", scores=None, verdict="weak_yes"):
    scores = scores or {"problem": 3, "trend": 4, "substance": 4, "growth": 3, "lifecycle": 3}
    return {
        "tech_stack": ["rust"],
        "scores": scores,
        "quality_score": llm.weighted_quality(scores),
        "evidence": [{"claim": "provides cli", "quote": "Tool", "level": "SELF"}],
        "reason": "what/why/risk",
        "verdict": verdict,
        "unverified_flags": ["self reported"],
    }


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.conn = storage.connect(os.path.join(self._tmp.name, "llm.db"))
        storage.init_db(self.conn)
        self.repo_id = storage.upsert_repo(self.conn, {"full_name": "acme/tool", "lang": "Rust"})

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()


class TestPromptConstruction(unittest.TestCase):
    def test_strong_prompt_fills_all_sections(self):
        ctx = make_ctx(excerpt="# AwesomeTool\nZero-copy parser for Rust.")
        p = llm.build_strong_prompt(ctx)
        for text in ["acme/tool", "pass", "level=rising", "trend_score", "pulse_label",
                     "Zero-copy parser", "temperature = 0", "quality_score",
                     "0.30·trend + 0.30·substance", "verdict", "SELF|DATA"]:
            self.assertIn(text, p, text)
        # 归一化元数据不包含原始 stars/forks
        self.assertNotIn('"stars"', p)
        self.assertNotIn('"forks"', p)

    def test_cheap_prompt_does_not_request_scores(self):
        p = llm.build_cheap_prompt(make_ctx())
        self.assertIn("acme/tool", p)
        self.assertIn("不要输出分数", p)
        self.assertIn("verdict", p)
        self.assertNotIn("quality_score", p)

    def test_context_from_row_uses_tier2_and_market(self):
        row = {
            "full_name": "acme/tool", "lang": "Rust", "route": "pass",
            "trend_score": 0.75, "growth": 0.8, "adoption_growth": 0.6, "community": 0.4,
            "pulse": 0.6, "is_proxy": False, "bucket": ["Rust", "0-30d"],
            "tier2": {"readme_excerpt": "# R", "readme_sha": "abc", "latest_commit_sha": "def",
                      "release_count": 3},
        }
        ctx = llm.build_context(row, market=MARKET)
        self.assertEqual(ctx["gate_result"], "pass")
        self.assertEqual(ctx["readme_sha"], "abc")
        self.assertEqual(ctx["latest_commit_sha"], "def")
        self.assertEqual(ctx["release_count"], 3)
        self.assertEqual(ctx["normalized_metadata"]["pulse_label"], "mid(>0.5)")
        self.assertEqual(ctx["market_signal"]["level"], "rising")


class TestValidation(unittest.TestCase):
    def test_valid_strong_result(self):
        data = valid_strong()
        self.assertIs(llm.validate_strong_result(data), data)

    def test_score_out_of_range_or_missing_or_bool(self):
        bad = valid_strong()
        bad["scores"]["problem"] = 6
        bad["quality_score"] = llm.weighted_quality(bad["scores"])
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        bad["scores"]["problem"] = -1
        bad["quality_score"] = llm.weighted_quality(bad["scores"])
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        del bad["scores"]["growth"]
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        bad["scores"]["growth"] = True
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)

    def test_verdict_enum_and_quality_formula(self):
        bad = valid_strong(verdict="maybe")
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        bad["quality_score"] = 99
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)

    def test_evidence_and_fields(self):
        bad = valid_strong()
        bad["evidence"] = []
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        bad["evidence"][0]["level"] = "GUESS"
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)
        bad = valid_strong()
        bad["reason"] = ""
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(bad)

    def test_strict_json_parser(self):
        self.assertEqual(llm.parse_json_strict(' {"a": 1} '), {"a": 1})
        for text in ["", "not json", "```json\n{}\n```", "[1,2]", '{"x": NaN}']:
            with self.assertRaises(llm.LLMValidationError):
                llm.parse_json_strict(text)
        # cheap 校验
        self.assertEqual(llm.validate_cheap_result({"verdict": "weak_yes", "reason": "ok"})["verdict"],
                         "weak_yes")
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_cheap_result({"verdict": "skip", "reason": "x"})

    def test_should_run_strong_rule(self):
        self.assertTrue(llm.should_run_strong({"verdict": "strong_yes"}))
        self.assertTrue(llm.should_run_strong({"verdict": "weak_yes"}))
        self.assertFalse(llm.should_run_strong({"verdict": "no"}))
        self.assertTrue(llm.should_run_strong(None))     # 失败/缺失保守直通


class TestTwoLevelFlow(TempDbCase):
    def test_pass_runs_cheap_then_strong_and_persists(self):
        provider = llm.MockLLMProvider()
        res = llm.judge_repo(self.conn, make_ctx(), provider, date=NOW)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["llm_status"], "mock")
        self.assertEqual([c["stage"] for c in provider.calls], ["cheap", "strong"])
        self.assertTrue(all(c["temperature"] == 0 for c in provider.calls))
        self.assertEqual(res["strong"]["verdict"] in llm.STRONG_VERDICTS, True)
        # 落库:缓存 + judgments
        self.assertEqual(storage.count_llm_cache(self.conn, "cheap"), 1)
        self.assertEqual(storage.count_llm_cache(self.conn, "strong"), 1)
        judgments = storage.list_llm_judgments(self.conn, date=NOW)
        self.assertEqual({j["stage"] for j in judgments}, {"cheap", "strong"})
        self.assertTrue(all(j["status"] == "ok" for j in judgments))

    def test_cheap_no_skips_strong(self):
        provider = llm.MockLLMProvider(responses={
            "cheap": {"verdict": "no", "reason": "marketing shell"},
        })
        res = llm.judge_repo(self.conn, make_ctx(), provider, date=NOW)
        self.assertEqual(res["status"], "skipped_cheap_no")
        self.assertIsNone(res["strong"])
        self.assertEqual([c["stage"] for c in provider.calls], ["cheap"])
        self.assertEqual(storage.count_llm_cache(self.conn, "strong"), 0)
        # 不伪造 strong 分数
        strong = storage.list_llm_judgments(self.conn, date=NOW, stage="strong")
        self.assertEqual(strong, [])

    def test_cheap_error_passes_through_to_strong_and_records_error(self):
        provider = llm.MockLLMProvider(responses={
            "cheap": "not json at all",
        })
        cfg = config.AgentConfig(llm_max_retries=0)
        res = llm.judge_repo(self.conn, make_ctx(), provider, date=NOW, cfg=cfg)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["cheap_status"], "validation")
        self.assertTrue(res["errors"])
        self.assertIsNotNone(res["strong"])
        cheap_j = storage.list_llm_judgments(self.conn, date=NOW, stage="cheap")[0]
        self.assertEqual(cheap_j["status"], "validation")
        self.assertTrue(cheap_j["error"])

    def test_gate_no_longer_filters_llm_judging(self):
        # P0:gate 退场为标签,LLM 评判不再按 gate 过滤(传入即评判)
        provider = llm.MockLLMProvider()
        for gate in ("unknown", "fail", "pass"):
            res = llm.judge_repo(self.conn, make_ctx(gate=gate), provider, date=NOW)
            self.assertNotIn(res["status"], ("not_applicable", "unavailable"))
        self.assertTrue(provider.calls)

    def test_judge_rows_judges_all_rows_passed(self):
        provider = llm.MockLLMProvider()
        rows = [
            {"full_name": "acme/tool", "lang": "Rust", "route": "pass", "repo_id": self.repo_id,
             "trend_score": 0.7, "tier2": {"readme_excerpt": "# R", "readme_sha": "x",
                                           "latest_commit_sha": "y", "release_count": 1}},
            {"full_name": "new/thing", "lang": "Zig", "route": "unknown", "trend_score": 0.9},
            {"full_name": "fun/blog", "lang": "PHP", "route": "fail", "trend_score": 0.2},
        ]
        out = llm.judge_rows(self.conn, rows, provider, date=NOW, market=MARKET)
        for name in ("acme/tool", "new/thing", "fun/blog"):
            self.assertNotIn(out[name]["status"], ("not_applicable", "unavailable"))
        self.assertEqual({c["full_name"] for c in provider.calls},
                         {"acme/tool", "new/thing", "fun/blog"})


class TestCache(TempDbCase):
    def test_cache_hit_and_invalidation(self):
        provider = llm.MockLLMProvider()
        ctx = make_ctx()
        r1 = llm.judge_repo(self.conn, ctx, provider, date=NOW)
        self.assertEqual(r1["status"], "ok")
        n_calls = len(provider.calls)
        self.assertEqual(n_calls, 2)
        # 相同 key → 直接复用强模型缓存,不再调用 provider
        r2 = llm.judge_repo(self.conn, ctx, provider, date=NOW)
        self.assertEqual(r2["status"], "cached")
        self.assertEqual(r2["strong"], r1["strong"])
        self.assertEqual(len(provider.calls), n_calls)
        # 任一 key 要素变化 → 失效重判
        for field, value in [("readme_sha", "rsha2"), ("latest_commit_sha", "csha2"),
                             ("release_count", 3)]:
            changed = make_ctx()
            changed[field] = value
            r = llm.judge_repo(self.conn, changed, provider, date=NOW)
            self.assertEqual(r["status"], "ok", field)
        self.assertGreater(len(provider.calls), n_calls)

    def test_cache_key_contains_required_fields(self):
        base = llm.make_cache_key(make_ctx(), "strong", llm.PROMPT_VERSION, "m")
        for mutate in [
            lambda c: c.update(readme_sha="x"),
            lambda c: c.update(latest_commit_sha="x"),
            lambda c: c.update(release_count=99),
            lambda c: c.update(full_name="other/repo"),
        ]:
            c = make_ctx()
            mutate(c)
            self.assertNotEqual(base, llm.make_cache_key(c, "strong", llm.PROMPT_VERSION, "m"))
        self.assertNotEqual(base, llm.make_cache_key(make_ctx(), "strong", "v99", "m"))
        self.assertNotEqual(base, llm.make_cache_key(make_ctx(), "strong", llm.PROMPT_VERSION, "m2"))

    def test_corrupted_cache_is_ignored(self):
        ctx = make_ctx()
        key = llm.make_cache_key(ctx, "strong", llm.PROMPT_VERSION, "mock-strong")
        storage.put_llm_cache(self.conn, key, {"bad": "shape"}, "strong", llm.PROMPT_VERSION,
                              "mock-strong")
        provider = llm.MockLLMProvider()
        res = llm.judge_repo(self.conn, ctx, provider, date=NOW)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["strong"])


class TestProviderDegradation(TempDbCase):
    def test_no_key_unavailable_no_fabrication(self):
        provider = llm.get_provider(env={})
        self.assertFalse(provider.available())
        self.assertEqual(provider.status(), "unavailable")
        res = llm.judge_repo(self.conn, make_ctx(), provider, date=NOW)
        self.assertEqual(res["status"], "unavailable")
        self.assertEqual(res["llm_status"], "unavailable")
        self.assertIsNone(res["strong"])
        self.assertIsNone(res["cheap"])
        self.assertEqual(storage.count_llm_cache(self.conn), 0)

    def test_get_provider_env_configuration(self):
        env = {"LLM_API_KEY": "sk-secret", "LLM_API_BASE": "https://llm.local/v1",
               "LLM_CHEAP_MODEL": "cheap-x", "LLM_STRONG_MODEL": "strong-x"}
        provider = llm.get_provider(env=env)
        self.assertEqual(provider.status(), "configured")
        self.assertEqual(provider.cheap_model, "cheap-x")
        self.assertEqual(provider.strong_model, "strong-x")
        self.assertEqual(provider.api_base, "https://llm.local/v1")
        mock = llm.get_provider(env={}, mock=True)
        self.assertEqual(mock.status(), "mock")

    def test_openai_provider_request_and_parse(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.headers)
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResp({"choices": [{"message": {"content": "{\"verdict\":\"weak_yes\"}"}}]})

        p = llm.OpenAICompatibleProvider("sk-secret", "https://llm.local/v1/", "cheap-x",
                                         "strong-x", urlopen_fn=fake_urlopen, timeout=7)
        text = p.chat([{"role": "user", "content": "hi"}], model="strong-x")
        self.assertEqual(text, '{"verdict":"weak_yes"}')
        self.assertEqual(captured["url"], "https://llm.local/v1/chat/completions")
        self.assertEqual(captured["body"]["temperature"], 0)
        self.assertEqual(captured["body"]["model"], "strong-x")
        self.assertEqual(captured["timeout"], 7)
        self.assertIn("Bearer sk-secret", captured["headers"].get("Authorization", ""))

    def test_http_error_timeout_non_json_degrade_and_hide_key(self):
        # HTTP 500
        p = llm.OpenAICompatibleProvider("sk-secret", "https://llm.local/v1", "c", "s",
                                         urlopen_fn=lambda req, timeout=None: (_ for _ in ()).throw(http_error(500)))
        cfg = config.AgentConfig(llm_max_retries=1)
        res = llm.judge_repo(self.conn, make_ctx(), p, date=NOW, cfg=cfg)
        self.assertEqual(res["status"], "provider")
        self.assertIsNone(res["strong"])
        self.assertTrue(all("sk-secret" not in e for e in res["errors"]))
        self.assertEqual(storage.count_llm_cache(self.conn, "strong"), 0)
        # timeout / URLError
        p2 = llm.OpenAICompatibleProvider("sk-secret", "https://llm.local/v1", "c", "s",
                                          urlopen_fn=lambda req, timeout=None: (_ for _ in ()).throw(TimeoutError("timed out")))
        res2 = llm.judge_repo(self.conn, make_ctx("b/t"), p2, date=NOW, cfg=cfg)
        self.assertEqual(res2["status"], "provider")
        self.assertIsNone(res2["strong"])
        # 非 JSON 内容(HTTP 200 但 content 不是 JSON)
        p3 = llm.OpenAICompatibleProvider(
            "sk-secret", "https://llm.local/v1", "c", "s",
            urlopen_fn=lambda req, timeout=None: FakeResp(
                {"choices": [{"message": {"content": "I think it's great!"}}]}))
        res3 = llm.judge_repo(self.conn, make_ctx("c/t"), p3, date=NOW, cfg=cfg)
        self.assertEqual(res3["status"], "validation")
        self.assertIsNone(res3["strong"])
        # HTTP 200 但响应体非 JSON
        p4 = llm.OpenAICompatibleProvider(
            "sk-secret", "https://llm.local/v1", "c", "s",
            urlopen_fn=lambda req, timeout=None: FakeResp(b"<html>bad gateway</html>"))
        res4 = llm.judge_repo(self.conn, make_ctx("d/t"), p4, date=NOW, cfg=cfg)
        self.assertEqual(res4["status"], "provider")
        self.assertIsNone(res4["strong"])

    def test_out_of_range_score_retries_then_degrades(self):
        bad = valid_strong()
        bad["scores"]["problem"] = 9
        bad["quality_score"] = llm.weighted_quality(bad["scores"])
        calls = []

        class BadProvider(llm.BaseProvider):
            name = "bad"
            cheap_model = "c"
            strong_model = "s"

            def available(self):
                return True

            def status(self):
                return "configured"

            def chat(self, messages, model=None, temperature=0, timeout=30):
                calls.append(model)
                if "stage=cheap" in messages[0]["content"]:
                    return json.dumps({"verdict": "weak_yes", "reason": "ok"})
                return json.dumps(bad)

        cfg = config.AgentConfig(llm_max_retries=1)
        res = llm.judge_repo(self.conn, make_ctx(), BadProvider(), date=NOW, cfg=cfg)
        self.assertEqual(res["status"], "validation")
        self.assertIsNone(res["strong"])
        self.assertEqual(calls.count("s"), 2)          # 重试 1 次 + 首次 = 2
        self.assertTrue(res["errors"])
        self.assertEqual(storage.count_llm_cache(self.conn, "strong"), 0)
        j = storage.list_llm_judgments(self.conn, date=NOW, stage="strong")[0]
        self.assertEqual(j["status"], "validation")
        self.assertIsNone(j["quality_score"])
        self.assertTrue(j["error"])

    def test_retry_succeeds_after_bad_attempt(self):
        good = valid_strong()
        state = {"n": 0}

        class FlakyProvider(llm.BaseProvider):
            name = "flaky"
            cheap_model = "c"
            strong_model = "s"

            def available(self):
                return True

            def status(self):
                return "configured"

            def chat(self, messages, model=None, temperature=0, timeout=30):
                if "stage=cheap" in messages[0]["content"]:
                    return json.dumps({"verdict": "weak_yes", "reason": "ok"})
                state["n"] += 1
                if state["n"] == 1:
                    return "not-json"
                return json.dumps(good)

        cfg = config.AgentConfig(llm_max_retries=1)
        res = llm.judge_repo(self.conn, make_ctx(), FlakyProvider(), date=NOW, cfg=cfg)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["strong"]["verdict"], "weak_yes")
        self.assertEqual(state["n"], 2)


class TestMockProvider(unittest.TestCase):
    def test_mock_is_deterministic_and_valid(self):
        p1 = llm.MockLLMProvider()
        p2 = llm.MockLLMProvider()
        prompt = llm.build_strong_prompt(make_ctx())
        out1 = p1.chat([{"role": "system", "content": "stage=strong"},
                        {"role": "user", "content": prompt}])
        out2 = p2.chat([{"role": "system", "content": "stage=strong"},
                        {"role": "user", "content": prompt}])
        self.assertEqual(out1, out2)
        data = llm.validate_strong_result(json.loads(out1))
        self.assertEqual(data["tech_stack"], ["mock"])
        self.assertIn("mock", data["reason"])
        self.assertIn("mock", data["unverified_flags"][0])

    def test_mock_custom_responses_and_call_log(self):
        p = llm.MockLLMProvider(responses={"cheap": {"verdict": "no", "reason": "nope"}})
        out = p.chat([{"role": "system", "content": "stage=cheap"},
                      {"role": "user", "content": "【项目】a/b"}])
        self.assertEqual(json.loads(out)["verdict"], "no")
        self.assertEqual(p.calls[0]["full_name"], "a/b")


if __name__ == "__main__":
    unittest.main()
