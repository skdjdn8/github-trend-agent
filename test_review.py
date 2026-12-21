"""--review 交互式人工复核测试:输入映射与 labels(source=manual_review)落库。"""
import os
import tempfile
import unittest

import buckets
import config
import review
import storage

DATE = "2026-12-21"


def _seed(conn, specs):
    for name, lang, gate, trend in specs:
        rid = storage.upsert_repo(conn, {
            "full_name": name, "lang": lang, "lang_bucket": buckets.lang_bucket(lang),
            "age_bucket": "0-30d", "stars": 100, "forks": 2,
            "gate_result": gate, "trend_score": trend,
        })
        storage.write_snapshot(conn, rid, DATE, stars=100, forks=2,
                               tier2={}, meta={"topics": []})
        storage.write_score(conn, rid, DATE, {
            "v30": 10.0, "v7": 8.0, "a": 0.8, "pulse": 0.2,
            "growth": 0.5, "adoption_growth": 0.4, "community": 0.3,
            "pulse_penalty": 1.0, "trend_score": trend, "is_proxy": 0,
            "detail": {"missing": []},
        })


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "review.db")
        self.cfg = config.AgentConfig()
        self.conn = storage.connect(self.db)
        storage.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_inputs_map_to_labels_and_quit(self):
        _seed(self.conn, [
            ("a/top", "Go", "pass", 0.9),
            ("b/mid", "Rust", "pass", 0.7),
            ("c/low", "Python", "pass", 0.5),
            ("d/tail", "Zig", "unknown", 0.2),
        ])
        inputs = iter(["up", "star", "s", "q", "down"])
        counts = review.run_review(
            self.conn, DATE, cfg=self.cfg, top_n=10,
            input_fn=lambda: next(inputs, ""), output_fn=lambda s: None)
        self.assertEqual(counts["added"], 2)
        self.assertEqual(counts["signals"], {"up": 1, "star": 1})
        labels = self.conn.execute(
            "SELECT r.full_name, l.feedback AS signal, l.source "
            "FROM labels l JOIN repos r ON r.id = l.repo_id ORDER BY l.id").fetchall()
        self.assertEqual([(r["full_name"], r["signal"], r["source"]) for r in labels],
                         [("a/top", "up", "manual_review"), ("b/mid", "star", "manual_review")])

    def test_no_candidates_returns_zero(self):
        counts = review.run_review(self.conn, DATE, cfg=self.cfg, top_n=10,
                                   input_fn=lambda: "", output_fn=lambda s: None)
        self.assertEqual(counts["total"], 0)
        self.assertEqual(counts["added"], 0)


if __name__ == "__main__":
    unittest.main()
