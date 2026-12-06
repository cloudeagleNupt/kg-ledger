"""资金面/技术面模块测试：新浪流向解析 / 日K技术指标 / 流向规律发现。"""

import unittest

import _bootstrap  # noqa: F401

from icg import fetch_moneyflow as fm

_SINA_SAMPLE = (
    '[{"opendate":"2026-10-30","trade":"42.4200","changeratio":"0.0435424",'
    '"turnover":"928.642","netamount":"46775096.3600","ratioamount":"0.0264995",'
    '"r0_net":"50660451.1200","r0_ratio":"0.02870069"},'
    '{"opendate":"2026-10-29","trade":"40.6500","changeratio":"-0.0745",'
    '"turnover":"740.0","netamount":"-173692000.0","ratioamount":"-0.1218",'
    '"r0_net":"-109500000.0","r0_ratio":"-0.0768"}]'
)


class TestSinaFlowParse(unittest.TestCase):
    def test_parse_fields(self):
        fm._get = lambda url, timeout=15: _SINA_SAMPLE.encode()  # 假数据注入
        try:
            flows = fm.fetch_flow_sina("999806", "SZ")
        finally:
            del fm._get
        self.assertEqual([f["date"] for f in flows], ["2026-10-29", "2026-10-30"])  # 升序
        t = flows[-1]
        self.assertAlmostEqual(t["close"], 42.42)
        self.assertAlmostEqual(t["pct"], 4.35, places=2)
        self.assertAlmostEqual(t["turnover_pct"], 9.29, places=2)
        self.assertAlmostEqual(t["r0_wan"], 5066.0, places=1)
        self.assertAlmostEqual(t["amount_yi"], 17.65, places=2)  # netamount/ratioamount 反推


def _kline(closes):
    """合成日K：[[date, open, close, high, low, volume手], ...]"""
    return [[f"2026-10-{i+1:02d}", str(c), str(c), str(c + 1), str(c - 1), "20000"]
            for i, c in enumerate(closes)]


class TestTechnicals(unittest.TestCase):
    def test_ma_bias_volume(self):
        closes = [10.0] * 20 + [20.0] * 5
        tech = fm.compute_technicals(_kline(closes))
        self.assertEqual(tech["ma5"], 20.0)
        self.assertEqual(tech["ma20"], 12.5)
        self.assertEqual(tech["close"], 20.0)
        self.assertEqual(tech["low20"], 9.0)
        self.assertEqual(tech["high20"], 21.0)
        self.assertEqual(tech["vol_ratio"], 1.0)

    def test_rsi_all_gains(self):
        tech = fm.compute_technicals(_kline([float(i) for i in range(1, 30)]))
        self.assertEqual(tech["rsi6"], 100.0)

    def test_empty(self):
        self.assertEqual(fm.compute_technicals([]), {})


def _flow(date, pct, r0, net=None, amount=10.0):
    return {"date": date, "close": 10.0, "pct": pct, "turnover_pct": 5.0,
            "r0_wan": r0, "net_wan": net if net is not None else r0, "amount_yi": amount}


class TestFlowIndicators(unittest.TestCase):
    def test_streak_and_sums(self):
        flows = [_flow(f"2026-10-{d}", 1.0, 100.0 * (i + 1)) for i, d in enumerate(
            ["24", "25", "26", "27", "28"])]
        ind = fm.flow_indicators(flows)
        self.assertEqual(ind["streak"], 5)
        self.assertEqual(ind["sum5_wan"], 1500.0)
        self.assertEqual(ind["sum3_wan"], 1200.0)

    def test_divergence_both(self):
        up = fm.flow_indicators([_flow("2026-10-29", 2.0, -500.0)])
        self.assertIn("价涨资出", up["divergence"])
        down = fm.flow_indicators([_flow("2026-10-29", -2.0, 500.0)])
        self.assertIn("价跌资入", down["divergence"])

    def test_nextday_stat(self):
        flows = [_flow("2026-10-26", 1.0, 100.0),   # 流入 → 次日涨
                 _flow("2026-10-27", 1.0, 100.0),   # 流入 → 次日跌
                 _flow("2026-10-28", -1.0, -100.0),
                 _flow("2026-10-29", 1.0, 100.0)]
        ind = fm.flow_indicators(flows)
        self.assertEqual(ind["nextday"], {"n": 3, "pos": 2, "hit": 1})

    def test_r0_ratio(self):
        flows = [_flow(f"2026-10-{20+i}", 1.0, 1000.0, amount=10.0) for i in range(5)]
        ind = fm.flow_indicators(flows)
        # 5 日主力净流入 5000 万 = 0.5 亿，成交额 50 亿 → 1.0%
        self.assertAlmostEqual(ind["r0_ratio5_pct"], 1.0, places=2)


