import unittest

import _bootstrap  # noqa: F401

from aml.agent import AMLAgent
from aml.audit_chain import HashChainedAuditLog
from aml.llm import MockLLM


class TestAuditChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.result = cls.agent.run()
        cls.audit = cls.result.audit

    def test_chain_built_over_all_entries(self):
        self.assertIsInstance(self.audit, HashChainedAuditLog)
        entries = self.audit.entries_in_order()
        self.assertEqual(len(entries), 21)
        seqs = [self.audit.chain_of(e.entry_id)[0] for e in entries]
        self.assertEqual(seqs, list(range(1, 22)))
        # 前向链衔接：第 i 条的 prev = 第 i-1 条的 checksum
        for i in range(1, len(entries)):
            _s, prev, _c = self.audit.chain_of(entries[i].entry_id)
            _ps, _pp, pchk = self.audit.chain_of(entries[i - 1].entry_id)
            self.assertEqual(prev, pchk)

    def test_fresh_chain_verifies(self):
        ok, n = self.audit.verify_chain()
        self.assertTrue(ok)
        self.assertEqual(n, 21)

    def test_content_tampering_detected(self):
        ok_before, _ = self.audit.verify_chain()
        self.assertTrue(ok_before)
        # 选一个带 rule_ids 的条目（FlagAccount/FileSAR），避免键有无导致的恢复污染
        victim = next(e for e in self.audit.entries_in_order() if "rule_ids" in e.parameters)
        victim_seq = self.audit.chain_of(victim.entry_id)[0]
        original = victim.parameters["rule_ids"]
        victim.parameters["rule_ids"] = "RX-TAMPERED"
        ok, bad_seq = self.audit.verify_chain()
        self.assertFalse(ok)
        self.assertEqual(bad_seq, victim_seq)
        victim.parameters["rule_ids"] = original  # restore
        ok_after, _ = self.audit.verify_chain()
        self.assertTrue(ok_after)

    def test_link_tampering_detected(self):
        # 人为改写某条目的 prev_checksum（模拟剪接/重排）
        e = self.audit.entries_in_order()[10]
        seq, prev, chk = self.audit.chain_of(e.entry_id)
        self.audit._chain[e.entry_id] = (seq, "deadbeef" * 8, chk)
        ok, bad_seq = self.audit.verify_chain()
        self.assertFalse(ok)
        self.assertEqual(bad_seq, 11)
        self.audit._chain[e.entry_id] = (seq, prev, chk)  # restore

    def test_export_chain_json(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/chain.json"
            self.audit.export_chain_json(path)
            records = json.loads(open(path, encoding="utf-8").read())
        self.assertEqual(len(records), 21)
        self.assertIn("checksum", records[0])
        self.assertIn("prev_checksum", records[0])
        self.assertEqual(records[0]["seq"], 1)


if __name__ == "__main__":
    unittest.main()
