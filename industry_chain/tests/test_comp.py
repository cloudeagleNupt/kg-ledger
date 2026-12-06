"""产业链对照表（COMP）：角色派生正确性 + 页面渲染。"""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

import serve_portal as sp


class TestComp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = sp._comp_page("999806")

    def test_roles_derived(self):
        p = self.page
        self.assertIn("上游供应商", p)      # 双星新材（supplies_to 示例新材）
        self.assertIn("下游客户", p)        # 风华/三环/立讯（示例新材 supplies_to）
        self.assertIn("竞争对手", p)        # 洁美/激智/永冠（competes_with）
        self.assertIn("同品类", p)          # 德冠（同产 OCA）
        self.assertIn("锚点", p)

    def test_all_chain_companies_present(self):
        for name in ("双星新材", "风华高科", "三环集团", "立讯精密",
                     "洁美科技", "激智科技", "永冠新材", "示例新材"):
            self.assertIn(name, self.page, name)

    def test_metrics_columns(self):
        for kw in ("主力 5 日", "台账命中率", "最新图谱事件", "PE(TTM)"):
            self.assertIn(kw, self.page)


if __name__ == "__main__":
    unittest.main()
