"""规则全景聚合器：六类规则来源完整性 + 页面渲染。"""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

import serve_portal as sp
from icg.rule_registry import collect_rules


class TestCollectRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cats = dict(collect_rules())

    def test_six_categories(self):
        self.assertEqual(len(self.cats), 6)
        self.assertTrue(all(len(v) > 0 for v in self.cats.values()))

    def test_conduction_r1_to_r6(self):
        ids = [r["id"] for r in self.cats["传导规则（事件→判断，引擎内置）"]]
        self.assertEqual(ids, ["R1", "R2", "R3", "R4", "R5", "R6"])

    def test_kb_rules_data_driven(self):
        rules = self.cats["锚点业务规则（数据化维护）"]
        self.assertTrue(any(r["id"].startswith("KB-") for r in rules))
        self.assertTrue(all(r["source"].endswith("rules.json") for r in rules))

    def test_schema_guardrail_present(self):
        rules = self.cats["Schema 校验规则（写入侧硬约束）"]
        self.assertTrue(any("无依据判断" in r["name"] for r in rules))

    def test_flow_signals_include_experience(self):
        rules = self.cats["资金流信号（自学习权重 + 经验状态机）"]
        ids = [r["id"] for r in rules]
        for k in ("streak", "revert", "mom5", "range"):
            self.assertIn(k, ids)
        self.assertTrue(any(r["id"] == "E1" and "晋升" in r["status"] for r in rules))
        self.assertTrue(any(r["id"] == "E2" and "淘汰" in r["status"] for r in rules))

    def test_wordlist_counts(self):
        rules = self.cats["四象限分级词表（/models 可调）"]
        urgent = next(r for r in rules if r["id"] == "urgent_words")
        self.assertIn("9 词", urgent["name"])


class TestRulesPage(unittest.TestCase):
    def test_page_renders_all_categories(self):
        page = sp._rules_page()
        for kw in ("规则全景", "传导规则", "锚点业务规则", "Schema 校验规则",
                   "四象限分级词表", "资金流信号", "即时告警规则",
                   "R1", "KB-R01", "prediction_requires_rule", "E1"):
            self.assertIn(kw, page, kw)


if __name__ == "__main__":
    unittest.main()
