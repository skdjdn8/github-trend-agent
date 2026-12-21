"""M3 离线校准测试:样本不足/足够、启用/回退、few-shot 注入、缓存失效、权重校验。"""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import calibration
import config
import feedback
import llm
import main
import scoring
import storage

DATE = "2026-12-21"


def strong_result(scores):
    q = llm.weighted_quality(scores)
    return {
        "tech_stack": ["mock_fixture"], "scores": scores, "quality_score": q,
        "evidence": [{"claim": "c", "quote": "q", "level": "SELF"}],
        "reason": "fixture mock strong result", "verdict": "strong_yes",
        "unverified_flags": [],
    }


class CalibrationCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "cal.db")
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)
        self.cfg = config.AgentConfig()

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def _repo(self, name, lang="Go"):
        return storage.upsert_repo(self.conn, {"full_name": name, "lang": lang})

    def _add_labeled(self, name, signal, date=DATE, source="offline_fixture",
                     components=(0.5, 0.5, 0.5), scores=None):
        rid = self._repo(name)
        storage.write_score(self.conn, rid, date, {
            "v30": 1.0, "v7": 1.0, "a": 1.0, "pulse": 0.1, "growth": components[0],
            "adoption_growth": components[1], "community": components[2],
            "pulse_penalty": 1.0, "trend_score": 0.5, "is_proxy": 0, "detail": {},
        })
        if scores:
            res = strong_result(scores)
            storage.save_llm_judgment(self.conn, rid, date, "strong", "ok",
                                      verdict=res["verdict"],
                                      quality_score=res["quality_score"], result=res)
        feedback.record(self.conn, name, signal, date=date, source=source)
        return rid

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main.main(argv)
        return rc, out.getvalue()


