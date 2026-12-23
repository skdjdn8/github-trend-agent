"""v5 完整 trend_score 离线测试:公式、pulse、回退链、冷启动代理、桶内分位数与边界。"""
import unittest
from datetime import datetime, timezone

import scoring

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
CREATED = "2026-12-01T00:00:00Z"


def repo(name, lang="Rust", stars=200, created=CREATED, tier2=None, history=None):
    r = {"full_name": name, "language": lang, "created_at": created,
         "stargazers_count": stars, "forks_count": 0}
    if tier2 is not None:
        r["tier2"] = tier2
    if history is not None:
        r["history"] = history
    return r


class TestPercentileAndPulse(unittest.TestCase):
    def test_percentile_small_sample(self):
        self.assertEqual(scoring._percentile_map([]), {})
        self.assertEqual(scoring._percentile_map([(0, 5.0)]), {0: 0.5})
        self.assertEqual(scoring._percentile_map([(0, 1.0), (1, 2.0)]), {0: 0.5, 1: 1.0})
        self.assertEqual(scoring._percentile_map([(0, 1.0), (1, 2.0), (2, 3.0)]),
                         {0: 1 / 3, 1: 2 / 3, 2: 1.0})

    def test_pulse_penalty_boundaries(self):
        self.assertEqual(scoring.pulse_penalty(None), 1.0)
        self.assertEqual(scoring.pulse_penalty(0.0), 1.0)
        self.assertEqual(scoring.pulse_penalty(0.5), 1.0)       # 严格大于才惩罚
        self.assertEqual(scoring.pulse_penalty(0.5001), 0.7)
        self.assertEqual(scoring.pulse_penalty(0.7), 0.7)       # 严格大于 0.7 才 ×0.5
        self.assertEqual(scoring.pulse_penalty(0.7001), 0.5)


