"""output.daily 输出语义测试:空数据不得伪装成业务结论;unknown 覆盖率缺口可辨认。"""
import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

import output

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
MARKET = {
    "Rust": {"level": "rising", "updated_at": "2026-12-20"},
    "PHP": {"level": "declining", "updated_at": "2026-11-01"},   # 过期(50d)
}


def row(name, lang, forks=0, pct=0.5):
    return {"full_name": name, "lang": lang, "forks": forks, "pct": pct,
            "velocity": 100.0, "bucket": ("其他", "0-30d"), "is_proxy": False}


class TestOutputDaily(unittest.TestCase):
    def _run(self, rows, market=MARKET):
        buf = io.StringIO()
        with redirect_stdout(buf):
            output.daily(rows, market, NOW)
        return buf.getvalue()

    def test_empty_rows_is_not_reported_as_unknown_empty(self):
        # 限流/全部失败导致 rows=0 时,不能印「unknown 为空 ✗ → gate/阈值需校准」
        text = self._run([])
        self.assertIn("未获取到候选数据", text)
        self.assertNotIn("unknown 为空 ✗", text)
        self.assertNotIn("unknown 冒头 ✓", text)

    def test_unknown_breakdown_distinguishes_coverage_gap_from_stale(self):
        text = self._run([
            row("ziglang/zig", "Zig"),
            row("elixir-lang/elixir", "Elixir"),
            row("php/framework", "PHP"),            # 信号过期 → unknown(stale)
            row("rust/crate", "Rust"),              # pass
        ])
        self.assertIn("unknown 冒头 ✓", text)
        self.assertIn("覆盖率缺口", text)
        self.assertIn("Zig×1", text)
        self.assertIn("Elixir×1", text)
        self.assertIn("信号已过期", text)

    def test_no_coverage_gap_note_when_all_covered(self):
        text = self._run([row("rust/crate", "Rust")])
        self.assertIn("unknown 为空 ✗", text)
        self.assertNotIn("覆盖率缺口", text)


if __name__ == "__main__":
    unittest.main()
