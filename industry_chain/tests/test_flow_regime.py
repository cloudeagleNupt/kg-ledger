"""状态识别层：regime 判定与状态条件权重（2026-11 复盘后的机制升级）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg.flow_forecast import _regime, _weights, forecast_next


def _flows(r0s: list[float]) -> list[dict]:
    return [{"date": f"2026-10-{i+1:02d}", "r0_wan": v, "pct": 0.0,
             "turnover_pct": 5.0, "net_wan": 0.0, "amount_yi": 10.0}
            for i, v in enumerate(r0s)]


class TestRegimeDetect(unittest.TestCase):
    def test_trend(self):
        r, rate = _regime(_flows([500.0] * 15))
        self.assertEqual(r, "trend")
        self.assertEqual(rate, 1.0)

    def test_revert(self):
        r, _ = _regime(_flows([3000.0, -3000.0] * 8))
        self.assertEqual(r, "revert")

    def test_mixed(self):
        # 构造延续率恰好 0.5（10 对中 5 同 5 反）→ 介于 0.45–0.55 之间为混沌态
        r0s = [1000.0, 1000.0, -1000.0, 1000.0, -1000.0, 1000.0,
               1000.0, 1000.0, -1000.0, -1000.0, -1000.0]
        r, rate = _regime(_flows(r0s))
        self.assertEqual(r, "mixed")
        self.assertEqual(rate, 0.5)

    def test_insufficient_data_is_mixed(self):
        r, rate = _regime(_flows([500.0] * 5))
        self.assertEqual(r, "mixed")
        self.assertIsNone(rate)

    def test_respects_end_index_no_lookahead(self):
        flows = _flows([500.0] * 10 + [-500.0] * 10)
        # end=10（含）：start=0，前 11 行全正 → 趋势态；再往后也不受后段影响
        r_early, _ = _regime(flows, end=10)
        self.assertEqual(r_early, "trend")
        # 末段：10 对里 1 个换向对 + 9 个同向对 → 0.9 仍判趋势态
        r_late, rate_late = _regime(flows)
        self.assertEqual(r_late, "trend")
        self.assertEqual(rate_late, 0.9)


class TestRegimeWeights(unittest.TestCase):
    def test_revert_regime_favors_range_over_momentum(self):
        """回归态（±3000 交替，|r0|≥大额线）：range 全中 → 权重 1.0；mom5 全错 → 0。"""
        flows = _flows([3000.0, -3000.0] * 20)
        regime, _ = _regime(flows)
        self.assertEqual(regime, "revert")
        w = _weights(flows)
        self.assertEqual(w["range"], 1.0)
        self.assertEqual(w["mom5"], 0.0)

    def test_trend_regime_favors_momentum(self):
        """趋势态（恒正流入）：streak/mom5 全中 → 权重 1.0；revert 全错 → 0。"""
        flows = _flows([500.0] * 30)
        regime, _ = _regime(flows)
        self.assertEqual(regime, "trend")
        w = _weights(flows)
        self.assertEqual(w["streak"], 1.0)
        self.assertEqual(w["mom5"], 1.0)
        self.assertEqual(w["revert"], 0.0)

    def test_learning_period_defaults(self):
        """样本不足：全部信号学习期 0.25。"""
        w = _weights(_flows([500.0] * 6))
        self.assertTrue(all(v == 0.25 for v in w.values()))

    def test_forecast_carries_regime_fields(self):
        fc = forecast_next(_flows([500.0] * 20), [])
        self.assertEqual(fc["regime"], "trend")
        self.assertEqual(fc["regime_rate"], 1.0)
        self.assertIn("regime", fc)
        self.assertEqual(fc["direction"], 1)  # 趋势态全中权重 → 出具流入


if __name__ == "__main__":
    unittest.main()