class TestCalibration(CalibrationCase):
    def test_no_labels_pending_and_baseline_preserved(self):
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        self.assertEqual(cal["status"], "pending")
        self.assertIsNone(cal["version"])
        self.assertIsNone(cal["calibrated"])
        self.assertFalse(cal["enabled"])
        self.assertEqual(cal["sample_count"], 0)
        self.assertIn("samples=0", cal["pending_reason"])
        self.assertEqual(cal["baseline"]["trend_weights"], scoring.DEFAULT_TREND_WEIGHTS)
        self.assertEqual(cal["baseline"]["quality_weights"], llm.SCORE_WEIGHTS)
        settings = calibration.active_settings(self.conn)
        self.assertFalse(settings["enabled"])
        self.assertEqual(settings["version"], "v5-baseline")
        self.assertEqual(settings["quality_weights"], llm.SCORE_WEIGHTS)
        self.assertEqual(settings["trend_weights"], scoring.DEFAULT_TREND_WEIGHTS)
        with self.assertRaises(ValueError):
            calibration.enable(self.conn)

    def test_insufficient_samples_pending(self):
        self._add_labeled("go/one", "up")
        self._add_labeled("go/two", "star")
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        self.assertEqual(cal["status"], "pending")
        self.assertFalse(cal["sufficient"])
        self.assertIsNone(cal["calibrated"])
        self.assertEqual(cal["few_shot_ids"], [])
        self.assertEqual(cal["sample_count"], 2)

    def _seed_sufficient(self):
        pos_scores = {"problem": 2, "trend": 5, "substance": 4, "growth": 5, "lifecycle": 3}
        neg_scores = {"problem": 2, "trend": 2, "substance": 3, "growth": 1, "lifecycle": 2}
        self._add_labeled("go/p1", "up", components=(0.9, 0.8, 0.5), scores=pos_scores)
        self._add_labeled("go/p2", "star", components=(0.8, 0.7, 0.4), scores=pos_scores)
        self._add_labeled("go/p3", "up", components=(0.7, 0.6, 0.3), scores=pos_scores)
        self._add_labeled("php/n1", "down", source="manual",
                          components=(0.2, 0.1, 0.4), scores=neg_scores)
        self._add_labeled("php/n2", "down", source="manual",
                          components=(0.1, 0.2, 0.3), scores=neg_scores)
        # 补足样本数到默认 min_samples=8
        self._add_labeled("go/p4", "up", date="2026-12-20", components=(0.6, 0.5, 0.2))
        self._add_labeled("go/p5", "star", date="2026-12-20", components=(0.5, 0.4, 0.2))
        self._add_labeled("go/p6", "up", date="2026-12-19", components=(0.4, 0.3, 0.1))

    def test_sufficient_produces_explainable_weights_fewshot_and_disabled_by_default(self):
        self._seed_sufficient()
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        self.assertEqual(cal["status"], "ready")
        self.assertTrue(cal["sufficient"])
        self.assertFalse(cal["enabled"])                    # 默认不启用
        self.assertTrue(cal["version"].startswith("cal-"))
        self.assertEqual(cal["sample_count"], 8)
        self.assertEqual(cal["positive_count"], 6)
        self.assertEqual(cal["negative_count"], 2)
        # 基线完整保留
        self.assertEqual(cal["baseline"]["trend_weights"], scoring.DEFAULT_TREND_WEIGHTS)
        self.assertEqual(cal["baseline"]["quality_weights"], llm.SCORE_WEIGHTS)
        # 校准权重:和为 1、每维 >= 0.05、与基线不同(样本区分度不同)
        tw = cal["calibrated"]["trend_weights"]
        qw = cal["calibrated"]["quality_weights"]
        for w in (tw, qw):
            self.assertAlmostEqual(sum(w.values()), 1.0, places=3)
            self.assertTrue(all(v >= 0.05 for v in w.values()))
        self.assertEqual(set(tw.keys()), set(scoring.DEFAULT_TREND_WEIGHTS.keys()))
        self.assertEqual(set(qw.keys()), set(llm.SCORE_WEIGHTS.keys()))
        self.assertNotEqual(qw, llm.SCORE_WEIGHTS)
        self.assertNotEqual(tw, scoring.DEFAULT_TREND_WEIGHTS)
        # few-shot 仅来自已标注正向样本,记录 ids 与 source
        self.assertTrue(cal["few_shot_ids"])
        self.assertLessEqual(len(cal["few_shot"]), self.cfg.calibration_fewshot_max)
        for ex in cal["few_shot"]:
            self.assertIn(ex["signal"], ("up", "star"))
            self.assertIn(ex["source"], ("offline_fixture", "manual"))
            self.assertTrue(ex["reference_mock"])          # fixture 强判来自测试/fixture,标记 mock
        self.assertEqual(cal["source_breakdown"], {"offline_fixture": 6, "manual": 2})
        self.assertIn("默认不启用", cal["note"])
        # 持久化到 profiles
        self.assertEqual(calibration.load_calibration(self.conn)["version"], cal["version"])
        # 未启用时 active_settings 仍是基线
        s = calibration.active_settings(self.conn)
        self.assertFalse(s["enabled"])
        self.assertEqual(s["quality_weights"], llm.SCORE_WEIGHTS)
        self.assertEqual(s["few_shot"], [])

    def test_enable_disable_and_recalibrate_behavior(self):
        self._seed_sufficient()
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        enabled = calibration.enable(self.conn)
        self.assertTrue(enabled["enabled"])
        self.assertEqual(enabled["enabled_version"], cal["version"])
        s = calibration.active_settings(self.conn)
        self.assertTrue(s["enabled"])
        self.assertEqual(s["version"], cal["version"])
        self.assertEqual(s["quality_weights"], cal["calibrated"]["quality_weights"])
        self.assertEqual(s["trend_weights"], cal["calibrated"]["trend_weights"])
        self.assertEqual(s["prompt_version"], f"{llm.PROMPT_VERSION}+cal.{cal['version']}")
        self.assertTrue(s["few_shot"])
        # 重新校准同一样本 → 版本不变,保持启用
        cal2 = calibration.calibrate(self.conn, cfg=self.cfg)
        self.assertEqual(cal2["version"], cal["version"])
        self.assertTrue(cal2["enabled"])
        # 回退基线:保留校准记录,仅取消启用
        back = calibration.disable(self.conn)
        self.assertFalse(back["enabled"])
        self.assertEqual(back["version"], cal["version"])
        s2 = calibration.active_settings(self.conn)
        self.assertFalse(s2["enabled"])
        self.assertEqual(s2["version"], "v5-baseline")
        self.assertEqual(s2["quality_weights"], llm.SCORE_WEIGHTS)
        self.assertEqual(s2["prompt_version"], llm.PROMPT_VERSION)
        self.assertEqual(s2["few_shot"], [])

    def test_fewshot_prompt_injection_and_cache_invalidation(self):
        self._seed_sufficient()
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        ctx = llm.build_context({
            "full_name": "target/repo", "lang": "Go", "route": "pass",
            "trend_score": 0.6, "growth": 0.5, "adoption_growth": 0.5, "community": 0.3,
            "pulse": 0.1, "is_proxy": False, "bucket": ["Go", "0-30d"],
            "tier2": {"readme_excerpt": "# target", "readme_sha": "r1",
                      "latest_commit_sha": "c1", "release_count": 1},
        }, market={"Go": {"level": "rising", "source": "seed", "updated_at": DATE}})
        target_id = self._repo("target/repo")
        provider = llm.MockLLMProvider()
        # 1) 基线(未启用校准):无 few-shot 示例区
        base_settings = calibration.active_settings(self.conn)
        r1 = llm.judge_repo(self.conn, ctx, provider, date=DATE, cfg=self.cfg,
                            repo_id=target_id, calibration=base_settings)
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r1["prompt_version"], llm.PROMPT_VERSION)
        self.assertIsNone(r1["calibration_version"])
        base_key = r1["cache_key"]
        strong_prompts = [p for p in provider.prompts if "【示例(来自已标注反馈" in p]
        self.assertEqual(strong_prompts, [])
        self.assertIn("0.30·trend + 0.30·substance + 0.20·growth",
                      provider.prompts[-1])
        n_calls = len(provider.calls)
        # 2) 基线再跑 → 缓存命中,不再调用
        r1b = llm.judge_repo(self.conn, ctx, provider, date=DATE, cfg=self.cfg,
                             repo_id=target_id, calibration=base_settings)
        self.assertEqual(r1b["status"], "cached")
        self.assertEqual(len(provider.calls), n_calls)
        # 3) 启用校准 → prompt 注入 few-shot 示例区 + 校准权重公式;缓存 key 变化导致重判
        calibration.enable(self.conn)
        cal_settings = calibration.active_settings(self.conn)
        r2 = llm.judge_repo(self.conn, ctx, provider, date=DATE, cfg=self.cfg,
                            repo_id=target_id, calibration=cal_settings)
        self.assertEqual(r2["status"], "ok")
        self.assertNotEqual(r2["cache_key"], base_key)
        self.assertEqual(r2["prompt_version"], f"{llm.PROMPT_VERSION}+cal.{cal['version']}")
        self.assertEqual(r2["calibration_version"], cal["version"])
        self.assertGreater(len(provider.calls), n_calls)
        injected = [p for p in provider.prompts if "【示例(来自已标注反馈" in p]
        self.assertTrue(injected)
        self.assertIn("独立示例区", injected[-1])
        self.assertIn("来源=offline_fixture", injected[-1])
        self.assertIn("mock参考", injected[-1])
        expected_formula = llm.format_weight_formula(cal["calibrated"]["quality_weights"])
        self.assertIn(expected_formula, injected[-1])
        self.assertNotIn("0.30·trend + 0.30·substance + 0.20·growth", injected[-1])
        # mock 输出按校准权重校验通过(quality_score 与校准公式一致)
        self.assertAlmostEqual(r2["strong"]["quality_score"],
                               llm.weighted_quality(r2["strong"]["scores"],
                                                    cal["calibrated"]["quality_weights"]))
        # 4) 校准版再跑 → 命中校准版缓存
        n_calls2 = len(provider.calls)
        r2b = llm.judge_repo(self.conn, ctx, provider, date=DATE, cfg=self.cfg,
                             repo_id=target_id, calibration=cal_settings)
        self.assertEqual(r2b["status"], "cached")
        self.assertEqual(len(provider.calls), n_calls2)
        # 5) 回退基线 → 旧基线缓存可复用,不会用校准版冒充
        calibration.disable(self.conn)
        r3 = llm.judge_repo(self.conn, ctx, provider, date=DATE, cfg=self.cfg,
                            repo_id=target_id, calibration=calibration.active_settings(self.conn))
        self.assertEqual(r3["status"], "cached")
        self.assertEqual(r3["cache_key"], base_key)
        self.assertEqual(r3["prompt_version"], llm.PROMPT_VERSION)
        # 缓存表同时存在基线/校准两套 key 记录
        self.assertGreaterEqual(storage.count_llm_cache(self.conn, stage="strong"), 2)

    def test_calibrated_weights_used_in_validation(self):
        self._seed_sufficient()
        cal = calibration.calibrate(self.conn, cfg=self.cfg)
        calibration.enable(self.conn)
        settings = calibration.active_settings(self.conn)
        scores = {"problem": 1, "trend": 5, "substance": 2, "growth": 4, "lifecycle": 3}
        # 用基线公式算出的 quality 在启用校准权重时校验失败(证明权重生效)
        wrong = strong_result(scores)
        self.assertNotAlmostEqual(llm.weighted_quality(scores, settings["quality_weights"]),
                                  wrong["quality_score"], places=2)
        with self.assertRaises(llm.LLMValidationError):
            llm.validate_strong_result(wrong, weights=settings["quality_weights"])
        right = dict(wrong)
        right["quality_score"] = llm.weighted_quality(scores, settings["quality_weights"])
        llm.validate_strong_result(right, weights=settings["quality_weights"])
        # 缓存 key 包含校准版本
        ctx = llm.build_context({"full_name": "a/b", "route": "pass"})
        k1 = llm.make_cache_key(ctx, "strong", llm.PROMPT_VERSION, "m")
        k2 = llm.make_cache_key(ctx, "strong", llm.PROMPT_VERSION, "m",
                                calibration_version=cal["version"])
        self.assertNotEqual(k1, k2)

    def test_scoring_accepts_calibrated_trend_weights(self):
        repos = [{
            "full_name": "go/x", "language": "Go",
            "created_at": "2026-12-01T00:00:00Z", "stargazers_count": 1000,
            "forks_count": 2,
            "tier2": {"dependents": 20, "unique_contributors": 5,
                      "issue_close_rate": 0.5, "issue_response_hours": 20},
        }]
        now = __import__("datetime").datetime(2026, 12, 21, tzinfo=__import__("datetime").timezone.utc)
        base = scoring.trend_score(repos, now)[0]
        cal = scoring.trend_score(repos, now, weights={"growth": 0.2, "adoption_growth": 0.7,
                                                       "community": 0.1})[0]
        self.assertNotAlmostEqual(base["trend_score"], cal["trend_score"])
        self.assertEqual(cal["detail"]["trend_weights"],
                         {"growth": 0.2, "adoption_growth": 0.7, "community": 0.1})
        self.assertEqual(base["detail"]["trend_weights"], scoring.DEFAULT_TREND_WEIGHTS)

    def test_calibration_cli_flow(self):
        rc, out = self._run(["--calibrate", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("校准完成: status=pending", out)
        self.assertIn("calibrated: None", out)
        rc, _ = self._run(["--calibrate-enable", "--db", self.db])
        self.assertEqual(rc, 2)                                # pending 不允许启用
        self._seed_sufficient()
        rc, out = self._run(["--calibrate", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("status=ready", out)
        self.assertIn("baseline:", out)
        self.assertIn("calibrated:", out)
        self.assertIn("few_shot_ids=", out)
        self.assertIn("enabled=False", out)
        rc, out = self._run(["--calibrate-enable", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("校准已启用", out)
        self.assertIn("enabled=True", out)
        rc, out = self._run(["--calibration-show", "--db", self.db])
        self.assertIn("active_version=cal-", out)
        self.assertIn("baseline_version=v5-baseline", out)
        rc, out = self._run(["--calibrate-disable", "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("校准已回退基线", out)
        rc, out = self._run(["--calibration-show", "--db", self.db])
        self.assertIn("active_version=v5-baseline", out)
        self.assertIn("enabled=False", out)


if __name__ == "__main__":
    unittest.main()
