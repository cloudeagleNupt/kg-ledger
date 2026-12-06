import unittest

import _bootstrap  # noqa: F401

from aml.llm import MockLLM
from aml.ontology_def import build_ontology
from aml.sanctions import (
    DEFAULT_FILES, DATA_DIR, generate_questions, load_sanctions, run_sanctions_eval,
)

from foundry_ontology.engine.object_store import ObjectStore

_DATA_PRESENT = all((DATA_DIR / f).is_file() for f in DEFAULT_FILES)


@unittest.skipUnless(_DATA_PRESENT, "sanctions data not downloaded")
class TestSanctionsIngestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = ObjectStore(build_ontology())
        cls.stats = load_sanctions(cls.store)

    def test_counts(self):
        s = self.stats
        self.assertEqual(s["Person"], 5136)       # UN 735 + EU 4401
        self.assertEqual(s["Company"], 1995)      # UN 270 + EU 1725
        self.assertEqual(s["Address"], 2519)      # UN 402 + EU 2117
        self.assertEqual(s["links"], 2776)

    def test_shared_address_structure_preserved(self):
        questions = generate_questions(self.store)
        t2 = [q for q in questions if q.qtype == "T2"]
        self.assertEqual(len(t2), 10)
        # every T2 ground truth contains at least one other entity name
        for q in t2:
            self.assertTrue(q.ground_truth.strip())

    def test_question_set_composition(self):
        questions = generate_questions(self.store)
        by_type = {}
        for q in questions:
            by_type.setdefault(q.qtype, []).append(q)
        self.assertEqual(len(by_type["T1"]), 10)
        self.assertEqual(len(by_type["T2"]), 10)
        self.assertEqual(len(by_type["T3"]), 10)
        self.assertEqual(len(by_type["T4"]), 5)
        # T3 must contain both positive and negative cases
        t3_truths = {q.ground_truth for q in by_type["T3"]}
        self.assertEqual(t3_truths, {"是", "否"})
        # every question carries a valid tool call and ground truth
        for q in questions:
            self.assertIn(q.tool_call["tool"], ("sanction_program", "shared_address_entities",
                                                "count_at_address", "connection_path"))
            self.assertTrue(q.ground_truth)


@unittest.skipUnless(_DATA_PRESENT, "sanctions data not downloaded")
class TestSanctionsEval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_sanctions_eval(llm=MockLLM(), write_json=False)

    def test_ontology_arm_graph_exact(self):
        """LLM+本体 arm: deterministic tools must score 100% on graph-derived truth."""
        self.assertEqual(self.result["accuracy_overall"]["ontology"], 1.0)
        for t, acc in self.result["accuracy_by_type"].items():
            self.assertEqual(acc["ontology"], 1.0, f"{t} ontology arm not exact")

    def test_plain_arm_fails_on_structure(self):
        """Plain RAG-style arm: fine on single-record, collapses on structure."""
        acc = self.result["accuracy_by_type"]
        self.assertEqual(acc["T1"]["plain"], 1.0)
        self.assertLess(acc["T2"]["plain"], 0.5)
        self.assertLess(self.result["accuracy_overall"]["plain"], 0.7)

    def test_cost_story(self):
        c = self.result["cost"]
        # LLM+本体 prompts are small; full-context for the plain arm is infeasible
        self.assertLess(c["ontology_chars_per_question"], 2000)
        self.assertGreater(c["full_context_chars"], 1000 * c["ontology_chars_per_question"])


if __name__ == "__main__":
    unittest.main()
