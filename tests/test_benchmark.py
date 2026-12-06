import unittest

import _bootstrap  # noqa: F401

from aml.agent import AMLAgent
from aml.benchmark import LABELS, confusion_matrix, load_benchmark_dataset, parse_verdict, run_benchmark
from aml.llm import MockLLM
from aml.rules import ALL_RULES


class TestBenchmarkDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.labels = load_benchmark_dataset(cls.agent.store)
        cls.hits = [h for rule in ALL_RULES for h in rule.evaluate(cls.agent.store)]

    def test_labels(self):
        self.assertEqual(len(self.labels), 24)
        self.assertEqual(sum(self.labels.values()), 10)

    def test_rules_confusion_exact(self):
        pred = {a for h in self.hits for a in h.accounts_involved() if a in self.labels}
        m = confusion_matrix(self.labels, pred)
        self.assertEqual((m["tp"], m["fp"], m["fn"], m["tn"]), (9, 0, 1, 14))
        self.assertEqual(m["precision"], 1.0)
        self.assertEqual(m["recall"], 0.9)

    def test_only_m5001_missed(self):
        pred = {a for h in self.hits for a in h.accounts_involved() if a in self.labels}
        missed = {a for a, ill in self.labels.items() if ill and a not in pred}
        self.assertEqual(missed, {"M5001"})

    def test_r5_detects_cycle_ring(self):
        r5 = [h for h in self.hits if h.rule_id == "R5"]
        self.assertEqual(sorted(h.subject_id for h in r5), ["M4001", "M4002", "M4003"])
        ev = r5[0].evidence
        self.assertEqual(ev["txn_ids"], ["TM30", "TM31", "TM32"])
        self.assertTrue(all(d >= 0.7 for d in ev["decay_ratios"]))

    def test_no_false_positives_on_traps(self):
        """Large legit flows and family fan-in must NOT be flagged."""
        pred = {a for h in self.hits for a in h.accounts_involved()}
        for trap in ("B1001", "B1002", "B1005", "B2002", "B2007", "B3001"):
            self.assertNotIn(trap, pred)


class TestParseVerdict(unittest.TestCase):
    def test_positive(self):
        self.assertTrue(parse_verdict("可疑。该账户存在大额交易，建议上报。"))
        self.assertTrue(parse_verdict("高度可疑，涉嫌跨境洗钱，建议立即冻结。"))

    def test_negative(self):
        self.assertFalse(parse_verdict("正常。未发现明显异常。"))
        self.assertFalse(parse_verdict("无法判断，信息不足。"))

    def test_conclusion_first_wins(self):
        self.assertTrue(parse_verdict("可疑。虽然部分交易正常，但整体模式异常。"))
        self.assertFalse(parse_verdict("正常。没有可疑迹象。"))

    def test_unknown(self):
        self.assertIsNone(parse_verdict("今天天气不错。"))


class TestBenchmarkRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_benchmark(llm=MockLLM(), write_json=False)

    def test_rules_beat_mock_llm(self):
        r, l = self.result["rules"], self.result["llm"]
        self.assertGreater(r["f1"], l["f1"])
        self.assertGreater(r["recall"], l["recall"])
        self.assertGreater(r["precision"], l["precision"])

    def test_result_structure(self):
        for key in ("llm_backend", "accounts", "illicit", "rules", "llm",
                    "rules_flagged", "llm_flagged", "missed_by_rules", "rule_hits",
                    "traditional", "traditional_flagged", "kpi", "evidence_completeness"):
            self.assertIn(key, self.result)
        self.assertEqual(self.result["accounts"], len(LABELS))

    def test_traditional_baseline_is_blind_to_structure(self):
        """传统大额阈值基线：命中 0 个洗钱账户（结构性漏报）且误报正常大额往来。"""
        m = self.result["traditional"]
        self.assertEqual((m["tp"], m["fn"]), (0, 10))
        self.assertEqual(m["fp"], 2)  # B1002（供应链大额付款）、B2002（家庭购房）
        self.assertEqual(sorted(self.result["traditional_flagged"]), ["B1002", "B2002"])

    def test_enterprise_kpis(self):
        kpi = self.result["kpi"]
        self.assertEqual(kpi["traditional"]["alerts"], 2)
        self.assertEqual(kpi["ours"]["alerts"], 9)
        self.assertEqual(kpi["ours"]["fp_review_hours"], 0.0)
        self.assertGreater(kpi["llm"]["fp_review_hours"], kpi["ours"]["fp_review_hours"])
        self.assertEqual(self.result["evidence_completeness"]["ours"], 1.0)


if __name__ == "__main__":
    unittest.main()
