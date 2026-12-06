"""已验证规律库页面：注册表完整性 + 页面渲染（实时复算不抛错）。"""
import json
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

import serve_portal as sp


class TestPatterns(unittest.TestCase):
    def test_registry_integrity(self):
        rules = json.loads((_ROOT / "data" / "patterns.json").read_text(encoding="utf-8"))
        self.assertTrue(rules)
        cats = {p["category"] for p in rules}
        self.assertTrue(cats <= {"validated", "structure", "shadow", "disproven"})
        for p in rules:
            self.assertTrue(p["id"] and p["name"] and p["statement"] and p["evidence"])

    def test_page_renders_all_categories(self):
        page = sp._patterns_page()
        for kw in ("已验证规律库", "已证实", "结构性发现", "影子验证中", "已证伪",
                   "状态切换律", "普跌日效应", "跟主力流向买卖"):
            self.assertIn(kw, page, kw)

    def test_page_has_live_stats(self):
        page = sp._patterns_page()
        self.assertIn("台账当前", page)       # live: ledger
        self.assertIn("当前状态", page)       # live: regime
        self.assertIn("实时复核", page)       # live: e4
        self.assertIn("实时回测", page)       # live: backtest


if __name__ == "__main__":
    unittest.main()
