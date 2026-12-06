import unittest

import _bootstrap  # noqa: F401

from aml.agent import AMLAgent
from aml.llm import MockLLM


class TestAgentPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.result = cls.agent.run()

    def test_extraction_creates_companies_and_addresses(self):
        s = self.result.store
        self.assertEqual(s.count("Company"), 7)
        co1 = s.get("CO1")
        self.assertEqual(co1.properties["registered_capital"], 100_000.0)
        self.assertEqual(self.result.extraction_errors, [])

    def test_verdicts(self):
        v = self.result.verdicts
        self.assertEqual(sorted(v), ["A1001", "A2001", "A2002", "A2003", "A8888"])
        self.assertEqual(v["A1001"].rule_ids, ["R2", "R4"])
        self.assertEqual(v["A2001"].rule_ids, ["R3"])

    def test_sars_created_with_audit(self):
        s = self.result.store
        sars = s.search("SARReport")
        self.assertEqual(len(sars), 5)
        for sar in sars:
            self.assertTrue(sar.properties["rule_ids"].strip())
            self.assertEqual(
                [a.instance_id for a in s.get_linked(sar.instance_id, "sar_targets_account")],
                [sar.properties["account_id"]],
            )
        # every successful FlagAccount / FileSAR execution is in the audit log
        # (negative tests below add intentionally-failed entries, so filter)
        entries = self.result.audit.query()
        ok = [e.action_type_id for e in entries if e.success]
        self.assertEqual(ok.count("FileSAR"), 5)
        self.assertEqual(ok.count("FlagAccount"), 5)
        # 流水线复核 5 份（test_review_sar_reject_path 会额外产生审计条目，按复核人过滤）
        pipeline_reviews = [
            e for e in entries
            if e.success and e.action_type_id == "ReviewSAR"
            and e.parameters.get("reviewer") == "senior_analyst"
        ]
        self.assertEqual(len(pipeline_reviews), 5)

    def test_sar_review_workflow(self):
        """告警→复核→关闭闭环：SAR 带复核结论且状态关闭。"""
        s = self.result.store
        for sar in s.search("SARReport"):
            self.assertEqual(sar.properties["review_decision"], "approve")
            self.assertEqual(sar.properties["reviewed_by"], "senior_analyst")
            self.assertEqual(sar.properties["status"], "closed")

    def test_review_sar_reject_path(self):
        r = self.agent.executor.execute(
            "ReviewSAR",
            {
                "instance_id": "SAR-A1001",
                "decision": "reject",
                "reviewer": "test_reviewer",
                "comment": "误报复核",
                "decided_at": "2026-01-14T10:00:00",
            },
            executed_by="test_reviewer",
            executed_by_roles=["aml_analyst"],
        )
        self.assertTrue(r.success)
        # reject 需要合法 decision 值；非法值应被 options 校验拒绝
        r2 = self.agent.executor.execute(
            "ReviewSAR",
            {
                "instance_id": "SAR-A1001",
                "decision": "maybe",
                "reviewer": "test_reviewer",
                "comment": "",
                "decided_at": "2026-01-14T10:00:00",
            },
            executed_by="test_reviewer",
            executed_by_roles=["aml_analyst"],
        )
        self.assertFalse(r2.success)

    def test_flagged_writeback(self):
        s = self.result.store
        self.assertTrue(s.get("A1001").properties["flagged"])
        self.assertEqual(s.get("A1001").properties["risk_level"], "high")
        self.assertTrue(s.get("T001").properties["flagged"])
        self.assertFalse(s.get("A8001").properties["flagged"])

    def test_llm_never_decides(self):
        """The pure-LLM column exists but verdicts come only from rules."""
        self.assertIn("A8001", self.result.llm_judgments)
        self.assertNotIn("A8001", self.result.verdicts)  # LLM false-positive ignored

    def test_file_sar_without_rules_rejected(self):
        r = self.agent.executor.execute(
            "FileSAR",
            {
                "report_id": "SAR-X",
                "account_id": "A6001",
                "rule_ids": "",
                "narrative": "LLM 说可疑",
                "status": "open",
                "created_by": "test",
                "created_at": "2026-01-14T09:00:00",
            },
            executed_by="test",
            executed_by_roles=["aml_analyst"],
        )
        self.assertFalse(r.success)
        self.assertIn("禁止无依据上报", ";".join(r.validation_errors))
        # failed executions are audited as well
        failed = [e for e in self.result.audit.query(action_type_id="FileSAR") if not e.success]
        self.assertEqual(len(failed), 1)

    def test_file_sar_role_enforced(self):
        r = self.agent.executor.execute(
            "FileSAR",
            {
                "report_id": "SAR-Y",
                "account_id": "A6001",
                "rule_ids": "R1",
                "narrative": "",
                "status": "open",
                "created_by": "test",
                "created_at": "2026-01-14T09:00:00",
            },
            executed_by="test",
            executed_by_roles=[],
        )
        self.assertFalse(r.success)


if __name__ == "__main__":
    unittest.main()
