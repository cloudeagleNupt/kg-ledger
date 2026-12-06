"""自选股票池：注册校验 / 交易所判定 / 回填编排（mock 网络）/ 遥测节渲染。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from icg import user_pool
from icg.report import _forecast_telemetry


class TestPoolRegistry(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(
            user_pool, "POOL", Path(self._tmp.name) / "user_pool.json")
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_add_validate(self):
        ok, _ = user_pool.add_ticker("725", "京东方A")
        self.assertFalse(ok)                                   # 非 6 位
        ok, _ = user_pool.add_ticker("430047", "诺思兰德")
        self.assertFalse(ok)                                   # 北交所不在沪深范围
        ok, _ = user_pool.add_ticker("000725", "")
        self.assertFalse(ok)                                   # 名称空
        ok, msg = user_pool.add_ticker("000725", "京东方A")
        self.assertTrue(ok, msg)
        ok, _ = user_pool.add_ticker("000725", "京东方A")
        self.assertFalse(ok)                                   # 去重

    def test_exch_and_tuples(self):
        self.assertEqual(user_pool.exch_of("600519"), "SH")
        self.assertEqual(user_pool.exch_of("000725"), "SZ")
        user_pool.add_ticker("000725", "京东方A")
        t = user_pool.as_company_tuples()[0]
        self.assertEqual(t, ("U000725", "京东方A", "000725", "SZ", "自选池", True))
        user_pool.remove_ticker("000725")
        self.assertEqual(user_pool.load_pool(), [])


class TestOnboard(unittest.TestCase):
    def test_onboard_merges_and_backfills(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            # 预置 2 天旧数据，回填应 merge 到 4 天且旧记录保留
            (root / "data" / "moneyflow.json").write_text(json.dumps({"tickers": {
                "000725": {"name": "京东方A", "flow": [
                    {"date": "2026-11-11", "r0_wan": 1.0},
                    {"date": "2026-11-12", "r0_wan": 2.0}], "tech": {}}}}), encoding="utf-8")
            new_flows = [{"date": f"2026-11-0{i}", "r0_wan": float(i)} for i in (1, 2, 3, 4)]
            le = {"history": [{"date": "d"}, {"date": "e"}], "pending": None}
            with mock.patch("icg.fetch_moneyflow.update_moneyflow"), \
                 mock.patch("icg.fetch_moneyflow.fetch_flow_sina", return_value=new_flows), \
                 mock.patch("icg.fetch_valuation.fetch_quotes",
                            return_value={"000725": {"pe_ttm": 12.0}}), \
                 mock.patch("icg.flow_forecast.backfill", return_value=le) as bf:
                out = user_pool.onboard(root, "000725", "京东方A", num=300)
            self.assertEqual(out["flow_days"], 6)              # 2 旧 + 4 新（日期不重叠全保留）
            mf = json.loads((root / "data" / "moneyflow.json").read_text(encoding="utf-8"))
            dates = [f["date"] for f in mf["tickers"]["000725"]["flow"]]
            self.assertEqual(dates, sorted(dates))             # 按日期升序
            self.assertIn("2026-11-11", dates)                 # 旧记录保留
            v = json.loads((root / "data" / "valuation.json").read_text(encoding="utf-8"))
            self.assertEqual(v["tickers"]["000725"]["pe_ttm"], 12.0)
            bf.assert_called_once()
            self.assertEqual(out["ledger"], 2)


class TestTelemetry(unittest.TestCase):
    def test_renders_and_abstain_wording(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "data" / "flow_forecast.json").write_text(json.dumps({
                "999806": {"history": [], "pending": {
                    "date": "2026-11-13", "direction": 0, "score": 0.1,
                    "votes": {}, "weights": {},
                    "big": {"prob": 0.61, "base": 0.6, "n": 47, "big_wan": 2000}}}}),
                encoding="utf-8")
            html = _forecast_telemetry("S999806", root=root)
            self.assertIn("数据系统遥测", html)
            self.assertIn("弃权", html)                        # 弃权纪律如实展示
            self.assertIn("不构成任何证券买卖建议", html)
            # 合规红线：公开遥测节不得含方向预测与概率数字
            self.assertNotIn("偏流入", html)
            self.assertNotIn("偏流出", html)
            self.assertNotIn("61%", html)
            self.assertNotIn("大额净流入", html)

    def test_non_anchor_or_missing_returns_empty(self):
        self.assertEqual(_forecast_telemetry(None), "")
        self.assertEqual(_forecast_telemetry("NVDA"), "")
        self.assertEqual(_forecast_telemetry("S123"), "")


if __name__ == "__main__":
    unittest.main()
