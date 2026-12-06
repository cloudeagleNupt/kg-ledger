import unittest

import _bootstrap  # noqa: F401

from aml import dataset
from aml.ontology_def import build_ontology
from aml.rules import ALL_RULES

from foundry_ontology.engine.object_store import ObjectStore


def _loaded_store() -> ObjectStore:
    """Store with addresses/companies pre-created (as extraction would) + core data."""
    store = ObjectStore(build_ontology())
    for entry in dataset.REGISTRY_TEXTS:
        # mirror what the extractor produces, without invoking the LLM
        import re

        text = entry["text"]
        detail = re.search(r"注册地址：(.+?)。", text).group(1).strip()
        addr_id = dataset.address_id_for(detail)
        if not store.get(addr_id):
            store.create("Address", {
                "address_id": addr_id,
                "detail": detail,
                "is_virtual": "集群注册" in detail,
            })
        cap = float(re.search(r"注册资本人民币([\d.]+)万元", text).group(1)) * 10_000
        store.create("Company", {
            "company_id": entry["registry_id"],
            "name": text.split("，", 1)[0],
            "registered_capital": cap,
            "business_scope": re.search(r"经营范围：(.+?)。", text).group(1),
            "established_date": "2025-06",
        })
        store.create_link("company_registered_at", entry["registry_id"], addr_id)
    dataset.load_bank_core(store)
    return store


class TestDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = _loaded_store()

    def test_counts(self):
        s = self.store
        self.assertEqual(s.count("Company"), 7)
        self.assertEqual(s.count("Account"), 10)
        self.assertEqual(s.count("Transaction"), 15)
        self.assertEqual(s.count("Address"), 4)

    def test_entity_resolution_merges_shared_address(self):
        """The four shells resolve to one and the same Address object."""
        co1_addrs = self.store.get_linked("CO1", "company_registered_at")
        co3_addrs = self.store.get_linked("CO3", "company_registered_at")
        self.assertEqual(len(co1_addrs), 1)
        self.assertEqual(co1_addrs[0].instance_id, co3_addrs[0].instance_id)
        self.assertTrue(co1_addrs[0].properties["is_virtual"])

    def test_links(self):
        s = self.store
        self.assertEqual(
            [c.instance_id for c in s.get_linked("P1", "person_controls")],
            ["CO1", "CO2", "CO3", "CO5"],
        )
        peers = [
            a.instance_id
            for a in s.search("Account")
            if s.get_linked(a.instance_id, "account_uses_device")
            and s.get_linked(a.instance_id, "account_uses_device")[0].instance_id == "DV1"
        ]
        self.assertEqual(sorted(peers), ["A1001", "A2001", "A2002", "A2003"])


class TestRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = _loaded_store()
        cls.hits = {}
        for rule in ALL_RULES:
            cls.hits[rule.rule_id] = rule.evaluate(cls.store)

    def test_r1_large_transactions(self):
        """央行分档后：T001（企业→企业 200 万）命中；
        T002/T003（企业→境外 90/80 万）低于非自然人 200 万档，不命中。"""
        txns = {h.subject_id for h in self.hits["R1"]}
        self.assertEqual(txns, {"T001"})
        h = self.hits["R1"][0]
        self.assertEqual(h.evidence["regulation_tier"], "非自然人账户转账")
        self.assertEqual(h.evidence["threshold"], 2_000_000.0)
        # R1 is transaction-level monitoring: no account suspicion on its own
        self.assertEqual(
            [a for h in self.hits["R1"] for a in h.accounts_involved()], []
        )

    def test_r1_regulation_tiers(self):
        """分档阈值函数：企业 200 万 / 个人境内 50 万 / 个人跨境 20 万。"""
        from aml.rules import pboc_threshold, PBOC_ENTERPRISE_THRESHOLD, \
            PBOC_INDIVIDUAL_CROSSBORDER, PBOC_INDIVIDUAL_DOMESTIC
        # A4001 企业 → 企业档；A8001 个人 → 境内档；个人 → 境外账户 = 跨境档
        self.assertEqual(pboc_threshold(self.store, "A4001", "A1001"),
                         (PBOC_ENTERPRISE_THRESHOLD, "非自然人账户转账"))
        self.assertEqual(pboc_threshold(self.store, "A8001", "A7001"),
                         (PBOC_INDIVIDUAL_DOMESTIC, "自然人账户境内转账"))
        self.assertEqual(pboc_threshold(self.store, "A8001", "A9001"),
                         (PBOC_INDIVIDUAL_CROSSBORDER, "自然人账户跨境转账"))

    def test_r2_rapid_in_out(self):
        hits = self.hits["R2"]
        self.assertEqual([h.subject_id for h in hits], ["A1001"])
        h = hits[0]
        self.assertAlmostEqual(h.evidence["ratio"], 0.85)
        self.assertEqual(h.evidence["inflow_txn"], "T001")
        self.assertEqual(sorted(h.evidence["outflow_txns"]), ["T002", "T003"])

    def test_r3_shared_infrastructure(self):
        subjects = sorted(h.subject_id for h in self.hits["R3"])
        self.assertEqual(subjects, ["A2001", "A2002", "A2003"])
        h = self.hits["R3"][0]
        self.assertEqual(h.evidence["target_account"], "A8888")
        self.assertTrue(h.evidence["structuring_below_threshold"])
        # the aggregation target is flagged too
        involved = {a for h in self.hits["R3"] for a in h.accounts_involved()}
        self.assertIn("A8888", involved)

    def test_r4_shell_company(self):
        hits = self.hits["R4"]
        self.assertEqual([h.subject_id for h in hits], ["CO1"])
        self.assertTrue(hits[0].evidence["scope_memo_mismatch"])
        self.assertIn("A1001", hits[0].accounts_involved())

    def test_no_false_positives_on_control_group(self):
        involved = {a for hits in self.hits.values() for h in hits for a in h.accounts_involved()}
        for normal in ("A4001", "A6001", "A7001", "A8001"):
            self.assertNotIn(normal, involved)

    def test_r5_no_cycles_in_demo_dataset(self):
        self.assertEqual(self.hits["R5"], [])


