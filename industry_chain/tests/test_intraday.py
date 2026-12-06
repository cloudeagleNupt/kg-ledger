"""盘中实时层：行情串/分时解析 + TTL 缓存 + 失败回退（全程 mock，不联网）。"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg import intraday

# 2026-11-13 示例新材真实腾讯行情串（收盘后）
_RT = ('v_sz999806="51~示例新材~999806~39.00~45.69~46.01~474548~191746~282803~39.00~'
       '270~0.00~0~0.00~0~0.00~0~0.00~0~39.00~0~0.00~0~0.00~0~0.00~0~0.00~0~~'
       '20261113152630~-6.69~-14.64~47.28~38.85~39.00/474548/1984246029~474548~'
       '198425~10.46~300.28~~47.28~38.85~18.45~176.99~246.29~10.42~54.83~36.55~'
       '1.37~270~41.68~300.15~443.88~~2.70~176512.9951~25.1975~59";')

_MINUTE = json.dumps({"code": 0, "msg": "", "data": {"sz999806": {"data": {
    "date": "20261113",
    "data": ["0930 46.01 3389 15592789.00", "0931 45.08 21749 100340572.87",
             "1500 39.00 50000 1984246029.00"]}}}})


class TestParse(unittest.TestCase):
    def test_rt_quote_fields(self):
        q = intraday.parse_rt_quote(_RT)["999806"]
        self.assertEqual(q["name"], "示例新材")
        self.assertAlmostEqual(q["price"], 39.00)
        self.assertAlmostEqual(q["prev_close"], 45.69)
        self.assertAlmostEqual(q["pct"], -14.64)
        self.assertAlmostEqual(q["high"], 47.28)
        self.assertAlmostEqual(q["low"], 38.85)
        self.assertAlmostEqual(q["amount_wan"], 198425)
        self.assertAlmostEqual(q["turnover_pct"], 10.46)
        self.assertEqual(q["time"], "20261113152630")

    def test_rt_quote_tolerates_garbage(self):
        self.assertEqual(intraday.parse_rt_quote('v_pv_none_match="1";'), {})

    def test_minute_fields(self):
        m = intraday.parse_minute(_MINUTE, "sz999806")
        self.assertEqual(m["date"], "20261113")
        self.assertEqual(len(m["points"]), 3)
        self.assertEqual(m["points"][0], ("0930", 46.01, 3389, 15592789.0))
        self.assertEqual(m["points"][-1][1], 39.00)

    def test_minute_tolerates_garbage(self):
        self.assertEqual(intraday.parse_minute("not json", "sz999806")["points"], [])


class TestCache(unittest.TestCase):
    CODES = [("999806", "sz999806")]
    GOOD = {"999806": {"quote": {"price": 39.0, "time": "20261113152630"},
                       "minute": {"date": "20261113", "points": [("0930", 46.0, 1, 1.0)]}}}

    def test_fresh_cache_no_network(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "data" / "intraday.json").write_text(json.dumps(
                {"999806": {**self.GOOD["999806"], "_ts": time.time(), "_m_ts": time.time()}}),
                encoding="utf-8")
            with mock.patch.object(intraday, "fetch_intraday",
                                   side_effect=AssertionError("不应联网")):
                out = intraday.get_intraday(root, self.CODES, minute_for="999806")
            self.assertFalse(out["999806"]["stale"])
            self.assertEqual(out["999806"]["quote"]["price"], 39.0)

    def test_expired_cache_refreshes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "data" / "intraday.json").write_text(json.dumps(
                {"999806": {**self.GOOD["999806"], "_ts": 1, "_m_ts": 1}}), encoding="utf-8")
            with mock.patch.object(intraday, "fetch_intraday", return_value=self.GOOD) as f:
                out = intraday.get_intraday(root, self.CODES, minute_for="999806")
            f.assert_called_once()
            self.assertFalse(out["999806"]["stale"])

    def test_fetch_failure_falls_back_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "data" / "intraday.json").write_text(json.dumps(
                {"999806": {**self.GOOD["999806"], "_ts": 1, "_m_ts": 1}}), encoding="utf-8")
            with mock.patch.object(intraday, "fetch_intraday", return_value={}):
                out = intraday.get_intraday(root, self.CODES, minute_for="999806")
            self.assertTrue(out["999806"]["stale"])          # 回退旧缓存并标注
            self.assertEqual(out["999806"]["quote"]["price"], 39.0)


if __name__ == "__main__":
    unittest.main()
