import unittest

import _bootstrap  # noqa: F401

from aml.agent import AMLAgent
from aml.graph_analysis import all_shortest_paths, discover_hidden_links, render_path
from aml.llm import MockLLM


class TestHiddenLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = AMLAgent(llm=MockLLM()).run()
        cls.store = cls.result.store

    def _node_ids(self, path):
        return [path[0][0]] + [s[2] for s in path]

    def test_control_chain_between_rings(self):
        """A1001 and A8888 have no transactions between them, but 王某 links them."""
        paths = all_shortest_paths(
            self.store, "A1001", "A8888", exclude_types=("Transaction",)
        )
        self.assertTrue(paths)
        shortest = min(len(p) for p in paths)
        self.assertEqual(shortest, 4)  # A1001-CO1-P1-CU9-A8888 (4 edges, 5 nodes)
        self.assertTrue(any("P1" in self._node_ids(p) for p in paths if len(p) == shortest))

    def test_shared_infrastructure_path(self):
        paths = all_shortest_paths(
            self.store, "A2001", "A2002", exclude_types=("Transaction",)
        )
        self.assertTrue(paths)
        self.assertEqual(min(len(p) for p in paths), 2)  # via AD1 or DV1

    def test_transaction_exclusion(self):
        """A6001 and A8001 connect ONLY through transactions -> no hidden path."""
        self.assertEqual(
            all_shortest_paths(self.store, "A6001", "A8001", exclude_types=("Transaction",)),
            [],
        )
        # ...but with transactions allowed, the path exists
        self.assertTrue(all_shortest_paths(self.store, "A6001", "A8001", exclude_types=()))

    def test_discover_only_among_flagged(self):
        pairs = {(hl.source, hl.target) for hl in self.result.hidden_links}
        self.assertIn(("A1001", "A8888"), pairs)
        self.assertIn(("A2001", "A2002"), pairs)
        # normal accounts are never part of hidden-link discovery input
        for a, b in pairs:
            self.assertIn(a, self.result.verdicts)
            self.assertIn(b, self.result.verdicts)

    def test_render_path_mentions_controller(self):
        hl = next(h for h in self.result.hidden_links if {h.source, h.target} == {"A1001", "A8888"})
        self.assertTrue(any("王某" in text for text in hl.rendered))

    def test_registered_as_ontology_function(self):
        fn = AMLAgent(llm=MockLLM()).ontology.functions.get("find_hidden_links")
        self.assertIsNotNone(fn)
        desc = fn.describe()
        self.assertEqual(desc["function_id"], "find_hidden_links")


if __name__ == "__main__":
    unittest.main()