class TestR6FeederCondition(unittest.TestCase):
    """R6 抗噪条件：专注供养者占比（feeder_frac）开启时的行为。"""

    def _store_with_hub(self, organic: bool):
        """organic=True: 6 个来源各把 75% 出账分散到不同账户（自然流量，非供养）；
        organic=False: 6 个来源全部出账只流向 hub（归集供养）。"""
        import aml.rules as rules_mod
        store = ObjectStore(build_ontology())
        for acc in ["H"] + [f"S{i}" for i in range(6)] + [f"X{i}" for i in range(6)]:
            store.create("Account", {"account_id": acc, "bank": "t", "opened_date": "",
                                     "status": "active", "is_overseas": False,
                                     "flagged": False, "risk_level": "low"})
        for i in range(6):
            store.create("Transaction", {
                "txn_id": f"T{i}H", "from_account": f"S{i}", "to_account": "H",
                "amount": 100.0, "currency": "CNY", "timestamp": f"2026-02-0{i + 1}T10:00:00",
                "memo": "", "channel": "sim", "flagged": False})
            if organic:  # 每个来源把更大金额转给各自不同的账户 → 对 H 不是专注供养者
                store.create("Transaction", {
                    "txn_id": f"T{i}X", "from_account": f"S{i}", "to_account": f"X{i}",
                    "amount": 300.0, "currency": "CNY", "timestamp": f"2026-02-0{i + 1}T11:00:00",
                    "memo": "", "channel": "sim", "flagged": False})
        return store, rules_mod

    def test_feeder_hub_detected_when_enabled(self):
        store, rules_mod = self._store_with_hub(organic=False)
        orig = rules_mod.R6_FEEDER_MIN_FRAC
        rules_mod.R6_FEEDER_MIN_FRAC = 0.7
        try:
            hits = rules_mod.FanInAggregationRule().evaluate(store)
        finally:
            rules_mod.R6_FEEDER_MIN_FRAC = orig
        self.assertEqual([h.subject_id for h in hits], ["H"])

    def test_organic_hub_rejected_when_enabled(self):
        store, rules_mod = self._store_with_hub(organic=True)
        orig = rules_mod.R6_FEEDER_MIN_FRAC
        rules_mod.R6_FEEDER_MIN_FRAC = 0.7
        try:
            hits = rules_mod.FanInAggregationRule().evaluate(store)
        finally:
            rules_mod.R6_FEEDER_MIN_FRAC = orig
        self.assertEqual(hits, [])

    def test_default_disabled_unchanged(self):
        store, rules_mod = self._store_with_hub(organic=True)
        self.assertEqual(rules_mod.R6_FEEDER_MIN_FRAC, 0.0)
        hits = rules_mod.FanInAggregationRule().evaluate(store)
        # 默认（关闭抗噪条件）下自然高活跃账户也会被标记 —— 说明为何需要该条件
        self.assertEqual([h.subject_id for h in hits], ["H"])


if __name__ == "__main__":
    unittest.main()
