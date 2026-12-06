"""模型配置中心：默认值完整性 + 保存/重置往返 + 覆盖层与代码默认值隔离。

注意：测试直接操作真实 data/model_config.json，setUp 备份、tearDown 原样还原，
保证测试后配置层与测试前一致（不污染每日流水线行为）。
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from icg import model_config as mc


class TestDefaultsComplete(unittest.TestCase):
    """四组齐全、每组有实际参数、组标签存在。"""

    def test_four_groups_present(self):
        for g in ("valuation", "flow", "priority", "guardrail"):
            self.assertIn(g, mc.DEFAULTS)
            keys = [k for k in mc.DEFAULTS[g] if not k.startswith("_")]
            self.assertTrue(keys, f"{g} 组为空")
            self.assertTrue(mc.label(g))

    def test_defaults_match_legacy_hardcode(self):
        # 与迁移前硬编码一字不差（抽样核心值，防默认值漂移）
        self.assertEqual(mc.cfg("valuation.pe_high"), 80)
        self.assertEqual(mc.cfg("valuation.pe_mid"), 30)
        self.assertEqual(mc.cfg("valuation.float_ratio_pressure"), 0.6)
        self.assertEqual(mc.cfg("flow.big_day_wan"), 2000)
        self.assertEqual(mc.cfg("flow.min_pairs"), 10)
        self.assertEqual(mc.cfg("priority.days_urgent"), 3)
        self.assertIn("减持", mc.cfg("priority.urgent_words"))
        self.assertEqual(mc.cfg("guardrail.tolerance_pct"), 1.0)
        self.assertEqual(mc.cfg("guardrail.pp_floor"), 0.02)

    def test_wordlist_splits_comma(self):
        words = mc.cfg("priority.urgent_words")
        self.assertIsInstance(words, list)
        self.assertIn("质押", words)


class TestSaveReset(unittest.TestCase):
    """保存→读取一致；重置→恢复默认；未登记键不落盘。"""

    def setUp(self):
        self.backup = mc._PATH.read_text(encoding="utf-8") if mc._PATH.is_file() else None

    def tearDown(self):
        if self.backup is None:
            mc._PATH.unlink(missing_ok=True)
        else:
            mc._PATH.write_text(self.backup, encoding="utf-8")
        mc._cache = None

    def test_save_then_cfg_reads_override(self):
        mc.save_group("valuation", {"pe_high": 90})
        self.assertEqual(mc.cfg("valuation.pe_high"), 90)
        # 其他组不受影响
        self.assertEqual(mc.cfg("flow.big_day_wan"), 2000)

    def test_save_ignores_unregistered_keys(self):
        mc.save_group("valuation", {"pe_high": 88, "nope": 1})
        data = json.loads(mc._PATH.read_text(encoding="utf-8"))
        self.assertNotIn("nope", data["valuation"])
        self.assertEqual(data["valuation"]["pe_high"], 88)

    def test_reset_restores_default(self):
        mc.save_group("flow", {"big_day_wan": 3000})
        self.assertEqual(mc.cfg("flow.big_day_wan"), 3000)
        mc.reset_group("flow")
        self.assertEqual(mc.cfg("flow.big_day_wan"), 2000)

    def test_current_marks_modified(self):
        mc.save_group("guardrail", {"tolerance_pct": 2.0})
        marks = {k: m for k, _, m in mc.current("guardrail")}
        self.assertTrue(marks["tolerance_pct"])
        self.assertFalse(marks["pp_floor"])
        mc.reset_group("guardrail")
        marks = {k: m for k, _, m in mc.current("guardrail")}
        self.assertFalse(any(marks.values()))


if __name__ == "__main__":
    unittest.main()
