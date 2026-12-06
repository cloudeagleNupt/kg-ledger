"""估值快照模块测试：腾讯行情解析 / 定期报告股东户数提取 / 估值推理分带。"""

import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401

from icg.fetch_valuation import (_parse_top_holder, classify_holder_action,
                                 extract_holder_nums, holder_flow_summary,
                                 parse_tencent_quote, valuation_reasoning)

# 2026-10-30 示例新材真实腾讯行情串（qt.gtimg.cn，~ 分隔）
_ANCHOR = ("51~示例新材~999806~42.42~40.65~39.00~423509~211414~212096~42.42~1550~"
         "42.41~41~42.40~44~42.39~30~42.38~21~42.43~39~42.44~3~42.45~30~42.46~11~"
         "42.47~25~~20261030161445~1.77~4.35~45.00~38.10~42.42/423509/1765129951~"
         "423509~176513~9.33~326.62~~45.00~38.10~16.97~192.51~267.89~11.33~48.78~"
         "32.52~1.56~1578~41.68~300.15~443.88~~2.70~176512.9951~25.1975~59")


class TestTencentParse(unittest.TestCase):
    def test_fields(self):
        q = parse_tencent_quote(_ANCHOR)
        self.assertEqual(q["name"], "示例新材")
        self.assertAlmostEqual(q["price"], 42.42)
        self.assertAlmostEqual(q["pe_ttm"], 326.62)
        self.assertAlmostEqual(q["pb"], 11.33)
        self.assertAlmostEqual(q["total_mv_yi"], 267.89)
        self.assertAlmostEqual(q["float_mv_yi"], 192.51)
        self.assertAlmostEqual(q["turnover_pct"], 9.33)
        self.assertEqual(q["quote_time"], "20261030161445")

    def test_missing_fields(self):
        q = parse_tencent_quote("51~测试~000001~10.0")
        self.assertIsNone(q["pe_ttm"])
        self.assertIsNone(q["pb"])
        self.assertEqual(q["price"], 10.0)


