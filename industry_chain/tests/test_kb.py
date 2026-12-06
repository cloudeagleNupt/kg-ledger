import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401

from aml.llm import MockLLM
from icg.kb_loader import KeywordRulesFromKb, kb_anchor_id, load_kb_graph
from icg.pipeline import DailyPipeline

KB = Path(__file__).resolve().parents[1] / "kb_anchor"

_BOPET = """# 示例新材：关于投资建设年产10.3万吨高端功能性BOPET基膜扩产项目的公告
2026年9月24日，示例新材发布《关于投资建设年产10.3万吨高端功能性BOPET基膜扩产项目的公告》。
"""


class TestKbLoading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipe = DailyPipeline(kb_dir=KB, llm=MockLLM())
        cls.store = cls.pipe.store

    def test_anchor(self):
        self.assertEqual(kb_anchor_id(KB), "S999806")

    def test_graph_loaded(self):
        s = self.store
        self.assertTrue(s.get("S999806"))
        self.assertTrue(s.get("C-BOPET"))
        self.assertIn("C-RELEASE", [c.instance_id for c in s.get_linked("S999806", "produces")])
        self.assertIn("S000636", [c.instance_id for c in s.get_linked("S999806", "supplies_to")])
        self.assertIn("C-SERVER", [c.instance_id for c in s.get_linked("C-MLCC", "upstream_of")])

    def test_kb_rules_fire(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "bopet.md").write_text(_BOPET, encoding="utf-8")
            r = self.pipe.run(d)
        kb_hits = [h for h in r.hits if h.rule_id.startswith("KB-")]
        self.assertTrue(kb_hits, "KB 规则未触发")
        r01 = [h for h in kb_hits if h.rule_id == "KB-R01"]
        subjects = {h.subject_id for h in r01}
        self.assertIn("S999806", subjects)          # 锚点自身
        self.assertIn("S002585", subjects)          # 供应商双星新材被传导
        # 判断引用了 KB 规则
        pred_rules = set()
        for pid in r.predictions:
            pred_rules.update(self.store.get(pid).properties["rule_ids"].split(","))
        self.assertIn("KB-R01", pred_rules)


class TestSourceLinks(unittest.TestCase):
    """出处链接：抽取捕获巨潮原文链接 → 文案尾部附出处。"""

    _TEXT = """# 示例新材：关于投资建设年产10.3万吨高端功能性BOPET基膜扩产项目的公告
2026年9月24日，示例新材发布扩产公告。
巨潮公告ID: 1225580146；附件: http://static.cninfo.com.cn/finalpage/2026-09-24/1225580146.PDF
"""

    def test_extract_captures_source_url(self):
        from icg.ingest import mock_extract
        ex = mock_extract("t.md", self._TEXT)
        self.assertEqual(ex.source_url,
                         "http://static.cninfo.com.cn/finalpage/2026-09-24/1225580146.PDF")

    def test_media_article_have_sources_section(self):
        import tempfile
        from icg.report import generate_article, generate_media
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "ev.md").write_text(self._TEXT, encoding="utf-8")
            pipe = DailyPipeline(kb_dir=KB, llm=MockLLM())
            r = pipe.run(d)
            media = generate_media(r, d / "m.md", anchor_id="S999806")
            article = generate_article(r, d / "a.md", anchor_id="S999806")
            for f in (media, article):
                text = f.read_text(encoding="utf-8")
                self.assertIn("参考出处", text)
                self.assertIn("1225580146.PDF", text)

    def test_article_html_has_clickable_sources(self):
        import tempfile
        from icg.report import generate_article_html
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "ev.md").write_text(self._TEXT, encoding="utf-8")
            pipe = DailyPipeline(kb_dir=KB, llm=MockLLM())
            r = pipe.run(d)
            f = generate_article_html(r, d / "a.html", anchor_id="S999806")
            text = f.read_text(encoding="utf-8")
            self.assertIn("参考出处", text)
            self.assertIn("1225580146.PDF", text)
            self.assertIn('<a href="http://static.cninfo.com.cn/finalpage/'
                          '2026-09-24/1225580146.PDF"', text)
            # 公开版纪律：无利好/利空字样
            self.assertNotIn("利好", text)
            self.assertNotIn("利空", text)
            # 公开版纪律：无系统技术术语
            for jargon in ("图谱传导路径", "命中规则", "直接命中", "留痕"):
                self.assertNotIn(jargon, text)

    def test_checklist_items_listed(self):
        """观察清单区块应列出每条待观察明细（不只是计数）。"""
        import tempfile
        from icg.report import generate_article_html
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "ev.md").write_text(self._TEXT, encoding="utf-8")
            pipe = DailyPipeline(kb_dir=KB, llm=MockLLM())
            r = pipe.run(d)
            f = generate_article_html(r, d / "a.html", anchor_id="S999806",
                                      checklist_path=KB / "observations" / "2026Q4_checklist.md")
            text = f.read_text(encoding="utf-8")
            self.assertIn("观察清单核验进度", text)
            self.assertIn("股东质押", text)   # 清单第 4 条（#1/#2 已证实后仍在待观察列表）
            self.assertNotIn("扩产项目推进", text)  # 第 1 条已证实，不再出现于待观察列表
            self.assertIn("共跃星辰项目进度", text)  # 清单第 7 条
            self.assertIn("证实信号", text)
            self.assertIn("已证实 3 项", text)
            self.assertIn("已证伪 1 项", text)

    def test_public_copies_plain_language(self):
        """markdown 版文案与简报同样不得出现系统技术术语。"""
        import tempfile
        from icg.report import generate_article, generate_media
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "ev.md").write_text(self._TEXT, encoding="utf-8")
            pipe = DailyPipeline(kb_dir=KB, llm=MockLLM())
            r = pipe.run(d)
            for f in (generate_article(r, d / "a.md", anchor_id="S999806"),
                      generate_media(r, d / "m.md", anchor_id="S999806")):
                text = f.read_text(encoding="utf-8")
                for jargon in ("图谱传导路径", "命中规则", "直接命中", "传导链条："):
                    self.assertNotIn(jargon, text, msg=f"{f.name} 含技术术语 {jargon}")


if __name__ == "__main__":
    unittest.main()
