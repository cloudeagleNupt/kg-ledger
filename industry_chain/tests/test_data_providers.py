"""数据源 fallback：主源成功不触回退 / 主源失败回退东财并打标签 / 行情缺失标的兜底。"""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

import pandas as pd

from icg import data_providers as dp


class TestFlowFallback(unittest.TestCase):
    DF = pd.DataFrame({
        "日期": ["2026-12-05", "2026-12-04"],
        "收盘价": [43.0, 44.5], "涨跌幅": [-3.37, 2.39],
        "换手率": [6.0, 10.62], "主力净流入-净额": [-5000.0e4, 20800.0e4],
    })

    def test_primary_success_no_fallback(self):
        rows, src = dp.fetch_flow("300806", "SZ",
                                  ak_df=self.DF) if False else self._call()
        self.assertEqual(src, "sina")
        self.assertTrue(all("flow_source" not in r for r in rows))

    def _call(self):
        def ok(ticker, exch, num=40):
            return [{"date": "2026-12-04", "close": 44.5, "pct": 2.39, "turnover_pct": 10.62,
                     "net_wan": 20800.0, "r0_wan": 20800.0, "amount_yi": 22.3}]
        import icg.data_providers as m
        orig = m.fetch_flow_sina
        m.fetch_flow_sina = ok
        try:
            return m.fetch_flow("300806", "SZ", ak_df=self.DF)
        finally:
            m.fetch_flow_sina = orig

    def test_fallback_to_em_tagged(self):
        import icg.data_providers as m
        def fail(ticker, exch, num=40):
            raise ConnectionError("sina down")
        orig = m.fetch_flow_sina
        m.fetch_flow_sina = fail
        try:
            rows, src = m.fetch_flow("300806", "SZ", ak_df=self.DF)
        finally:
            m.fetch_flow_sina = orig
        self.assertEqual(src, "em")
        self.assertEqual([r["date"] for r in rows], ["2026-12-04", "2026-12-05"])  # 升序
        self.assertEqual(rows[0]["r0_wan"], 20800.0)
        self.assertEqual(rows[0]["flow_source"], "em")
        self.assertIsNone(rows[0]["amount_yi"])  # EM 口径无成交额等价字段

    def test_quotes_missing_filled(self):
        def primary(codes):
            return {"300806": {"price": 44.5, "pct": 2.39}}
        spot = {"002585": {"price": 5.0, "pct": 1.0, "_source": "em"}}
        got = dp.fetch_quotes_with_fallback([("300806", "sz300806"), ("002585", "sz002585")],
                                            primary, spot=spot)
        self.assertEqual(got["300806"]["price"], 44.5)
        self.assertEqual(got["002585"]["_source"], "em")

    def test_quotes_no_missing_no_fallback(self):
        def primary(codes):
            return {"300806": {"price": 44.5}}
        got = dp.fetch_quotes_with_fallback([("300806", "sz300806")], primary,
                                            spot={"300806": {"price": 1.0}})
        self.assertEqual(got["300806"]["price"], 44.5)


if __name__ == "__main__":
    unittest.main()
