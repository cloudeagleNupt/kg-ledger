"""大额概率分析图表：三个 SVG 渲染函数的结构断言（纯渲染，不联网）。"""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))

import serve_portal as sp


def _hist(n: int) -> list:
    out = []
    for i in range(n):
        prob = 0.3 + (i % 5) * 0.1
        out.append({"date": f"2026-10-{i+1:02d}", "target_date": f"2026-10-{i+2:02d}",
                    "direction": 1, "votes": {}, "weights": {}, "score": 0.5,
                    "actual": 3000.0 if i % 3 else 500.0, "hit": True,
                    "big": {"prob": prob, "base": 0.3, "big_wan": 2000},
                    "big_actual": i % 3 == 0})
    return out


class TestBigprobCharts(unittest.TestCase):
    def test_conds_chart(self):
        conds = [{"label": "连续流入≥2日", "active": True, "n": 24, "freq": 62, "est": 60},
                 {"label": "5 日动量为正", "active": False, "n": 36, "freq": 69, "est": 66},
                 {"label": "无样本条件", "active": False, "n": 0}]
        svg = sp._svg_bigprob_conds(conds, 0.6)
        self.assertIn("<svg", svg)
        self.assertEqual(svg.count("<rect"), 2)          # 无样本条件不出条
        self.assertIn("基准 60%", svg)                   # 基准虚线标注
        self.assertIn("62%/24天", svg)

    def test_track_chart(self):
        svg = sp._svg_bigprob_track(_hist(20))
        self.assertIn("<svg", svg)
        self.assertEqual(svg.count("<rect"), 20)         # 每日一列
        self.assertIn("<polyline", svg)                  # 概率折线
        self.assertIn("近 20 天", svg)
        self.assertEqual(sp._svg_bigprob_track(_hist(3)), "")   # 样本太少不出图

    def test_calibration_chart(self):
        buckets = {"0–30%": {"n": 8, "avg_p": 22, "occ_pct": 25},
                   "30–60%": {"n": 12, "avg_p": 53, "occ_pct": 58},
                   "60–100%": {"n": 20, "avg_p": 64, "occ_pct": 60}}
        svg = sp._svg_bigprob_calibration(buckets)
        self.assertIn("<svg", svg)
        self.assertEqual(svg.count("<circle"), 3)        # 每桶一点
        self.assertIn("理想校准线", svg)
        self.assertIn("20天", svg)                        # 样本标注
        self.assertEqual(sp._svg_bigprob_calibration({"a": {"n": 1, "avg_p": 1, "occ_pct": 1}}), "")


if __name__ == "__main__":
    unittest.main()
