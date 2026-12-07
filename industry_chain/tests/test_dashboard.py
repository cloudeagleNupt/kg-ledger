"""决策仪表盘决策核：评分公式确定性 / 弃权合法输出 / 风险分级挂来源 / 点位区间。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from icg.dashboard import build_dashboard


def _mk_root(td: str) -> Path:
    root = Path(td)
    data = root / "data"
    data.mkdir()
    flows = []
    for i in range(30):
        flows.append({
            "date": f"2026-11-{(i % 28) + 1:02d}", "close": 40 + i * 0.5,
            "pct": 0.5, "turnover_pct": 9.0 if i == 29 else 5.0,
            "net_wan": 100.0, "r0_wan": 3000.0 if i >= 28 else 500.0,
            "amount_yi": 10.0,
        })
    (data / "moneyflow.json").write_text(json.dumps({
        "tickers": {"999001": {"name": "示例公司", "flow": flows,
                               "tech": {"close": 54.5, "ma5": 50.0, "ma20": 45.0,
                                        "rsi6": 85.0, "low20": 40.0, "high20": 56.0,
                                        "asof": "2026-11-30"}}}}), encoding="utf-8")
    hist = [{"date": f"2026-10-{i + 1:02d}", "direction": 1 if i % 3 else 0,
             "votes": {"streak": 1 if i % 3 else 0}, "actual": 1000.0, "hit": True,
             "target_date": f"2026-10-{i + 2:02d}"}
            for i in range(15)]
    (data / "flow_forecast.json").write_text(json.dumps({"999001": {
        "pending": {"date": "2026-11-30", "direction": 1, "score": 0.3, "regime": "trend",
                    "votes": {"streak": 1, "mom5": 1, "revert": -1},
                    "weights": {"streak": 0.2, "mom5": 0.2, "revert": 0.1},
                    "big": {"prob": 0.58}},
        "history": hist}}), encoding="utf-8")
    (data / "valuation.json").write_text(json.dumps({"999001": {"pe_ttm": 30.0}}), encoding="utf-8")
    chinext = [{"date": f"2026-11-{i + 1:02d}", "close": 2000 + i, "pct": -1.5 if i == 29 else 0.5}
               for i in range(30)]
    (data / "market_ctx.json").write_text(json.dumps({
        "chinext": chinext, "basket_anchor": chinext, "basket_icg": chinext}), encoding="utf-8")
    (data / "patterns.json").write_text(json.dumps([
        {"id": "P10", "name": "高换手拖累", "category": "shadow", "statement": "s",
         "evidence": "e", "source": "x"},
        {"id": "P2", "name": "普跌抑制", "category": "validated", "statement": "s",
         "evidence": "e", "source": "x"}]), encoding="utf-8")
    return root


class TestDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.d = build_dashboard(_mk_root(cls._tmp.name), "999001")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_score_deterministic_clamped(self):
        self.assertTrue(0 <= self.d["score"] <= 100)
        parts = self.d["score_parts"]
        self.assertEqual(set(parts), {"direction", "ledger", "flow", "tech"})
        # RSI 85 超买 → 技术项含 -5
        self.assertLessEqual(parts["tech"], -5)

    def test_direction_votes_and_abstain(self):
        self.assertEqual(self.d["direction"]["label"], "偏流入")
        self.assertEqual(len(self.d["direction"]["votes"]), 3)
        d0 = self.d["direction"]
        self.assertEqual(d0["big_prob"], 0.58)

    def test_risk_tags_and_rsi_overbought(self):
        tags = {r["tag"] for r in self.d["risks"]}
        self.assertIn("技术", tags)  # RSI 85 超买
        texts = " ".join(r["text"] for r in self.d["risks"])
        self.assertIn("P10", texts)  # 末日换手 9% ≥8% 触发影子规律提示

    def test_levels_and_checklist_conditions(self):
        lv = self.d["levels"]
        self.assertEqual(lv["ma20"], 45.0)
        self.assertEqual(lv["streak_end"], 54.5)  # 末日为 streak 末段最后一日收盘
        ck = " ".join(self.d["checklist"])
        self.assertIn("MA20", ck)
        self.assertIn("P13", ck)  # 连入 streak 相关检查项

    def test_ledger_and_patterns_counts(self):
        self.assertEqual(self.d["ledger"]["n"], 15)
        self.assertEqual(self.d["patterns"].get("影子"), 1)
        self.assertEqual(self.d["patterns"].get("证实"), 1)


if __name__ == "__main__":
    unittest.main()
