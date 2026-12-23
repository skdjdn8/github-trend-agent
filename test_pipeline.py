"""pipeline 辅助:坏 created_at 不抛异常,被剔除并报告。"""
import unittest
from datetime import datetime, timezone

import pipeline


class TestCreatedAt(unittest.TestCase):
    def test_parse_created_at_invalid_returns_none(self):
        self.assertIsNone(pipeline.parse_created_at(None))
        self.assertIsNone(pipeline.parse_created_at(""))
        self.assertIsNone(pipeline.parse_created_at("not-a-date"))
        self.assertEqual(pipeline.parse_created_at("2026-12-01T00:00:00Z"),
                         datetime(2026, 12, 1, tzinfo=timezone.utc))

    def test_drop_invalid_created_at(self):
        rows = [{"full_name": "a/ok", "created_at": "2026-12-01T00:00:00Z"},
                {"full_name": "b/null", "created_at": None},
                {"full_name": "c/bad", "created_at": "x"}]
        valid, bad = pipeline.drop_invalid_created_at(rows)
        self.assertEqual([r["full_name"] for r in valid], ["a/ok"])
        self.assertEqual(bad, ["b/null", "c/bad"])


if __name__ == "__main__":
    unittest.main()
