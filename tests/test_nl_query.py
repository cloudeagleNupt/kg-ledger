import unittest

import _bootstrap  # noqa: F401

from aml.agent import AMLAgent
from aml.llm import MockLLM
from aml.nl_query import ask, execute_spec, validate_spec


class TestNLQuery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.result = cls.agent.run()
        cls.ontology = cls.agent.ontology
        cls.store = cls.agent.store
        cls.llm = cls.agent.llm

    # -- validation (anti-hallucination guard) -------------------------------

    def test_rejects_hallucinated_link(self):
        errors = validate_spec(self.ontology, {
            "start_type": "Account",
            "steps": [{"link": "sends_money_to"}],  # does not exist
        })
        self.assertTrue(any("未知关系类型" in e for e in errors))

    def test_rejects_hallucinated_property(self):
        errors = validate_spec(self.ontology, {
            "start_type": "Account",
            "filters": {"balance_xyz": 1},
        })
        self.assertTrue(any("不存在属性" in e for e in errors))

    def test_rejects_wrong_navigation_direction(self):
        errors = validate_spec(self.ontology, {
            "start_type": "Account",
            "steps": [{"link": "person_controls"}],  # Person -> Company, not from Account
        })
        self.assertTrue(errors)

    def test_rejects_unknown_operator(self):
        errors = validate_spec(self.ontology, {
            "start_type": "Transaction",
            "filters": {"amount": {"$approx": 500000}},
        })
        self.assertTrue(any("不支持的运算符" in e for e in errors))

    # -- execution -------------------------------------------------------------

    def test_execute_flagged_accounts(self):
        found = execute_spec(self.store, {"start_type": "Account", "filters": {"flagged": True}})
        self.assertEqual(
            [i.instance_id for i in found],
            ["A1001", "A2001", "A2002", "A2003", "A8888"],
        )

    def test_execute_large_transactions(self):
        found = execute_spec(self.store, {
            "start_type": "Transaction",
            "filters": {"amount": {"$gte": 500_000}},
        })
        self.assertEqual([i.instance_id for i in found], ["T001", "T002", "T003"])

    def test_execute_navigation_and_reverse(self):
        found = execute_spec(self.store, {
            "start_type": "Address",
            "filters": {"is_virtual": True},
            "steps": [{"link": "account_registered_at", "direction": "reverse"}],
        })
        self.assertEqual([i.instance_id for i in found], ["A1001", "A2001", "A2002", "A2003"])

    def test_execute_roundtrip_shared_device(self):
        found = execute_spec(self.store, {
            "start_type": "Account",
            "filters": {"account_id": "A1001"},
            "steps": [
                {"link": "account_uses_device"},
                {"link": "account_uses_device", "direction": "reverse",
                 "filters": {"account_id": {"$ne": "A1001"}}},
            ],
        })
        self.assertEqual([i.instance_id for i in found], ["A2001", "A2002", "A2003"])

    # -- end-to-end ask() -------------------------------------------------------

    def test_ask_canonical_questions(self):
        expectations = {
            "哪些账户被标记为可疑？": ["A1001", "A2001", "A2002", "A2003", "A8888"],
            "单笔交易超过50万元的有哪些？": ["T001", "T002", "T003"],
            "王某实际控制哪些公司？": ["CO1", "CO2", "CO3", "CO5"],
            "哪些账户注册在虚拟地址上？": ["A1001", "A2001", "A2002", "A2003"],
        }
        for question, expected in expectations.items():
            with self.subTest(question=question):
                r = ask(self.ontology, self.store, self.llm, question)
                self.assertEqual(r.errors, [])
                self.assertEqual(r.result_ids, expected)

    def test_ask_unparseable_question_fails_cleanly(self):
        r = ask(self.ontology, self.store, self.llm, "明天天气怎么样？")
        self.assertTrue(r.errors)
        self.assertEqual(r.result_ids, [])

    def test_demo_examples_all_valid(self):
        for ex in self.result.nl_examples:
            self.assertEqual(ex.errors, [], f"{ex.question}: {ex.errors}")
            self.assertTrue(ex.result_ids)


if __name__ == "__main__":
    unittest.main()
