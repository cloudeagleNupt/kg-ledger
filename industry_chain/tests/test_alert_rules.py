"""自定义告警线：注册校验 / 判定逻辑 / 池页渲染。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT.parent / "third_party" / "foundry-ontology-open"))

import serve_portal as sp
from icg import alert_rules


class TestAlertRules(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(
            alert_rules, "RULES", Path(self._tmp.name) / "alert_rules.json")
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_add_validate(self):
        ok, _ = alert_rules.add_rule("999806", "r0_wan", ">=", 2000)
        self.assertTrue(ok)
        ok2, _ = alert_rules.add_rule("abc", "r0_wan", ">=", 2000)
        self.assertFalse(ok2)
        ok3, _ = alert_rules.add_rule("999806", "bogus", ">=", 2000)
        self.assertFalse(ok3)

    def test_eval_hits(self):
        alert_rules.add_rule("999806", "r0_wan", ">=", 2000)     # 应命中
        alert_rules.add_rule("999806", "close", "<=", 30.0)      # 不命中
        alert_rules.add_rule("999806", "turnover_pct", ">=", 5.0)  # 应命中
        mf = {"999806": {"name": "示例新材", "flow": [
            {"date": "2026-11-27", "r0_wan": 35048.0, "close": 39.0,
             "turnover_pct": 6.5, "amount_yi": 13.0, "pct": 17.3}]}}
        trig = alert_rules.eval_rules(mf)
        self.assertEqual(len(trig), 2)
        self.assertEqual({t["rule"]["metric"] for t in trig}, {"r0_wan", "turnover_pct"})
        # 无数据的标的不炸
        alert_rules.add_rule("000725", "close", ">=", 100.0)
        self.assertEqual(len(alert_rules.eval_rules(mf)), 2)

    def test_pool_page_renders_alert_block(self):
        page = sp._pool_page()
        self.assertIn("自定义告警线", page)
        self.assertIn("/pool/alert_add", page)


if __name__ == "__main__":
    unittest.main()