class TestFullFormula(unittest.TestCase):
    def _three_repos(self):
        return [
            repo("a/A", stars=200, tier2={"dependents": 20, "unique_contributors": 10,
                                          "issue_close_rate": 0.5, "issue_response_hours": 24},
                 history={"s30": {"stars": 100, "dependents": 10}, "s7": {"stars": 130},
                          "s3": {"stars": 160}}),
            repo("a/B", stars=300, tier2={"dependents": 10, "unique_contributors": 20,
                                          "issue_close_rate": 1.0, "issue_response_hours": 168},
                 history={"s30": {"stars": 100, "dependents": 10}, "s7": {"stars": 180},
                          "s3": {"stars": 260}}),
            repo("a/C", stars=400, tier2={"dependents": 15, "unique_contributors": 5,
                                          "issue_close_rate": 0.0, "issue_response_hours": 0},
                 history={"s30": {"stars": 100, "dependents": 10}, "s7": {"stars": 250},
                          "s3": {"stars": 300}}),
        ]

    def test_v5_formula_exact_values(self):
        rows = scoring.trend_score(self._three_repos(), NOW)
        by = {r["full_name"]: r for r in rows}
        A, B, C = by["a/A"], by["a/B"], by["a/C"]
        # 指标
        self.assertAlmostEqual(A["v30"], 100 / 30)
        self.assertAlmostEqual(A["a"], 3.0)
        self.assertAlmostEqual(A["pulse"], 0.4)
        # growth = 0.6 pct(v30) + 0.4 pct(a)
        self.assertAlmostEqual(A["growth"], 0.6 * (1 / 3) + 0.4 * 1.0)
        self.assertAlmostEqual(B["growth"], 0.6 * (2 / 3) + 0.4 * (2 / 3))
        self.assertAlmostEqual(C["growth"], 0.6 * 1.0 + 0.4 * (1 / 3))
        # adoption_growth 桶内分位数(dependents growth: A=1.0, B=0.0, C=0.5)
        self.assertAlmostEqual(A["adoption_growth"], 1.0)
        self.assertAlmostEqual(B["adoption_growth"], 1 / 3)
        self.assertAlmostEqual(C["adoption_growth"], 2 / 3)
        # community
        exp_comm_A = 0.4 * (2 / 3) + 0.4 * (2 / 3) + 0.2 * (1 - 24 / 168)
        self.assertAlmostEqual(A["community"], exp_comm_A)
        self.assertAlmostEqual(B["community"], 0.8)
        self.assertAlmostEqual(C["community"], 0.4 * (1 / 3) + 0.4 * (1 / 3) + 0.2 * 1.0)
        # trend_score
        exp_A = (0.45 * A["growth"] + 0.45 * A["adoption_growth"] + 0.10 * A["community"]) * 1.0
        self.assertAlmostEqual(A["trend_score"], exp_A)
        self.assertAlmostEqual(B["trend_score"], 0.53)
        exp_C = 0.45 * C["growth"] + 0.45 * (2 / 3) + 0.1 * C["community"]
        self.assertAlmostEqual(C["trend_score"], exp_C)
        self.assertFalse(A["is_proxy"])
        self.assertEqual(A["detail"]["growth_source"], "snapshot")
        self.assertEqual(A["detail"]["adoption_source"], "dependents")

    def test_pulse_penalty_applied_to_final_score(self):
        r = repo("a/hot", stars=180, history={
            "s30": {"stars": 100}, "s7": {"stars": 110}, "s3": {"stars": 116},
        })
        row = scoring.trend_score([r], NOW)[0]
        self.assertAlmostEqual(row["pulse"], 0.8)
        self.assertEqual(row["pulse_penalty"], 0.5)
        base = 0.45 * row["growth"] + 0.45 * row["adoption_growth"] + 0.10 * row["community"]
        self.assertAlmostEqual(row["trend_score"], base * 0.5)

    def test_growth_uses_v30_only_when_a_missing(self):
        r = repo("a/x", stars=150, history={"s30": {"stars": 100}})   # 无 s7
        row = scoring.trend_score([r], NOW)[0]
        self.assertIsNone(row["a"])
        self.assertEqual(row["growth"], 0.5)                          # n=1 保守 0.5
        self.assertFalse(row["is_proxy"])

    def test_adoption_fallback_chain(self):
        rows = scoring.trend_score([
            repo("a/dep", lang="Go", tier2={"dependents": 15},
                 history={"s30": {"dependents": 10, "stars": 100}, "s7": {"stars": 120},
                          "s3": {"stars": 130}}, stars=140),
            repo("a/dl", lang="Go", tier2={"downloads": 200},
                 history={"s30": {"downloads": 100, "stars": 100}, "s7": {"stars": 120},
                          "s3": {"stars": 130}}, stars=150),
            repo("a/none", lang="Go", stars=160,
                 history={"s30": {"stars": 100}, "s7": {"stars": 120}, "s3": {"stars": 130}}),
        ], NOW)
        by = {r["full_name"]: r for r in rows}
        self.assertEqual(by["a/dep"]["adoption_source"], "dependents")
        self.assertAlmostEqual(by["a/dep"]["adoption_raw"], 0.5)
        self.assertEqual(by["a/dl"]["adoption_source"], "downloads")
        self.assertAlmostEqual(by["a/dl"]["adoption_raw"], 1.0)
        # 有数据的两个按分位数:0.5 / 1.0
        self.assertAlmostEqual(by["a/dep"]["adoption_growth"], 0.5)
        self.assertAlmostEqual(by["a/dl"]["adoption_growth"], 1.0)
        # 全缺回落固定 0.3
        self.assertEqual(by["a/none"]["adoption_source"], "fallback_0.3")
        self.assertEqual(by["a/none"]["adoption_growth"], 0.3)
        self.assertIn("adoption_growth", by["a/none"]["detail"]["missing"])

    def test_community_missing_fallback(self):
        rows = scoring.trend_score([
            repo("a/none", lang="Go", stars=120),
            repo("a/partial", lang="Go", stars=130,
                 tier2={"unique_contributors": 7}),
        ], NOW)
        by = {r["full_name"]: r for r in rows}
        self.assertEqual(by["a/none"]["community"], 0.0)
        # 仅 contributors 可用(n=1 → pct 0.5),其余缺失贡献 0
        self.assertAlmostEqual(by["a/partial"]["community"], 0.4 * 0.5)
        self.assertIn("unique_contributors", by["a/none"]["detail"]["missing"])
        self.assertIn("issue_close_rate", by["a/none"]["detail"]["missing"])
        self.assertIn("issue_response_hours", by["a/none"]["detail"]["missing"])


