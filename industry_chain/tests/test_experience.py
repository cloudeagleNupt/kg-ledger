"""经验规则库：信号函数 / 前推验证器 / 注册表 / 影子投票与晋升判定。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg import experience
from icg.flow_forecast import forecast_next, track_stats


def _flows(r0s, pcts=None, amounts=None, closes=None) -> list:
    n = len(r0s)
    pcts = pcts or [0.0] * n
    amounts = amounts or [10.0] * n
    closes = closes or [10.0] * n
    return [{"date": f"2026-10-{i+1:02d}", "r0_wan": r0s[i], "pct": pcts[i],
             "turnover_pct": 5.0, "net_wan": 0.0, "amount_yi": amounts[i],
             "close": closes[i]} for i in range(n)]


class TestRuleSignals(unittest.TestCase):
    def test_streak3(self):
        fn = experience._SIGNAL_FNS["streak3"]
        self.assertEqual(fn(_flows([100, 100, 100])), 1)
        self.assertEqual(fn(_flows([-100, -100, -100])), -1)
        self.assertEqual(fn(_flows([100, -100, 100])), 0)

    def test_vol_breakout(self):
        fn = experience._SIGNAL_FNS["vol_breakout"]
        # 前 20 日均额 10、收盘 10；第 21 天额 20(>1.5×10)、收盘 11 创 20 日新高、净流入正
        flows = _flows([100] * 20 + [500], amounts=[10.0] * 20 + [20.0],
                       closes=[10.0] * 20 + [11.0])
        self.assertEqual(fn(flows), 1)
        # 不放量不触发
        flows2 = _flows([100] * 20 + [500], amounts=[10.0] * 21,
                        closes=[10.0] * 20 + [11.0])
        self.assertEqual(fn(flows2), 0)
        # 净流入为负不触发
        flows3 = _flows([100] * 20 + [-500], amounts=[10.0] * 20 + [20.0],
                        closes=[10.0] * 20 + [11.0])
        self.assertEqual(fn(flows3), 0)

    def test_dip_volume(self):
        fn = experience._SIGNAL_FNS["dip_volume"]
        # 前 2 日下跌、今日放量 1.6×前5日均、收阳、净流入正
        flows = _flows([100] * 6, pcts=[0.0, 0.0, 0.0, -1.0, -1.0, 1.0],
                       amounts=[10.0] * 5 + [16.0])
        self.assertEqual(fn(flows), 1)
        # 无回调不触发
        flows2 = _flows([100] * 6, pcts=[0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                        amounts=[10.0] * 5 + [16.0])
        self.assertEqual(fn(flows2), 0)


class TestValidateAndRegistry(unittest.TestCase):
    def test_validate_rule_walkforward(self):
        # streak3 在"连3流入后第4日必流入"的构造数据上应 100% 命中
        r0s = [500.0] * 30
        res = experience.validate_rule(_flows(r0s), experience._SIGNAL_FNS["streak3"])
        self.assertGreater(res["n"], 0)
        self.assertEqual(res["hit_pct"], 100.0)

    def test_registry_integrity(self):
        rules = experience.load_rules()
        self.assertTrue(rules)
        for r in rules:  # 每条注册规则都有对应信号函数与来源链接
            self.assertIn(r["signal"], experience._SIGNAL_FNS, r["id"])
            self.assertTrue(r["url"].startswith("http"), r["id"])
        self.assertTrue(experience.shadow_signals())  # 默认全影子


class TestValidatePrice(unittest.TestCase):
    def test_turnover_dip_votes(self):
        fn = experience._SIGNAL_FNS["turnover_dip"]
        low = [{"date": "d1", "r0_wan": 0.0, "turnover_pct": 2.0}]
        high = [{"date": "d1", "r0_wan": 0.0, "turnover_pct": 9.0}]
        mid = [{"date": "d1", "r0_wan": 0.0, "turnover_pct": 5.0}]
        self.assertEqual(fn(low), 1)
        self.assertEqual(fn(high), -1)
        self.assertEqual(fn(mid), 0)

    def test_validate_price_walkforward(self):
        # 构造：低换手日（偶数日，价低 9.9）后必涨、高换手日（奇数日，价高 10.1）后必跌 → 规则全中
        fn = experience._SIGNAL_FNS["turnover_dip"]
        flows = []
        for i in range(30):
            low = i % 2 == 0
            flows.append({"date": f"2026-10-{i+1:02d}",
                          "r0_wan": 0.0,
                          "turnover_pct": 2.0 if low else 9.0,
                          "close": 9.9 if low else 10.1})
        res = experience.validate_price(flows, fn, horizon=1)
        self.assertGreater(res["n"], 0)
        self.assertEqual(res["hit_pct"], 100.0)

    def test_e4_registered_price5(self):
        rules = experience.load_rules()
        e4 = next(r for r in rules if r["id"] == "E4")
        self.assertEqual(e4["target"], "price5")
        self.assertEqual(e4["status"], "shadow")
        self.assertIn(e4["signal"], experience._SIGNAL_FNS)


class TestShadowIntegration(unittest.TestCase):
    REG = [{"id": "T1", "name": "测试规则", "url": "http://x", "source": "t",
            "hypothesis": "h", "signal": "streak3", "status": "shadow"}]

    def test_shadow_votes_recorded_and_promotion_flag(self):
        with tempfile.TemporaryDirectory() as td:
            reg = Path(td) / "experience_rules.json"
            reg.write_text(json.dumps(self.REG), encoding="utf-8")
            with mock.patch.object(experience, "REGISTRY", reg):
                fc = forecast_next(_flows([500.0] * 8), [])
                self.assertEqual(fc["shadow"].get("T1"), 1)  # 影子投票已记录
                # 构造 12 条全中的影子记录 → 可晋升
                hist = [{"date": f"d{i}", "direction": 0, "votes": {}, "weights": {},
                         "score": 0, "actual": 500.0, "hit": None,
                         "shadow": {"T1": 1}} for i in range(12)]
                st = track_stats(hist)
                rule = st["rules"][0]
                self.assertEqual(rule["hit_pct"], 100.0)
                self.assertTrue(rule["promotable"])
                # 命中率 <55% → 不可晋升
                hist2 = [dict(h, actual=(-500.0 if i % 2 else 500.0)) for i, h in enumerate(hist)]
                self.assertFalse(track_stats(hist2)["rules"][0]["promotable"])

    def test_active_rule_joins_main_pool(self):
        reg_data = [dict(self.REG[0], status="active")]
        with tempfile.TemporaryDirectory() as td:
            reg = Path(td) / "experience_rules.json"
            reg.write_text(json.dumps(reg_data), encoding="utf-8")
            with mock.patch.object(experience, "REGISTRY", reg):
                fc = forecast_next(_flows([500.0] * 8), [])
                self.assertIn("T1", fc["votes"])       # 晋升后入主投票池
                self.assertIn("T1", fc["weights"])
                self.assertNotIn("T1", fc["shadow"])   # 不再计影子


if __name__ == "__main__":
    unittest.main()
