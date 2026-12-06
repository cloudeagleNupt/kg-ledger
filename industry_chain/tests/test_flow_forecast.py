"""资金流向预测·自学习跟踪：信号投票 / 权重学习 / 弃权机制 / 台账幂等 / 前推重放。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg import experience
from icg.flow_forecast import (SIGNALS, backfill, forecast_next, load_ledger,
                               track_stats, update_ledger)

# 测试与生产注册表隔离：经验规则的晋升/淘汰不应改变本测试文件的基础行为断言
_TMP = tempfile.TemporaryDirectory()
_PATCH = mock.patch.object(experience, "REGISTRY", Path(_TMP.name) / "experience_rules.json")


def setUpModule():
    _PATCH.start()


def tearDownModule():
    _PATCH.stop()
    _TMP.cleanup()


def _flows(r0s: list[float]) -> list[dict]:
    return [{"date": f"2026-10-{i+1:02d}", "r0_wan": v, "pct": 0.0,
             "turnover_pct": 5.0, "net_wan": 0.0, "amount_yi": 10.0}
            for i, v in enumerate(r0s)]


class TestSignals(unittest.TestCase):
    def test_streak(self):
        sig = dict((k, fn) for k, _, fn in SIGNALS)
        self.assertEqual(sig["streak"](_flows([100, 100, 100])), 1)
        self.assertEqual(sig["streak"](_flows([-100, -100])), -1)
        self.assertEqual(sig["streak"](_flows([100, -100])), 0)

    def test_revert(self):
        sig = dict((k, fn) for k, _, fn in SIGNALS)
        # 今日处历史最高分位 → 赌回落流出
        self.assertEqual(sig["revert"](_flows([100, 100, 100, 100, 900])), -1)
        # 今日处历史最低分位 → 赌回流
        self.assertEqual(sig["revert"](_flows([100, 100, 100, 100, -900])), 1)

    def test_mom5_and_range(self):
        sig = dict((k, fn) for k, _, fn in SIGNALS)
        self.assertEqual(sig["mom5"](_flows([100] * 6)), 1)
        self.assertEqual(sig["mom5"](_flows([-100] * 6)), -1)
        self.assertEqual(sig["range"](_flows([100, 3000])), -1)   # 大额流入赌次日派发
        self.assertEqual(sig["range"](_flows([100, -3000])), 1)   # 大额流出赌次日低吸
        self.assertEqual(sig["range"](_flows([100, 500])), 0)


class TestLearning(unittest.TestCase):
    def test_abstain_in_learning_period(self):
        # 空台账：全部信号学习期权重 0.25，综合得分 0.25 < 弃权线 0.3 → 弃权
        fc = forecast_next(_flows([100, 100, 100, 100, 100, 100]), [])
        self.assertEqual(fc["direction"], 0)
        self.assertTrue(all(w == 0.25 for w in fc["weights"].values()))

    def test_backfill_learns_and_abstains_honestly(self):
        # 恒定流入：streak/mom5 永远命中（权重→1），revert 永远错（权重→0）
        with tempfile.TemporaryDirectory() as td:
            ent = backfill(Path(td) / "f.json", "T", _flows([500.0] * 30))
        st = track_stats(ent["history"])
        self.assertGreaterEqual(st["abstained"], 1)          # 学习期有弃权
        self.assertEqual(st["hit_pct"], 100.0)               # 学习后出具的全中
        self.assertEqual(st["signals"]["revert"]["hit_pct"], 0.0)   # 如实记录坏信号
        self.assertEqual(st["signals"]["streak"]["hit_pct"], 100.0)
        self.assertEqual(ent["pending"]["direction"], 1)     # 对真实次日出具偏流入
        self.assertEqual(ent["pending"]["weights"]["revert"], 0.0)  # 坏信号权重归零

    def test_update_ledger_settles_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "f.json"
            flows = _flows([500.0] * 12)
            backfill(path, "T", flows)
            # 新一个交易日：实际流出 → 上一预测（偏流入）记未命中，并出具新预测
            flows2 = flows + [{"date": "2026-10-13", "r0_wan": -800.0, "pct": 0.0,
                               "turnover_pct": 5.0, "net_wan": 0.0, "amount_yi": 10.0}]
            ent = update_ledger(path, "T", flows2)
            last = ent["history"][-1]
            self.assertEqual(last["target_date"], "2026-10-13")
            self.assertEqual(last["actual"], -800.0)
            self.assertFalse(last["hit"])                    # 预测流入、实际流出 → 未中
            self.assertEqual(ent["pending"]["date"], "2026-10-13")
            n_hist = len(ent["history"])
            # 同日重复跑：不重复结算、不重复出具（幂等）
            ent2 = update_ledger(path, "T", flows2)
            self.assertEqual(len(ent2["history"]), n_hist)
            self.assertEqual(ent2["pending"]["date"], "2026-10-13")

    def test_track_stats_empty(self):
        st = track_stats([])
        self.assertIsNone(st["hit_pct"])
        self.assertEqual(st["issued"], 0)


class TestBigInflowProb(unittest.TestCase):
    def test_prob_bounds_and_base(self):
        from icg.flow_forecast import big_inflow_prob
        # 30 天：每第 5 天大额流入（6/29≈21% 基准），今日普通 → 概率在 [2%,95%] 内
        r0s = [3000.0 if (i + 1) % 5 == 0 else 500.0 for i in range(30)]
        res = big_inflow_prob(_flows(r0s))
        self.assertIsNotNone(res["prob"])
        self.assertGreaterEqual(res["prob"], 0.02)
        self.assertLessEqual(res["prob"], 0.95)
        self.assertAlmostEqual(res["base"], 6 / 28, places=2)  # 样本对 t∈1..28，大额日全落其中
        self.assertEqual(res["big_wan"], 2000)

    def test_insufficient_history_abstains(self):
        from icg.flow_forecast import big_inflow_prob
        res = big_inflow_prob(_flows([500.0] * 10))  # 样本对 8 < 15
        self.assertIsNone(res["prob"])

    def test_active_condition_raises_prob(self):
        from icg.flow_forecast import big_inflow_prob
        # 大额流入总发生在连续流入≥2日之后 → 今日连续流入时概率应高于基准
        r0s = []
        for i in range(36):
            r0s.append(3000.0 if (i + 1) % 6 == 0 else 800.0)  # 每 6 天一次大额（前两天连流）
        res = big_inflow_prob(_flows(r0s))
        streak2 = next(c for c in res["conds"] if c["key"] == "streak2")
        self.assertTrue(streak2["active"])
        self.assertGreater(streak2["est"], res["base"] * 100)

    def test_vol_div_condition_lowers_prob(self):
        from icg.flow_forecast import big_inflow_prob
        # P14：天量分歧日（大额+换手≥8%）次日从不继续大额 → 该条件估计值应低于基准
        rows = []
        for i in range(40):
            big_day = (i + 1) % 5 == 0            # 每 5 天一个天量分歧日（索引 4,9,...,39）
            follows = i % 5 == 0 and i > 0        # 天量日次日（索引 5,10,...）小额流出
            rows.append({"date": f"2026-10-{i+1:02d}",
                         "r0_wan": 3000.0 if big_day else (100.0 if follows else 800.0),
                         "pct": 0.0, "turnover_pct": 10.0 if big_day else 5.0,
                         "net_wan": 0.0, "amount_yi": 10.0})
        res = big_inflow_prob(rows)
        vol_div = next(c for c in res["conds"] if c["key"] == "vol_div")
        self.assertTrue(vol_div["active"])                       # 末日即天量分歧日
        self.assertLess(vol_div["est"], res["base"] * 100)       # 次日大额频率低于基准
        self.assertAlmostEqual(res["prob"], vol_div["est"] / 100, places=2)  # 最特异条件覆盖混合估计

    def test_settlement_marks_big_actual(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "f.json"
            flows = _flows([500.0] * 30)  # 样本对 ≥15，大额概率才会出具
            backfill(path, "T", flows)
            flows2 = flows + [{"date": "2026-10-31", "r0_wan": 3500.0, "pct": 0.0,
                               "turnover_pct": 5.0, "net_wan": 0.0, "amount_yi": 10.0}]
            ent = update_ledger(path, "T", flows2)
            last = ent["history"][-1]
            self.assertIn("big", last)
            self.assertTrue(last["big_actual"])              # 3500 ≥ 2000 判大额
            st = track_stats(ent["history"])
            self.assertIn("big", st)
            self.assertIn("brier", st["big"])
            self.assertTrue(st["big"]["buckets"])


if __name__ == "__main__":
    unittest.main()
