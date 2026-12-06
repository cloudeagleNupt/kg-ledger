import unittest

import _bootstrap  # noqa: F401

from aml.ontology_def import build_ontology


class TestOntologyDef(unittest.TestCase):
    def test_ontology_valid(self):
        o = build_ontology()
        self.assertEqual(o.validate_ontology(), [])

    def test_type_counts(self):
        o = build_ontology()
        self.assertEqual(len(o.object_types), 8)
        self.assertEqual(len(o.link_types), 12)
        self.assertEqual(len(o.action_types), 4)
        for tid in ("Person", "Company", "Customer", "Account", "Transaction", "Address", "Device", "SARReport"):
            self.assertIn(tid, o.object_types)

    def test_file_sar_requires_rule_ids(self):
        o = build_ontology()
        at = o.action_types["FileSAR"]
        params = {
            "report_id": "SAR-T",
            "account_id": "A1",
            "status": "open",
            "created_by": "t",
            "created_at": "2026-01-14T09:00:00",
        }
        self.assertFalse(at.validate({**params, "rule_ids": "  "}).valid)
        self.assertTrue(at.validate({**params, "rule_ids": "R2"}).valid)

    def test_file_sar_requires_analyst_role(self):
        o = build_ontology()
        self.assertIn("aml_analyst", o.action_types["FileSAR"].required_roles)


if __name__ == "__main__":
    unittest.main()
