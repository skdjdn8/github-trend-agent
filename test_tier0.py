"""Tier0 查询集合/预算、28 桶映射、桶配额选择、窗口边界测试(纯 mock)。"""
import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

import buckets
import tiers

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


def make_candidate(name, lang, stars):
    return {"full_name": name, "language": lang, "stargazers_count": stars,
            "created_at": "2026-12-01T00:00:00Z", "fork": False}


class TestBuckets28(unittest.TestCase):
    def test_28_buckets_exact(self):
        self.assertEqual(len(buckets.LANG_BUCKET_NAMES), 7)
        self.assertEqual(len(buckets.AGE_BUCKET_NAMES), 4)
        self.assertEqual(len(buckets.ALL_BUCKETS), 28)
        self.assertEqual(len(set(buckets.ALL_BUCKETS)), 28)

    def test_lang_bucket_mapping_all_languages(self):
        expected = {
            "JavaScript": "JS/TS", "TypeScript": "JS/TS", "Rust": "Rust", "Go": "Go",
            "Python": "Python/ML", "Java": "JVM", "Kotlin": "JVM", "Scala": "JVM",
            "C": "C/C++/系统", "C++": "C/C++/系统", "Zig": "其他", "PHP": "其他", None: "其他",
        }
        for lang, bucket in expected.items():
            self.assertEqual(buckets.lang_bucket(lang), bucket, lang)

    def test_bucket_key_combines_lang_and_age(self):
        created = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertEqual(buckets.bucket_key("Rust", created, NOW), ("Rust", "0-30d"))
        old = datetime(2025, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(buckets.bucket_key("Rust", old, NOW), ("Rust", ">=180d"))


class TestQueriesAndWindow(unittest.TestCase):
    def test_default_window_is_90d_and_queries_cover_all_lang_buckets(self):
        qs = tiers.build_queries(NOW)
        self.assertTrue(all("created:>=2026-09-22" in p["query"] for p in qs))  # 90d 前
        self.assertTrue(all("pushed:>=2026-12-14" in p["query"] for p in qs))
        self.assertTrue(all("stars:>=200" in p["query"] for p in qs))
        covered = {p["lang_bucket"] for p in qs}
        self.assertEqual(covered, set(buckets.LANG_BUCKET_NAMES))
        self.assertEqual(len(qs), 9)

    def test_window_days_configurable(self):
        qs180 = tiers.build_queries(NOW, window_days=180)
        self.assertTrue(all("created:>=2026-06-24" in p["query"] for p in qs180))
        qs30 = tiers.build_queries(NOW, window_days=30)
        self.assertTrue(all("created:>=2026-11-21" in p["query"] for p in qs30))

    def test_reachable_age_buckets_by_window(self):
        self.assertEqual(tiers.reachable_age_buckets(90), ["0-30d", "30-90d"])
        self.assertEqual(tiers.reachable_age_buckets(180), ["0-30d", "30-90d", "90-180d"])
        self.assertEqual(tiers.reachable_age_buckets(365), buckets.AGE_BUCKET_NAMES)
        with self.assertRaises(ValueError):
            tiers.base_query(NOW, 0)

    def test_plan_budget_anonymous_and_token_and_remaining(self):
        self.assertEqual(len(tiers.plan_queries(NOW, max_queries=3)), 3)
        self.assertEqual(len(tiers.plan_queries(NOW, token=True)), 9)     # token 预算 30,实际 9
        self.assertEqual(len(tiers.plan_queries(NOW, search_remaining=2)), 2)
        self.assertEqual(tiers.plan_queries(NOW, search_remaining=0), [])
        # 默认未认证预算 10,查询集合 9 条,不突破 10/min
        self.assertLessEqual(len(tiers.plan_queries(NOW)), 10)

    def test_tier0_search_respects_budget_and_filters(self):
        calls = []
        items = [
            {"full_name": "a/awesome-rust", "description": "curated list", "fork": False},
            {"full_name": "b/good", "description": "tool", "fork": False, "language": "Rust"},
        ]
        def fake_fetch(url, token):
            calls.append(url)
            return {"total_count": 2, "items": items}
        out = io.StringIO()
        with redirect_stdout(out):
            cands = tiers.tier0_search(None, NOW, fetch=fake_fetch, budget=2)
        self.assertEqual(len(calls), 2)
        self.assertEqual([c["full_name"] for c in cands], ["b/good"])
        self.assertIn("total_count=2", out.getvalue())
        # 预算为 0 不发请求
        calls.clear()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tiers.tier0_search(None, NOW, fetch=fake_fetch, budget=0), [])
        self.assertEqual(calls, [])


class TestBucketSelection(unittest.TestCase):
    def _pool(self):
        langs = ["TypeScript", "Rust", "Go", "Python", "Java", "C++", "Zig"]
        out = []
        for i, lang in enumerate(langs):
            for j in range(6):
                out.append(make_candidate(f"{lang.lower()}/r{j}", lang, stars=1000 - i * 100 - j))
        return out

    def test_quota_each_language_bucket_at_least_2(self):
        cands = self._pool()
        selected = tiers.select_candidates(cands, 30, NOW)
        self.assertEqual(len(selected), 30)
        counts = tiers.bucket_counts(selected)
        for b in buckets.LANG_BUCKET_NAMES:
            self.assertGreaterEqual(counts[b], 2, b)
        self.assertEqual(tiers.quota_shortfalls(selected), {})
        self.assertEqual(len({c["full_name"] for c in selected}), 30)

    def test_quota_pulls_low_star_bucket_before_global_fill(self):
        cands = [make_candidate(f"rust/{i}", "Rust", 10000 - i) for i in range(10)]
        cands.append(make_candidate("zig/only", "Zig", 1))
        selected = tiers.select_candidates(cands, 5, NOW)
        names = {c["full_name"] for c in selected}
        self.assertIn("zig/only", names)            # 其他桶配额优先
        counts = tiers.bucket_counts(selected)
        self.assertGreaterEqual(counts["Rust"], 2)
        self.assertEqual(counts["其他"], 1)
        self.assertEqual(len(selected), 5)

    def test_shortfall_not_fabricated(self):
        cands = [make_candidate("rust/one", "Rust", 500)]
        selected = tiers.select_candidates(cands, 30, NOW)
        self.assertEqual([c["full_name"] for c in selected], ["rust/one"])
        short = tiers.quota_shortfalls(selected)
        self.assertEqual(short["Rust"], 1)
        self.assertEqual(short["Go"], 2)

    def test_dedup_excluded_and_n_boundaries(self):
        cands = [
            make_candidate("a/x", "Rust", 10), make_candidate("a/x", "Rust", 99),
            {"full_name": "b/awesome-list", "language": "Rust", "stargazers_count": 999,
             "description": "awesome list", "fork": False},
            {"full_name": "c/forked", "language": "Rust", "stargazers_count": 999, "fork": True},
        ]
        selected = tiers.select_candidates(cands, 30, NOW)
        self.assertEqual([c["full_name"] for c in selected], ["a/x"])
        self.assertEqual(tiers.select_candidates(cands, 0, NOW), [])

    def test_quota_respects_small_n(self):
        selected = tiers.select_candidates(self._pool(), 3, NOW)
        self.assertEqual(len(selected), 3)


if __name__ == "__main__":
    unittest.main()
