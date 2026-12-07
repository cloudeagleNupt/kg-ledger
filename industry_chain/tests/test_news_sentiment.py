"""新闻舆情信号：关键词打分确定性 / 逐日聚合 / enrich 合并 / 影子信号投票。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

from icg import news_sentiment as ns


class TestNewsSentiment(unittest.TestCase):
    def test_score_title_deterministic(self):
        self.assertEqual(ns.score_title("斯迪克：关于控股股东增持股份的公告"), 1)
        self.assertEqual(ns.score_title("关于股东减持及质押风险的提示公告"), -2)
        self.assertEqual(ns.score_title("无关内容"), 0)
        self.assertGreater(ns.score_title("扩产项目获批，机构调研超预期"), 0)

    def test_daily_aggregate(self):
        news = [{"date": "2026-12-01", "title": "增持", "score": 1},
                {"date": "2026-12-01", "title": "减持", "score": -1},
                {"date": "2026-12-02", "title": "扩产", "score": 1}]
        agg = ns.daily_sentiment(news)
        self.assertEqual(agg, {"2026-12-01": 0, "2026-12-02": 1})

    def test_refresh_writes_json(self):
        import pandas as pd
        df = pd.DataFrame({"新闻标题": ["机构调研扩产获批"], "发布时间": ["2026-12-05 10:00"]})
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "news.json"
            agg = ns.refresh("300806", out, fn=lambda stock: df)
            self.assertEqual(agg, {"2026-12-05": 3})  # 调研+扩产+获批
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["300806"], agg)

    def test_enrich_and_vote(self):
        flows = [{"date": "2026-12-01", "r0_wan": 100}, {"date": "2026-12-02", "r0_wan": -50}]
        n = ns.enrich_flows(flows, {"2026-12-02": -2})
        self.assertEqual(n, 1)
        self.assertEqual(ns.vote_from_flows(flows), -1)  # 最后一天负分 → 流出
        self.assertEqual(ns.vote_from_flows(flows[:1]), 0)  # 无舆情数据 → 弃权

    def test_experience_signal_registered(self):
        from icg.experience import _SIGNAL_FNS
        fn = _SIGNAL_FNS["news_sentiment"]
        self.assertEqual(fn([{"date": "2026-12-05", "news_score": 2}]), 1)
        self.assertEqual(fn([{"date": "2026-12-05"}]), 0)


if __name__ == "__main__":
    unittest.main()