class TestProxyAndBuckets(unittest.TestCase):
    def test_cold_start_proxy_flagged(self):
        rows = scoring.trend_score([
            repo("a/low", lang="Rust", stars=100),
            repo("a/high", lang="Rust", stars=500),
        ], NOW)
        by = {r["full_name"]: r for r in rows}
        for r in rows:
            self.assertTrue(r["is_proxy"])
            self.assertEqual(r["proxy_source"], "stars/age")
            self.assertIsNone(r["v30"])
            self.assertIsNone(r["pulse"])
            self.assertEqual(r["pulse_penalty"], 1.0)
            self.assertIn("30d_stars_history", r["detail"]["missing"])
        self.assertEqual(by["a/low"]["growth"], 0.5)
        self.assertEqual(by["a/high"]["growth"], 1.0)
        self.assertEqual(by["a/high"]["pct"], 1.0)                    # 兼容旧 pct 字段

    def test_percentiles_isolated_per_bucket(self):
        # 不同语言桶:各自桶内只有 1 个样本 → 均 0.5
        separate = scoring.trend_score([
            repo("a/rust", lang="Rust", stars=100),
            repo("a/go", lang="Go", stars=999),
        ], NOW)
        for r in separate:
            self.assertEqual(r["growth"], 0.5)
        # 同桶:按 stars/age 排序 0.5 / 1.0
        same = scoring.trend_score([
            repo("a/rust1", lang="Rust", stars=100),
            repo("a/rust2", lang="Rust", stars=999),
        ], NOW)
        by = {r["full_name"]: r for r in same}
        self.assertEqual(by["a/rust1"]["growth"], 0.5)
        self.assertEqual(by["a/rust2"]["growth"], 1.0)

    def test_small_sample_single_real_repo(self):
        row = scoring.trend_score([
            repo("a/only", lang="Rust", stars=130,
                 tier2={"dependents": 20, "unique_contributors": 3,
                        "issue_close_rate": 0.5, "issue_response_hours": 84},
                 history={"s30": {"stars": 100, "dependents": 10}, "s7": {"stars": 110},
                          "s3": {"stars": 120}}),
        ], NOW)[0]
        self.assertAlmostEqual(row["growth"], 0.6 * 0.5 + 0.4 * 0.5)
        self.assertEqual(row["adoption_growth"], 0.5)
        self.assertAlmostEqual(row["community"], 0.4 * 0.5 + 0.4 * 0.5 + 0.2 * (1 - 84 / 168))

    def test_mixed_real_and_proxy_in_same_bucket(self):
        rows = scoring.trend_score([
            repo("a/real1", lang="Rust", stars=130, history={
                "s30": {"stars": 100}, "s7": {"stars": 110}, "s3": {"stars": 120}}),
            repo("a/real2", lang="Rust", stars=230, history={
                "s30": {"stars": 100}, "s7": {"stars": 120}, "s3": {"stars": 220}}),
            repo("a/proxy", lang="Rust", stars=500),
        ], NOW)
        by = {r["full_name"]: r for r in rows}
        self.assertFalse(by["a/real1"]["is_proxy"])
        self.assertEqual(by["a/real1"]["growth"], 0.5)
        self.assertEqual(by["a/real2"]["growth"], 1.0)
        self.assertTrue(by["a/proxy"]["is_proxy"])
        self.assertEqual(by["a/proxy"]["growth"], 0.5)      # 代理组独立分位数(n=1)

    def test_invalid_created_at_rows_are_skipped_not_crash(self):
        rows = scoring.trend_score([
            repo("a/good", created=CREATED),
            repo("b/null", created=None),
            repo("c/bad", created="not-a-date"),
        ], NOW)
        self.assertEqual([r["full_name"] for r in rows], ["a/good"])


if __name__ == "__main__":
    unittest.main()