class TestHolderExtract(unittest.TestCase):
    def _write(self, d: Path, name: str, body: str):
        (d / name).write_text(body, encoding="utf-8")

    def test_latest_two_sorted(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            done = d / "done"
            done.mkdir()
            self._write(done, "20261029-1.md",
                        "# 测试股份：2026年三季度报告\n\n"
                        "2026-10-29，测试股份（300001）发布《测试股份：2026年三季度报告》。\n"
                        "【PDF 正文摘录】报告期末普通股股东总数 34,013 户其余内容")
            self._write(d, "20260820-2.md",
                        "# 测试股份：2026年半年度报告\n\n"
                        "2026-08-20，测试股份（300001）发布《测试股份：2026年半年度报告》。\n"
                        "【PDF 正文摘录】报告期末普通股股东总数 35,500 其余内容")
            self._write(d, "20261010-3.md",  # 非定期报告，应被忽略
                        "# 测试股份：关于股东减持的公告\n\n"
                        "2026-10-10，测试股份（300001）发布公告。\n"
                        "报告期末普通股股东总数 99,999 这条不应命中")
            out = extract_holder_nums([d])
            self.assertEqual(out["300001"], [("2026-08-20", 35500), ("2026-10-29", 34013)])


class TestValuationReasoning(unittest.TestCase):
    def test_high_pe_bullish(self):
        v = {"pe_ttm": 120.0, "pb": 5.0}
        lines = valuation_reasoning("利好", v)
        self.assertIn("高位", lines[0])
        self.assertIn("证伪", lines[0])

    def test_low_pe_bearish(self):
        lines = valuation_reasoning("利空", {"pe_ttm": 15.0})
        self.assertIn("已部分计价", lines[0])

    def test_loss_pe_distorted(self):
        lines = valuation_reasoning("中性", {"pe_ttm": -5.0, "pb": 2.0})
        self.assertIn("失真", lines[0])

    def test_holder_concentration(self):
        v = {"pe_ttm": 40.0, "holder_num": 33000, "holder_prev_num": 35500,
             "holder_date": "2026-10-29"}
        lines = valuation_reasoning("中性", v)
        self.assertIn("筹码趋于集中", lines[-1])

    def test_holder_dispersion_and_turnover(self):
        v = {"pe_ttm": 40.0, "turnover_pct": 12.0,
             "holder_num": 38000, "holder_prev_num": 35000, "holder_date": "2026-10-29"}
        lines = valuation_reasoning("中性", v)
        self.assertTrue(any("分歧" in x for x in lines))
        self.assertTrue(any("筹码分散" in x for x in lines))

    def test_pe_percentile(self):
        v = {"pe_ttm": 50.0, "pe_history": {f"2026-10-{d:02d}": float(d) for d in range(1, 11)}}
        lines = valuation_reasoning("中性", v)
        self.assertTrue(any("分位" in x and "100%" in x for x in lines))

    def test_pe_percentile_accumulating(self):
        lines = valuation_reasoning("中性", {"pe_ttm": 50.0, "pe_history": {"2026-11-01": 50.0}})
        self.assertTrue(any("积累中" in x for x in lines))

    def test_market_cap_and_float(self):
        small = valuation_reasoning("中性", {"pe_ttm": 40.0, "total_mv_yi": 80.0, "float_mv_yi": 40.0})
        self.assertTrue(any("小市值" in x for x in small))
        self.assertTrue(any("解禁" in x for x in small))
        big = valuation_reasoning("中性", {"pe_ttm": 40.0, "total_mv_yi": 600.0, "float_mv_yi": 590.0})
        self.assertTrue(any("大市值" in x for x in big))
        self.assertTrue(any("全流通" in x for x in big))

    def test_per_capita_concentration(self):
        v = {"pe_ttm": 40.0, "float_mv_yi": 192.51, "holder_num": 30000}
        lines = valuation_reasoning("中性", v)
        self.assertTrue(any("机构化" in x for x in lines))


class TestHolderActions(unittest.TestCase):
    def test_classify(self):
        ca = classify_holder_action
        self.assertEqual(ca("示例新材：关于控股股东部分股份质押的公告"), ("质押", "偏空"))
        self.assertEqual(ca("示例新材：关于控股股东部分股份解除质押的公告"), ("解押", "偏多"))
        self.assertEqual(ca("示例新材：关于回购股份注销完成暨股份变动的公告"), ("回购注销", "偏多"))
        self.assertEqual(ca("某公司：关于股东减持计划预披露的公告"), ("减持", "偏空"))
        self.assertEqual(ca("某公司：2026年限制性股票激励计划（草案）"), ("股权激励", "中性"))
        self.assertIsNone(ca("某公司：2026年三季度报告"))

    def test_summary_verdict_and_linkage(self):
        tight = holder_flow_summary([("2026-10-16", "质押", "偏空"),
                                     ("2026-09-24", "质押", "偏空"),
                                     ("2026-10-31", "回购注销", "偏多")])
        self.assertIn("偏紧", tight[0])
        warm = holder_flow_summary([("2026-10-31", "回购注销", "偏多"),
                                    ("2026-10-15", "增持", "偏多"),
                                    ("2026-10-16", "质押", "偏空")])
        self.assertIn("偏暖", warm[0])
        link = holder_flow_summary([("2026-10-16", "质押", "偏空"),
                                    ("2026-10-24", "质押", "偏空")], r0_ratio5=-1.5)
        self.assertTrue(any("双重压力共振" in x for x in link))
        empty = holder_flow_summary([])
        self.assertIn("无大股东", empty[0])

    def test_top_holder_parse(self):
        seg = ("公司 2026 年第三季度报告 前10名股东持股情况（不含通过转融通出借股份）"
               "股东名称股东性质持股比例持股数量持有有限售条件的股份数量质押、标记或冻结情况"
               "股份状态数量金闯境内自然人31.15%197,420,296149,115,222质押56,046,000"
               "施蓉境内自然人5.25%33,285,25324,963,940质押9,500,000"
               "香港中央结算有限公司境外法人0.77%4,865,2590不适用0")
        info = _parse_top_holder(seg)
        self.assertEqual(info["top_name"], "金闯")
        self.assertAlmostEqual(info["top_pct"], 31.15)
        self.assertEqual(info["top_shares"], 197420296)
        self.assertAlmostEqual(info["pledge_pct"], 28.4)
        self.assertAlmostEqual(info["hkcc_pct"], 0.77)

    def test_top_holder_column_major_traditional(self):
        # 三环集团（A+H 繁体季报，pdfminer 列式提取：名称/性质/比例列抱团，行结构打散）
        seg = ("前10名股東持股情況（不含通過轉融通出借股份）持有有限售條件的股份數量00080,221,100"
               "質押、標記或凍結情況股份狀態不適用數量000000股東名稱潮州市三江投資有限公司"
               "股東性質持股比例持股數量境內非國有法人32.32%645,357,856HKSCCNOMINEESLIMITED境外法人"
               "香港中央結算有限公司境外法人張萬鎮徐瑞英中國工商銀行股份有限公司—易方達創業板"
               "交易型開放式指數證券投資基金境內自然人境內自然人其他4.02%3.72%2.68%")
        info = _parse_top_holder(seg)
        self.assertEqual(info["top_name"], "潮州市三江投資有限公司")
        self.assertAlmostEqual(info["top_pct"], 32.32)

    def test_top_holder_shares_first_variant(self):
        # 永冠新材：持股数量列在持股比例之前、比例不带 % 号（表头"持股比例(%)"）
        seg = ("前10名股东持股情况（不含通过转融通出借股份）股东名称股东性质持股数量持股比例(%)"
               "持有有限售条件股份数量质押、标记或冻结情况股份状态数量"
               "吕新民境内自然人62,925,52026.470无0"
               "郭雪燕境内自然人12,136,6005.100无0")
        info = _parse_top_holder(seg)
        self.assertEqual(info["top_name"], "吕新民")
        self.assertAlmostEqual(info["top_pct"], 26.47)
        self.assertEqual(info["top_shares"], 62925520)


if __name__ == "__main__":
    unittest.main()
