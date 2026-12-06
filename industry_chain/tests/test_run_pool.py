"""自选池 Phase 2：管线 seed 开关 / 池注册幂等 / 池公司抽取命中。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "src"))  # aml 包（llm）
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

from aml.llm import MockLLM
from icg import user_pool
from icg.pipeline import DailyPipeline


class _PoolCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(
            user_pool, "POOL", Path(self._tmp.name) / "user_pool.json")
        self._patch.start()
        user_pool.add_ticker("000725", "京东方A")

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()


class TestPoolPipeline(_PoolCase):
    def test_seed_false_skips_ai_chain(self):
        pipe = DailyPipeline(store_path=None, seed=False)  # 内存库（免 Windows 文件锁）
        self.assertEqual(pipe.store.search("Company"), [])
        pipe2 = DailyPipeline(store_path=None, seed=True)  # 默认装 AI 链种子
        self.assertTrue(pipe2.store.search("Company"))

    def test_register_into_store_idempotent(self):
        pipe = DailyPipeline(store_path=None, seed=False)
        self.assertEqual(user_pool.register_into_store(pipe.store), 1)
        self.assertEqual(user_pool.register_into_store(pipe.store), 0)  # 幂等
        co = pipe.store.get("U000725")
        self.assertEqual(co.properties["name"], "京东方A")

    def test_pool_company_mentioned_and_linked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ev_dir = root / "events"
            (ev_dir / "pending").mkdir(parents=True)
            (ev_dir / "pending" / "20261110-999999.md").write_text(
                "# 京东方A：关于投资建设第6代柔性显示产线的公告\n\n"
                "2026-11-10，京东方A（000725）发布《京东方A：关于投资建设第6代柔性显示产线的公告》，"
                "项目总投资 120 亿元。\n"
                "巨潮公告ID: 999999；附件: http://static.cninfo.com.cn/x.PDF\n",
                encoding="utf-8")
            pipe = DailyPipeline(store_path=None, seed=False, llm=MockLLM())
            user_pool.register_into_store(pipe.store)
            created = pipe.ingest_events(ev_dir)
            self.assertEqual(len(created), 1)
            ev = pipe.store.get(created[0])
            self.assertIn("京东方A", ev.properties["title"])
            linked = [c.instance_id for c in pipe.store.get_linked(created[0], "event_mentions")]
            self.assertIn("U000725", linked)  # 池公司在抽取映射合并后可命中


if __name__ == "__main__":
    unittest.main()
