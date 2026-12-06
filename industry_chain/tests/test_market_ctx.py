"""市场上下文层：指数解析 / 篮子合成 / 门状态 / 历史日门回溯 / 加门验证。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg import market_ctx
from icg.experience import validate_price, _SIGNAL_FNS


def _ctx() -> dict:
    """构造市场上下文：创业板指前 20 天平、后 6 天连涨（顺风）；材料篮 5 日累计正。"""
    cx = []
    for i in range(26):
        cx.append({"date": f"2026-10-{i+1:02d}",
                   "close": 2000.0 if i < 20 else 2000.0 + (i - 19) * 50.0,
                   "pct": 0.0 if i < 20 else 2.0})
    bk = [{"date": f"2026-10-{i+1:02d}", "pct": 1.0 if i >= 20 else -1.0}
          for i in range(26)]
    return {"chinext": cx, "basket_anchor": bk, "basket_icg": bk}


class TestGate(unittest.TestCase):
    def test_gate_state_tailwind(self):
        g = market_ctx.gate_state(_ctx())
        self.assertTrue(g["ok"])
        self.assertTrue(g["chinext_above_ma20"])
        self.assertGreater(g["chinext_mom5"], 0)
        self.assertTrue(g["tailwind"])

    def test_gate_state_at_historical(self):
        ctx = _ctx()
        # i=20（"2026-10-21"）：MA20 刚满 20 天，指数平盘 mom5=0、篮子 5 日累计 -1 → 非顺风
        g0 = market_ctx.gate_state_at(ctx, "2026-10-21", "basket_anchor")
        self.assertIsNotNone(g0)
        self.assertFalse(g0)
        # i=25（"2026-10-26"）：动量/均线/篮子全部转正 → 顺风
        g1 = market_ctx.gate_state_at(ctx, "2026-10-26", "basket_anchor")
        self.assertTrue(g1)
        # 未知日期 → None（不冤枉历史信号）
        self.assertIsNone(market_ctx.gate_state_at(ctx, "2026-12-31", "basket_anchor"))

    def test_validate_price_gate(self):
        ctx = _ctx()
        # 低换手日看多（E4 多头臂）；26 天，T+1 验证
        flows = []
        for i in range(26):
            flows.append({"date": f"2026-10-{i+1:02d}", "r0_wan": 0.0,
                          "turnover_pct": 2.0,
                          "close": 10.0 + i * 0.1})  # 恒涨
        fn = _SIGNAL_FNS["turnover_dip"]
        ungated = validate_price(flows, fn, horizon=1)
        self.assertGreater(ungated["n"], 0)
        # 加门：仅逆风日启用 → 只剩 i<20 的样本（篮子逆风段）
        gated = validate_price(
            flows, fn, horizon=1,
            gate_fn=lambda d: (g := market_ctx.gate_state_at(ctx, d, "basket_anchor")) is not None and not g)
        self.assertGreater(gated["n"], 0)
        self.assertLess(gated["n"], ungated["n"])   # 门过滤掉了顺风段
        self.assertEqual(gated["hit_pct"], 100.0)   # 恒涨数据下逆风段全中

    def test_basket_series_equal_weight(self):
        mf = {"A": {"flow": [{"date": "d1", "pct": 2.0}, {"date": "d2", "pct": 4.0}]},
              "B": {"flow": [{"date": "d1", "pct": 0.0}]}}
        s = market_ctx.basket_series(mf, {"A", "B"})
        self.assertEqual(s[0]["pct"], 1.0)   # (2+0)/2
        self.assertEqual(s[1]["pct"], 4.0)   # B 无 d2 数据不参与


if __name__ == "__main__":
    unittest.main()