class TestFlowPatterns(unittest.TestCase):
    def test_profile_and_pctile(self):
        flows = [_flow(f"2026-10-{10+i}", 1.0, float((i % 5 - 2) * 100)) for i in range(10)]
        pat = fm.flow_patterns(flows)
        self.assertEqual(pat["n"], 10)
        self.assertEqual(pat["inflow_day_pct"], 40.0)  # r0 为 +200/+100/0/-100/-200 循环
        self.assertIn("today_pctile", pat)
        self.assertEqual(pat["big_days"], 0)

    def test_streaks(self):
        seq = [100.0] * 4 + [-50.0] * 2 + [100.0, -50.0] * 3
        flows = [_flow(f"2026-10-{10+i}", 1.0, x) for i, x in enumerate(seq)]
        pat = fm.flow_patterns(flows)
        self.assertEqual(pat["max_in"], 4)
        self.assertEqual(pat["max_out"], 2)

    def test_delta5(self):
        flows = [_flow(f"2026-10-{10+i}", 1.0, -100.0) for i in range(5)]
        flows += [_flow(f"2026-10-{15+i}", 1.0, 300.0) for i in range(5)]
        pat = fm.flow_patterns(flows)
        self.assertEqual(pat["delta5_wan"], 400.0)

    def test_key_indicator_ranking(self):
        # r0 完美预测次日（流入→次日涨/流出→次日跌），换手率无规律 → 主力净流入应排第一
        flows = []
        for i in range(21):
            flows.append({"date": f"2026-10-{10+i:02d}", "close": 10.0,
                          "pct": 2.0 if i % 2 == 0 else -2.0,
                          "turnover_pct": 5.0 if i % 3 else 9.0,
                          "r0_wan": 0.0, "net_wan": 0.0, "amount_yi": 10.0})
        for i in range(20):  # 当日 r0 符号 = 次日 pct 符号
            flows[i]["r0_wan"] = 500.0 if flows[i + 1]["pct"] > 0 else -500.0
            flows[i]["net_wan"] = 300.0 if flows[i + 1]["pct"] > 0 else -300.0
        flows[20]["r0_wan"] = 100.0
        pat = fm.flow_patterns(flows)
        cands = pat["key_indicators"]
        self.assertTrue(cands)
        self.assertEqual(cands[0]["label"], "主力净流入（为正）")
        self.assertGreaterEqual(cands[0]["lift"], 90.0)
        self.assertEqual(cands[0]["n"], 20)


class TestRegimeChange(unittest.TestCase):
    def _flip_flows(self):
        """前半段 流入→次日跌/流出→次日涨（反向）；后半段 流入→次日涨/流出→次日跌（正向）。"""
        pcts = [1.0] + [-1.0] * 8 + [1.0, 1.0] + [1.0] * 8 + [-1.0]          # 20 天
        r0s = ([100.0] * 8 + [-100.0] * 2) + ([100.0] * 8 + [-100.0] * 2)
        return [{"date": f"2026-10-{i+1:02d}", "close": 10.0, "pct": pcts[i],
                 "turnover_pct": 5.0, "r0_wan": r0s[i], "net_wan": r0s[i],
                 "amount_yi": 5.0 if i < 10 else 15.0} for i in range(20)]

    def test_halves(self):
        rc = fm.flow_regime_change(self._flip_flows())
        self.assertEqual(rc["first"]["inflow_pct"], 80.0)
        self.assertEqual(rc["first"]["mean_amount_yi"], 5.0)
        self.assertEqual(rc["second"]["mean_amount_yi"], 15.0)
        self.assertEqual(rc["first"]["hit_pos"], 0.0)
        self.assertEqual(rc["second"]["hit_pos"], 100.0)

    def test_flip_verdict(self):
        vs = fm.regime_verdicts(fm.flow_regime_change(self._flip_flows()))
        self.assertTrue(any("翻转" in x for x in vs))
        self.assertTrue(any("量能显著放大" in x for x in vs))

    def test_too_few_samples(self):
        self.assertEqual(fm.flow_regime_change([]), {"n": 0})
        self.assertEqual(fm.regime_verdicts({"n": 3}), [])


