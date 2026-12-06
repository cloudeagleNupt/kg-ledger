"""图谱服务多库化 + 聚焦模式 + 门户标的联动：焦点解析/标的列表/页面渲染/覆盖映射。"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

import serve_kb
import serve_portal


def _mini_store(companies: list[tuple[str, str, str]]):
    """建一个只含 Company 节点的内存 ObjectStore：[(company_id, name, ticker)]。"""
    from foundry_ontology.engine.object_store import ObjectStore
    from icg.ontology_def import build_ontology
    st = ObjectStore(build_ontology(), db_path=":memory:")
    for cid, name, tk in companies:
        st.create("Company", {"company_id": cid, "name": name, "ticker": tk,
                              "exchange": "SZ", "sector": "测试", "listed": True},
                  created_by="test")
    return st


class TestFocusResolve(unittest.TestCase):
    def test_hit_and_fallback(self):
        st = _mini_store([("S999806", "示例新材", "999806"),
                          ("S000636", "风华高科", "000636")])
        self.assertEqual(serve_kb.resolve_focus(st, "anchor", "S000636"),
                         ("S000636", True))
        # 未覆盖标的 → 回落 anchor 默认焦点 S999806，covered=False
        self.assertEqual(serve_kb.resolve_focus(st, "anchor", "S999999"),
                         ("S999806", False))

    def test_icg_default_is_most_connected(self):
        st = _mini_store([("S600584", "长电科技", "600584")])
        fid, covered = serve_kb.resolve_focus(st, "icg", "S999999")
        self.assertEqual(fid, "S600584")   # 无默认焦点库 → 取连接数最多公司
        self.assertFalse(covered)

    def test_companies_sorted_by_name(self):
        st = _mini_store([("S2", "风华高科", "000636"),
                          ("S1", "示例新材", "999806")])
        self.assertEqual(serve_kb.companies_of(st),
                         [("S1", "示例新材"), ("S2", "风华高科")])


class TestRenderPage(unittest.TestCase):
    def test_page_has_selectors_focus_and_note(self):
        st = _mini_store([("S999806", "示例新材", "999806")])
        page = serve_kb.render_page(st, "anchor", "S999999", ["anchor", "icg"])
        self.assertIn("聚焦标的", page)
        self.assertIn("无节点", page)                       # 未覆盖说明
        self.assertIn('"S999806"', page.replace("'", '"'))  # 回落焦点注入
        self.assertIn("功能材料链（锚点库）", page)

    def test_page_covered_no_note(self):
        st = _mini_store([("S999806", "示例新材", "999806")])
        page = serve_kb.render_page(st, "anchor", "S999806", ["anchor"])
        self.assertNotIn("无节点", page)


class TestGraphCoverage(unittest.TestCase):
    def test_reads_both_stores_anchor_first(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            for dbname, cid, tk in (("anchor_store.db", "S999806", "999806"),
                                    ("icg_store.db", "S600584", "600584")):
                c = sqlite3.connect(root / "data" / dbname)
                c.execute("create table objects (instance_id text, object_type_id text, properties text)")
                c.execute("insert into objects values (?, 'Company', ?)",
                          (cid, json.dumps({"company_id": cid, "name": "测试",
                                            "ticker": tk}, ensure_ascii=False)))
                c.commit()
                c.close()
            cov = serve_portal._graph_coverage(root)
            self.assertEqual(cov["999806"][:2], ("anchor", "S999806"))
            self.assertEqual(cov["600584"][:2], ("icg", "S600584"))
            self.assertNotIn("000725", cov)


if __name__ == "__main__":
    unittest.main()
