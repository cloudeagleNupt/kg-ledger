"""模型选择：四组备选数学模型的行为差异 + 默认模型行为不变。

每个测试用 mc.save_group 切换模型、tearDown 还原配置层（备份/恢复真实
data/model_config.json），保证测试后系统行为与测试前一致。
"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))  # serve_review 等顶层脚本

import _bootstrap  # noqa: F401  (serve_review 等顶层脚本的路径引导)

from icg import model_config as mc
from icg.fetch_moneyflow import flow_patterns
from icg.fetch_valuation import valuation_reasoning
from icg.research import _validate_numbers


class _ConfigCase(unittest.TestCase):
    def setUp(self):
        self._bak = mc._PATH.read_text(encoding="utf-8") if mc._PATH.is_file() else None

    def tearDown(self):
        if self._bak is None:
            mc._PATH.unlink(missing_ok=True)
        else:
            mc._PATH.write_text(self._bak, encoding="utf-8")
        mc._cache = None


class TestValuationModel(_ConfigCase):
    def _hist(self, pe: float, n: int = 12) -> dict:
        """12 个历史快照：11 个 30、1 个 31 → 当前 PE=80 处 ~100% 分位；PE=30 处低分位。"""
        return {f"2026-10-{i+1:02d}": (30.0 if i else 31.0) for i in range(n)}

    def test_default_is_threshold(self):
        self.assertEqual(mc.cfg("valuation.model"), ["threshold"])  # multi 项统一返回列表
        lines = valuation_reasoning("利好", {"pe_ttm": 120.0, "pb": 5.0})
        self.assertIn("已处高位", lines[0])
        self.assertNotIn("分位法", lines[0])

    def test_percentile_high(self):
        mc.save_group("valuation", {"model": "percentile"})
        # 阈值法下 80 刚卡高位线；分位法下处自身历史 100% 分位，同样高位但措辞带分位
        lines = valuation_reasoning("利好", {"pe_ttm": 80.0, "pe_history": self._hist(80.0)})
        self.assertIn("分位（高位）", lines[0])
        self.assertIn("历史分位法", lines[0])

    def test_percentile_low_band_differs(self):
        mc.save_group("valuation", {"model": "percentile"})
        # PE=45：阈值法属中高（≥30），分位法处自身历史 0% 分位 → 低位带（模型结论分叉）
        hist = {f"2026-10-{i+1:02d}": (60.0 if i else 61.0) for i in range(12)}
        lines = valuation_reasoning("利好", {"pe_ttm": 45.0, "pe_history": hist})
        self.assertIn("低位带", lines[0])

    def test_percentile_fallback_when_insufficient(self):
        mc.save_group("valuation", {"model": "percentile"})
        # 只有 3 个快照（< min_pairs 10）→ 回落阈值法，且保留"积累中"提示
        lines = valuation_reasoning("利好", {"pe_ttm": 120.0,
                                             "pe_history": {"2026-11-01": 100.0,
                                                            "2026-11-02": 110.0,
                                                            "2026-11-03": 115.0}})
        self.assertIn("已处高位", lines[0])
        self.assertTrue(any("积累中" in x for x in lines))


class TestFlowModel(_ConfigCase):
    def _flows(self) -> list:
        """r0_wan 与次日涨跌幅严格单调（流入越大次日越涨）→ Spearman ρ ≈ 1。"""
        flows = []
        for i in range(21):
            flows.append({"date": f"2026-10-{i+1:02d}", "close": 10.0,
                          "pct": 0.5 * i - 5.0,  # -5 ~ +5 单调
                          "turnover_pct": 5.0, "r0_wan": 100.0 * i - 1000.0,
                          "net_wan": 0.0, "amount_yi": 10.0})
        return flows

    def test_default_lift_model(self):
        self.assertEqual(mc.cfg("flow.model"), ["lift"])
        pat = flow_patterns(self._flows())
        self.assertEqual(pat.get("key_indicators_model"), "lift")
        self.assertIn("lift", pat["key_indicators"][0])

    def test_spearman_model(self):
        mc.save_group("flow", {"model": "spearman"})
        pat = flow_patterns(self._flows())
        self.assertEqual(pat.get("key_indicators_model"), "spearman")
        top = pat["key_indicators"][0]
        self.assertEqual(top["label"], "主力净流入")
        self.assertAlmostEqual(top["rho"], 1.0, places=1)
        self.assertEqual(top["n"], 20)

    def test_spearman_respects_min_pairs(self):
        mc.save_group("flow", {"model": "spearman", "min_pairs": 50})
        pat = flow_patterns(self._flows())
        self.assertEqual(pat["key_indicators"], [])


class TestPriorityModel(_ConfigCase):
    """打分法 vs 词表法：同一事件两模型结论分叉的用例。

    serve_review.event_priority 依赖 store，用最小假对象模拟。
    """

    class _Obj:
        def __init__(self, properties):
            self.properties = properties

    class _Store:
        def __init__(self, objs):
            self._objs = objs

        def get(self, oid):
            return self._objs.get(oid)

    def _task(self, title: str, direction: str = "", days_ago: int = 10,
              rules: str = "", amount=None):
        ev_date = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")
        ev = self._Obj({"title": title, "event_date": ev_date})
        if amount is not None:
            ev.properties["amount_yi"] = amount
        pred = self._Obj({"event_id": "EV-1", "narrative": "", "direction": direction,
                          "rule_ids": rules})
        return self._Store({"EV-1": ev, "P-1": pred}), "RT-P-1"

    def test_default_keyword_model(self):
        import serve_review
        self.assertEqual(mc.cfg("priority.model"), ["keyword"])
        store, tid = self._task("关于股东减持的公告", days_ago=10)
        lvl, why = serve_review.event_priority(store, tid)
        self.assertEqual(lvl, 2)  # 词表法：单个风险词即紧急

    def test_score_stale_risk_word_not_urgent(self):
        mc.save_group("priority", {"model": "score"})
        import serve_review
        store, tid = self._task("关于股东减持的公告", days_ago=10)
        lvl, why = serve_review.event_priority(store, tid)
        self.assertEqual(lvl, 4)  # 打分法：风险词 2 分 + 陈旧 0 分 < 3，不紧急
        self.assertIn("打分法", why)

    def test_score_fresh_risk_word_is_urgent(self):
        mc.save_group("priority", {"model": "score"})
        import serve_review
        store, tid = self._task("关于股东减持的公告", days_ago=1)
        lvl, why = serve_review.event_priority(store, tid)
        self.assertEqual(lvl, 2)  # 风险词 2 + 时效 2 = 4 ≥ 3 紧急，但不重要

    def test_score_amount_makes_important(self):
        mc.save_group("priority", {"model": "score"})
        import serve_review
        store, tid = self._task("关于股东减持的公告", days_ago=1, amount=2.5)
        lvl, why = serve_review.event_priority(store, tid)
        self.assertEqual(lvl, 1)  # 紧急 4 分 + 金额 3 分 → 重要且紧急


class TestFlowOlsModel(_ConfigCase):
    def _flows(self, n: int = 30) -> list:
        """次日涨跌幅 = 2 × 当日主力净流入（亿）的确定性线性关系（pct[i] = 2·r0_yi[i-1]，
        与回归配对的 (当日特征 → 次日涨跌幅) 对齐）；净额恒 0（应被剔除），
        换手/成交额变动但与 y 无关（β 应 ≈0）。"""
        flows = []
        for i in range(n):
            r0_yi = (i % 7) - 3.0
            flows.append({"date": f"2026-10-{i+1:02d}", "close": 10.0,
                          "pct": 0.0,  # 占位，下面按前一日 r0 回填
                          "turnover_pct": 5.0 + (i % 3), "r0_wan": r0_yi * 10000.0,
                          "net_wan": 0.0, "amount_yi": 10.0 + (i % 4)})
        for i in range(1, n):
            flows[i]["pct"] = 2.0 * (flows[i - 1]["r0_wan"] / 10000.0)
        return flows

    def test_ols_recovers_coefficient(self):
        mc.save_group("flow", {"model": "ols"})
        pat = flow_patterns(self._flows())
        self.assertEqual(pat.get("key_indicators_model"), "ols")
        reg = pat.get("regression")
        self.assertIsNotNone(reg)
        top = reg["features"][0]
        self.assertEqual(top["label"], "主力净流入（亿）")
        self.assertAlmostEqual(top["beta"], 2.0, places=1)
        self.assertAlmostEqual(top["beta_star"], 1.0, places=1)
        self.assertGreaterEqual(reg["r2"], 0.99)
        self.assertIsNotNone(reg["oos_r2"])
        self.assertGreaterEqual(reg["oos_r2"], 0.99)

    def test_ols_drops_constant_features(self):
        mc.save_group("flow", {"model": "ols"})
        reg = flow_patterns(self._flows())["regression"]
        labels = [f["label"] for f in reg["features"]]
        self.assertNotIn("全口径净流入（亿）", labels)  # 恒 0 零方差，被剔除

    def test_ols_min_sample_guard(self):
        mc.save_group("flow", {"model": "ols"})
        reg = flow_patterns(self._flows(10))["regression"]  # 9 对 < 15
        self.assertIsNone(reg)


class TestValuationZscore(_ConfigCase):
    def test_zscore_high_band(self):
        mc.save_group("valuation", {"model": "zscore"})
        # 历史紧贴 50（σ=0.5），当前 60 → z=+20σ 高位；交错序列 φ≈-1 隔日反转
        hist = {f"2026-10-{i+1:02d}": (49.5 if i % 2 == 0 else 50.5) for i in range(12)}
        lines = valuation_reasoning("利好", {"pe_ttm": 60.0, "pe_history": hist})
        self.assertIn("σ（高位）", lines[0])
        self.assertIn("Z 分数法", lines[0])
        self.assertTrue(any("隔日反转" in x for x in lines))

    def test_zscore_halflife_estimated(self):
        mc.save_group("valuation", {"model": "zscore"})
        # AR(1) φ=0.7 衰减序列 → 应出具半衰期（0<φ<1）
        hist = {f"2026-10-{i+1:02d}": 50.0 + 0.7 ** i for i in range(12)}
        lines = valuation_reasoning("中性", {"pe_ttm": 50.5, "pe_history": hist})
        self.assertTrue(any("半衰期约" in x for x in lines), lines)

    def test_zscore_zero_variance_fallback(self):
        mc.save_group("valuation", {"model": "zscore"})
        hist = {f"2026-10-{i+1:02d}": 50.0 for i in range(12)}  # 零方差
        lines = valuation_reasoning("利好", {"pe_ttm": 120.0, "pe_history": hist})
        self.assertIn("已处高位", lines[0])          # 回落阈值法措辞
        self.assertNotIn("Z 分数法", lines[0])


class TestMixedModels(_ConfigCase):
    """多模型混搭：主模型出结论、对照模型出交叉验证、分叉如实标注。"""

    def test_valuation_fork_flagged(self):
        mc.save_group("valuation", {"model": ["threshold", "zscore"]})
        # 历史在 20/220 间交替（μ=120, σ=100）：阈值法 PE=120 ≥80 判高位；
        # Z 分数 z=0 判低位带 → 分叉
        hist = {f"2026-10-{i+1:02d}": (20.0 if i % 2 == 0 else 220.0) for i in range(12)}
        lines = valuation_reasoning("利好", {"pe_ttm": 120.0, "pe_history": hist})
        self.assertIn("已处高位", lines[0])                       # 主模型行不变
        self.assertTrue(any("对照·Z 分数法" in x and "分叉" in x for x in lines))
        self.assertTrue(any("多模型分叉提示" in x and "阈值法=高位" in x and "Z 分数法=低位带" in x
                            for x in lines))
        self.assertTrue(any("隔日反转" in x for x in lines))      # 对照模型的 AR(1) 附注也出具

    def test_valuation_agree_no_fork(self):
        mc.save_group("valuation", {"model": ["threshold", "percentile"]})
        hist = {f"2026-10-{i+1:02d}": 50.0 for i in range(12)}    # 分位 100% → 高位，一致
        lines = valuation_reasoning("利好", {"pe_ttm": 120.0, "pe_history": hist})
        self.assertTrue(any("对照·分位法" in x and "一致" in x for x in lines))
        self.assertFalse(any("多模型分叉提示" in x for x in lines))

    def test_flow_mixed_extras(self):
        mc.save_group("flow", {"model": ["lift", "spearman", "ols"]})
        flows = TestFlowOlsModel()._flows()
        pat = flow_patterns(flows)
        self.assertEqual(pat["key_indicators_model"], "lift")     # 首项为主
        self.assertTrue(pat["key_indicators"])
        self.assertIn("spearman", pat["extra_models"])
        self.assertIn("ols", pat["extra_models"])
        self.assertIsNotNone(pat["extra_models"]["ols"])

    def test_priority_mixed_annotation(self):
        mc.save_group("priority", {"model": ["keyword", "score"]})
        import serve_review
        helper = TestPriorityModel()
        store, tid = helper._task("关于股东减持的公告", days_ago=10)
        lvl, why = serve_review.event_priority(store, tid)
        self.assertEqual(lvl, 2)                                   # 主模型（词表法）定级
        self.assertIn("对照：打分法判 P4", why)                    # 对照模型附注

    def test_guardrail_mixed_is_and(self):
        mc.save_group("guardrail", {"model": ["relative", "tiered"]})
        # 两模型都通过才算过：505 在 relative(±5) 与 tiered(±10) 下均过
        self.assertEqual(_validate_numbers("营收 505 亿元", [500.0]), [])
        # 508：relative 不过（8>5）→ AND 语义下违规
        self.assertEqual(_validate_numbers("营收 508 亿元", [500.0]), ["508.0"])
        # 5.04：tiered 不过（小数字减半 ±0.025）→ 违规
        self.assertEqual(_validate_numbers("增长 5.04%", [5.0]), ["5.04"])


class TestGuardrailModel(_ConfigCase):
    def test_default_relative(self):
        self.assertEqual(mc.cfg("guardrail.model"), ["relative"])
        # 证据 500，容差 1% → 允许 ±5；505 通过、506 不通过
        self.assertEqual(_validate_numbers("营收 505 亿元", [500.0]), [])
        self.assertEqual(_validate_numbers("营收 506 亿元", [500.0]), ["506.0"])

    def test_tiered_large_looser(self):
        mc.save_group("guardrail", {"model": "tiered"})
        # ≥100 容差加倍：±10 → 508 通过（relative 下不通过）
        self.assertEqual(_validate_numbers("营收 508 亿元", [500.0]), [])

    def test_tiered_small_stricter(self):
        mc.save_group("guardrail", {"model": "tiered"})
        # <10 容差减半：证据 5.0 → 允许 ±0.025（relative 下 ±0.05）
        self.assertEqual(_validate_numbers("增长 5.04%", [5.0]), ["5.04"])
        self.assertEqual(_validate_numbers("增长 5.02%", [5.0]), [])


if __name__ == "__main__":
    unittest.main()