class TestResilientFetch(unittest.TestCase):
    def test_retry_browser_ua_on_http_error(self):
        # 首次默认 UA 报 501 → 应换浏览器 UA 重试成功（复现 2026-12-01 新浪 501 场景）
        import urllib.error
        import urllib.request as ur
        from unittest import mock
        def boom(url, timeout=15):
            raise urllib.error.HTTPError(url, 501, "Not Implemented", {}, None)
        orig = getattr(fm, "_get", None)  # 前置用例 del 掉的兼容处理
        fm._get = boom
        try:
            fake = mock.Mock()
            fake.read = mock.Mock(return_value=b'[]')
            with mock.patch.object(ur, "urlopen", return_value=fake):
                self.assertEqual(fm._get_resilient("http://example.test"), b'[]')
        finally:
            if orig is None:
                try:
                    del fm._get
                except AttributeError:
                    pass
            else:
                fm._get = orig  # 恢复（del 会永久删属性，影响后续用例）

    def test_em_check_parse(self):
        sample = (b'{"rc":0,"data":{"code":"999806","klines":['
                  b'"2026-12-04,41198864.0,24362768.0,-65561648.0,-14412048.0,55610912.0,'
                  b'1.85,1.09,-2.94,-0.65,2.49,44.50,2.39,0.00,0.00"]}}')
        orig = fm._get_resilient
        fm._get_resilient = lambda url, timeout=15: sample
        try:
            chk = fm.fetch_flow_em_check("999806", "SZ")
        finally:
            fm._get_resilient = orig
        self.assertEqual(chk["date"], "2026-12-04")
        self.assertAlmostEqual(chk["em_main_wan"], 4119.9, places=1)  # 元 → 万
        self.assertAlmostEqual(chk["close"], 44.50)
        self.assertAlmostEqual(chk["pct"], 2.39)

    def test_em_check_failure_returns_none(self):
        orig = fm._get_resilient
        fm._get_resilient = lambda url, timeout=15: (_ for _ in ()).throw(RuntimeError("down"))
        try:
            self.assertIsNone(fm.fetch_flow_em_check("999806", "SZ"))
        finally:
            fm._get_resilient = orig


class TestUpdateMoneyflow(unittest.TestCase):
    def _companies(self):
        return [("C1", "测试股份", "999001", "SZ", "测试板块", True)]

    def test_degraded_flag_on_failure_and_old_flow_kept(self):
        import tempfile, json
        from pathlib import Path
        tmp = Path(tempfile.mkdtemp()) / "mf.json"
        old_flow = [{"date": "2026-10-30", "close": 42.0, "pct": 1.0, "turnover_pct": 5.0,
                     "net_wan": 100.0, "r0_wan": 100.0, "amount_yi": 10.0}]
        tmp.write_text(json.dumps({"tickers": {"999001": {"name": "测试股份", "flow": old_flow}}},
                                  ensure_ascii=False), encoding="utf-8")
        saved = (fm.fetch_flow_sina, fm.fetch_kline)
        fm.fetch_flow_sina = lambda t, e: (_ for _ in ()).throw(RuntimeError("sina down"))
        fm.fetch_kline = lambda t, e, n=60: []
        try:
            ok = fm.update_moneyflow(tmp, self._companies())
        finally:
            fm.fetch_flow_sina, fm.fetch_kline = saved
        self.assertEqual(ok, 0)
        ent = json.loads(tmp.read_text(encoding="utf-8"))["tickers"]["999001"]
        self.assertEqual(ent["flow"], old_flow)      # 旧数据保留
        self.assertIn("degraded", ent)               # 降级标记显式化
        self.assertIn("sina down", ent["degraded"]["reason"])

    def test_em_check_and_diverge_recorded(self):
        import tempfile, json
        from pathlib import Path
        tmp = Path(tempfile.mkdtemp()) / "mf.json"
        flows = [{"date": "2026-10-30", "close": 42.0, "pct": 1.0, "turnover_pct": 5.0,
                  "net_wan": 100.0, "r0_wan": 100.0, "amount_yi": 10.0}]
        saved = (fm.fetch_flow_sina, fm.fetch_kline, fm.fetch_flow_em_check)
        fm.fetch_flow_sina = lambda t, e: flows
        fm.fetch_kline = lambda t, e, n=60: []
        fm.fetch_flow_em_check = lambda t, e: {"date": "2026-10-30", "em_main_wan": -50.0,
                                               "close": 42.0, "pct": 1.0}
        try:
            ok = fm.update_moneyflow(tmp, self._companies())
        finally:
            fm.fetch_flow_sina, fm.fetch_kline, fm.fetch_flow_em_check = saved
        self.assertEqual(ok, 1)
        ent = json.loads(tmp.read_text(encoding="utf-8"))["tickers"]["999001"]
        self.assertEqual(ent["em_check"]["sina_r0_wan"], 100.0)
        self.assertTrue(ent["em_check"]["diverge"])  # EM 负 vs 新浪正 → 符号不一致记录


if __name__ == "__main__":
    unittest.main()
