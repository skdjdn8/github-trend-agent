"""gate adoption 分支测试:三态、采用门槛、过期、未知栈、forks 不参与。"""
import json
import os
import unittest
from datetime import datetime, timezone

import config
import gate

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


def load_seed():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_signal_seed.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


class TestGateAdoption(unittest.TestCase):
    def setUp(self):
        self.market = load_seed()
        self.cfg = config.AgentConfig(adoption_min_dependents=10, adoption_min_downloads=1000)

    def test_rising_neutral_without_adoption_pass(self):
        self.assertEqual(gate.gate({"lang": "Rust"}, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate({"lang": "Java"}, self.market, NOW, self.cfg), "pass")

    def test_declining_without_adoption_fail(self):
        self.assertEqual(gate.gate({"lang": "PHP"}, self.market, NOW, self.cfg), "fail")
        self.assertEqual(gate.gate({"lang": "PHP", "tier2": {}}, self.market, NOW, self.cfg), "fail")
        self.assertEqual(gate.gate({"lang": "PHP", "tier2": {"dependents": 9, "downloads": 999}},
                                   self.market, NOW, self.cfg), "fail")

    def test_declining_with_adoption_pass(self):
        row_dep = {"lang": "PHP", "tier2": {"dependents": 10}}
        row_dl = {"lang": "PHP", "tier2": {"dependents": None, "downloads": 1000}}
        self.assertEqual(gate.gate(row_dep, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate(row_dl, self.market, NOW, self.cfg), "pass")
        detail = gate.gate_detail(row_dep, self.market, NOW, self.cfg)
        self.assertEqual(detail["reason"], "declining_with_adoption")
        self.assertTrue(detail["adopted"])

    def test_threshold_boundaries(self):
        # dependents 边界:== 通过,< 失败
        self.assertEqual(gate.gate({"lang": "PHP", "dependents": 10}, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate({"lang": "PHP", "dependents": 9}, self.market, NOW, self.cfg), "fail")
        # downloads 边界
        self.assertEqual(gate.gate({"lang": "PHP", "downloads": 1000}, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate({"lang": "PHP", "downloads": 999}, self.market, NOW, self.cfg), "fail")
        # None 不算采用(不能当 0 或达标)
        self.assertEqual(gate.gate({"lang": "PHP", "dependents": None, "downloads": None},
                                   self.market, NOW, self.cfg), "fail")

    def test_unknown_stack_stays_unknown_even_with_adoption(self):
        row = {"lang": "Zig", "tier2": {"dependents": 999, "downloads": 999999}}
        self.assertEqual(gate.gate(row, self.market, NOW, self.cfg), "unknown")
        row2 = {"lang": None, "dependents": 999}
        self.assertEqual(gate.gate(row2, self.market, NOW, self.cfg), "unknown")

    def test_stale_signal_unknown_even_with_adoption(self):
        stale = {"PHP": {"level": "declining", "updated_at": "2026-11-01"}}     # 50d
        row = {"lang": "PHP", "tier2": {"dependents": 999}}
        self.assertEqual(gate.gate(row, stale, NOW, self.cfg), "unknown")
        self.assertEqual(gate.gate_detail(row, stale, NOW, self.cfg)["reason"], "stack_stale")
        # 恰好 30d 未过期
        fresh = {"PHP": {"level": "declining", "updated_at": "2026-11-21"}}
        self.assertEqual(gate.gate({"lang": "PHP"}, fresh, NOW, self.cfg), "fail")
        self.assertEqual(gate.gate({"lang": "PHP", "dependents": 10}, fresh, NOW, self.cfg), "pass")

    def test_unknown_reason_distinguishes_missing_from_stale(self):
        # 未覆盖语言(seed 没写)→ stack_missing;有信号但过期 → stack_stale
        missing = gate.gate_detail({"lang": "Zig"}, self.market, NOW, self.cfg)
        self.assertEqual(missing["route"], "unknown")
        self.assertEqual(missing["reason"], "stack_missing")
        stale = {"Rust": {"level": "rising", "updated_at": "2026-11-01"}}
        self.assertEqual(gate.gate_detail({"lang": "Rust"}, stale, NOW, self.cfg)["reason"],
                         "stack_stale")
        self.assertEqual(gate.demand_state("Zig", self.market, NOW), "missing")
        self.assertEqual(gate.demand_state("Rust", stale, NOW), "stale")
        self.assertEqual(gate.demand_state("Rust", self.market, NOW), "rising")

    def test_lang_lookup_is_case_insensitive(self):
        # 容忍 "rust" / "Rust" / 前后空白的大小写漂移,不让有数据的栈静默落 unknown
        self.assertEqual(gate.gate({"lang": "rust"}, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate({"lang": " TypeScript "}, self.market, NOW, self.cfg), "pass")
        self.assertEqual(gate.gate({"lang": "php"}, self.market, NOW, self.cfg), "fail")
        self.assertEqual(gate.gate_detail({"lang": "RUST"}, self.market, NOW, self.cfg)["reason"],
                         "demand_rising")

    def test_stale_days_configurable(self):
        # 50d 前:默认阈值 30d → stale/unknown;阈值放到 60d → 按原 level 路由
        stale50 = {"PHP": {"level": "declining", "updated_at": "2026-11-01"}}
        row = {"lang": "PHP"}
        self.assertEqual(gate.gate(row, stale50, NOW, self.cfg), "unknown")
        self.assertEqual(gate.gate(row, stale50, NOW, config.AgentConfig(stale_days=60)), "fail")
        self.assertEqual(config.load_config(env={"TREND_AGENT_STALE_DAYS": "60"}).stale_days, 60)

    def test_forks_never_affect_route(self):
        cases = [
            ({"lang": "Rust"}, "pass"),
            ({"lang": "PHP"}, "fail"),
            ({"lang": "PHP", "tier2": {"dependents": 10}}, "pass"),
            ({"lang": "Zig"}, "unknown"),
        ]
        for base, expected in cases:
            routes = set()
            for forks in (0, 5, 100, 10 ** 7):
                row = dict(base, forks=forks, stargazers_count=forks * 1000)
                routes.add(gate.gate(row, self.market, NOW, self.cfg))
            self.assertEqual(routes, {expected}, base)

    def test_configurable_thresholds_via_config_and_env(self):
        row = {"lang": "PHP", "dependents": 5}
        self.assertEqual(gate.gate(row, self.market, NOW, self.cfg), "fail")
        cfg2 = config.load_config(env={"ADOPTION_MIN_DEPENDENTS": "5"})
        self.assertEqual(gate.gate(row, self.market, NOW, cfg2), "pass")
        # dict 形式也可注入
        self.assertEqual(gate.gate(row, self.market, NOW, {"adoption_min_dependents": 5}), "pass")
        # downloads 门槛单独生效
        row_dl = {"lang": "PHP", "downloads": 100}
        self.assertEqual(gate.gate(row_dl, self.market, NOW, self.cfg), "fail")
        self.assertEqual(gate.gate(row_dl, self.market, NOW,
                                   {"adoption_min_downloads": 100}), "pass")

    def test_default_thresholds_are_conservative(self):
        cfg = config.load_config(env={})
        self.assertEqual(cfg.adoption_min_dependents, config.DEFAULT_ADOPTION_MIN_DEPENDENTS)
        self.assertEqual(cfg.adoption_min_downloads, config.DEFAULT_ADOPTION_MIN_DOWNLOADS)
        self.assertGreater(cfg.adoption_min_dependents, 0)
        self.assertGreater(cfg.adoption_min_downloads, 0)


if __name__ == "__main__":
    unittest.main()
