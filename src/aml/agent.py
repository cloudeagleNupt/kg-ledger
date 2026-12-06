"""AML agent pipeline.

Flow (Palantir-style: Noun → Verb → Audit):

1. ``extract_registry`` — LLM parses unstructured registry texts into
   Company/Address objects, validated against the ontology schema.
2. ``load_core``        — structured core-banking data is loaded and linked.
3. ``run_rules``        — deterministic AML rules evaluate over the graph;
   every hit carries its full evidence chain.
4. ``decide``           — suspicious accounts are flagged and SARs filed via
   audited ActionTypes (kinetic layer). No SAR without rule citations —
   enforced by an action validation rule.
5. ``compare``          — the same dossiers are handed to the LLM for a
   free-form judgment, producing the comparison column of the demo.
"""

from dataclasses import dataclass, field

from foundry_ontology.engine.action_executor import ActionExecutor
from foundry_ontology.engine.audit_log import AuditLog
from foundry_ontology.engine.object_store import ObjectStore

from aml import dataset
from aml.audit_chain import HashChainedAuditLog
from aml.graph_analysis import HiddenLink, discover_hidden_links, register_functions
from aml.llm import LLMClient, default_client
from aml.nl_query import NLQueryResult, ask as nl_ask
from aml.ontology_def import build_ontology
from aml.rules import ALL_RULES, RuleHit, traditional_large_txn_baseline

ANALYST = "aml_agent"
REVIEWER = "senior_analyst"
NOW = "2026-01-14T09:00:00"  # fixed "analysis time" for deterministic output

# Canonical questions shown in the demo (all parseable by the offline mock).
DEMO_QUESTIONS = [
    "哪些账户被标记为可疑？",
    "单笔交易超过50万元的有哪些？",
    "王某实际控制哪些公司？",
    "哪些账户注册在虚拟地址上？",
]


@dataclass
class AccountVerdict:
    account_id: str
    suspicious: bool
    rule_ids: list[str] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)
    narrative: str = ""
    sar_id: str = ""
    audit_entry_ids: list[str] = field(default_factory=list)


@dataclass
class PipelineResult:
    store: ObjectStore
    audit: AuditLog
    hits: list[RuleHit]
    verdicts: dict[str, AccountVerdict]
    llm_judgments: dict[str, str]
    dossiers: dict[str, str]
    llm_name: str
    extraction_errors: list[str]
    hidden_links: list[HiddenLink] = field(default_factory=list)
    nl_examples: list[NLQueryResult] = field(default_factory=list)
    traditional_baseline: list[str] = field(default_factory=list)


class AMLAgent:
    def __init__(self, llm: LLMClient | None = None) -> None:
        self.ontology = build_ontology()
        self.store = ObjectStore(self.ontology)
        self.audit = HashChainedAuditLog()  # 防篡改哈希链审计日志
        self.executor = ActionExecutor(self.ontology, self.store, self.audit)
        self.llm = llm or default_client()
        self.extraction_errors: list[str] = []
        register_functions(self.ontology, self.store)

    # -- 1. LLM-assisted extraction (LLM proposes, schema disposes) ---------

    def extract_registry(self) -> None:
        for entry in dataset.REGISTRY_TEXTS:
            cid = entry["registry_id"]
            data = self.llm.extract_registry(cid, entry["text"])
            detail = (data.get("address_detail") or "").strip()
            if not data.get("name") or not detail:
                self.extraction_errors.append(f"{cid}: extraction incomplete, skipped")
                continue
            address_id = dataset.address_id_for(detail)
            if not self.store.get(address_id):
                self.store.create(
                    "Address",
                    {
                        "address_id": address_id,
                        "detail": detail,
                        "is_virtual": bool(data.get("address_is_virtual")),
                    },
                    created_by=f"llm:{self.llm.name}",
                )
            self.store.create(
                "Company",
                {
                    "company_id": cid,
                    "name": data["name"],
                    "registered_capital": float(data.get("registered_capital") or 0.0),
                    "business_scope": data.get("business_scope", ""),
                    "established_date": data.get("established_date", ""),
                },
                created_by=f"llm:{self.llm.name}",
            )
            self.store.create_link("company_registered_at", cid, address_id)

    # -- 2. structured data plane -------------------------------------------

    def load_core(self) -> None:
        dataset.load_bank_core(self.store)

    # -- 3. deterministic rules ----------------------------------------------

    def run_rules(self) -> list[RuleHit]:
        hits: list[RuleHit] = []
        for rule in ALL_RULES:
            hits.extend(rule.evaluate(self.store))
        # Audited write-back: flag every transaction named by a hit.
        flagged_txns: set[str] = set()
        for hit in hits:
            txn_ids = []
            if hit.subject_type == "Transaction":
                txn_ids.append(hit.subject_id)
            txn_ids.extend(hit.evidence.get("outflow_txns", []))
            if "inflow_txn" in hit.evidence:
                txn_ids.append(hit.evidence["inflow_txn"])
            txn_ids.extend(t for t in hit.evidence.get("txn_ids", []))
            for txn_id in txn_ids:
                if txn_id not in flagged_txns:
                    flagged_txns.add(txn_id)
                    self.executor.execute(
                        "FlagTransaction",
                        {"instance_id": txn_id, "rule_id": hit.rule_id},
                        executed_by=ANALYST,
                    )
        return hits

    # -- 4. audited decisions --------------------------------------------------

    def decide(self, hits: list[RuleHit]) -> dict[str, AccountVerdict]:
        per_account: dict[str, AccountVerdict] = {}
        for hit in hits:
            for acc_id in hit.accounts_involved():
                v = per_account.setdefault(acc_id, AccountVerdict(acc_id, suspicious=True))
                if hit.rule_id not in v.rule_ids:
                    v.rule_ids.append(hit.rule_id)
                v.hits.append(hit)

        for acc_id, v in sorted(per_account.items()):
            rule_ids_str = ",".join(v.rule_ids)
            r = self.executor.execute(
                "FlagAccount",
                {
                    "instance_id": acc_id,
                    "rule_ids": rule_ids_str,
                    "reason": "；".join(h.summary for h in v.hits),
                },
                executed_by=ANALYST,
            )
            v.audit_entry_ids.append(r.audit_entry_id)
            v.narrative = self.llm.explain(self._facts_block(v))
            sar_id = f"SAR-{acc_id}"
            r = self.executor.execute(
                "FileSAR",
                {
                    "report_id": sar_id,
                    "account_id": acc_id,
                    "rule_ids": rule_ids_str,
                    "narrative": v.narrative,
                    "status": "open",
                    "created_by": ANALYST,
                    "created_at": NOW,
                },
                executed_by=ANALYST,
                executed_by_roles=["aml_analyst"],
            )
            if r.success:
                v.sar_id = sar_id
                self.store.create_link("sar_targets_account", sar_id, acc_id)
            v.audit_entry_ids.append(r.audit_entry_id)
        return per_account

    @staticmethod
    def _facts_block(v: AccountVerdict) -> str:
        lines = [f"账户 {v.account_id} 命中 {len(v.rule_ids)} 条规则："]
        lines.extend(f"- [{h.rule_id}] {h.summary}" for h in v.hits)
        return "\n".join(lines)

    # -- 4b. analyst review workflow (alert -> review -> close, audited) --------

    def review_sars(self, verdicts: dict[str, AccountVerdict]) -> None:
        """分析师复核闭环：证据充分的 SAR 确认上报（reject 路径见测试）。"""
        for acc_id, v in sorted(verdicts.items()):
            if not v.sar_id:
                continue
            comment = f"证据链完整（{','.join(v.rule_ids)}），确认上报。"
            # 数据面：复核结论写入报告属性；决策面：ReviewSAR 动作留审计轨迹
            self.store.update(v.sar_id, {
                "review_decision": "approve",
                "reviewed_by": REVIEWER,
                "review_comment": comment,
            })
            r = self.executor.execute(
                "ReviewSAR",
                {
                    "instance_id": v.sar_id,
                    "decision": "approve",
                    "reviewer": REVIEWER,
                    "comment": comment,
                    "decided_at": NOW,
                },
                executed_by=REVIEWER,
                executed_by_roles=["aml_analyst"],
            )
            v.audit_entry_ids.append(r.audit_entry_id)

    # -- 5. pure-LLM comparison path -------------------------------------------

    def compare(self, account_ids: list[str]) -> tuple[dict[str, str], dict[str, str]]:
        dossiers = {acc: self.render_dossier(acc) for acc in account_ids}
        judgments = {acc: self.llm.judge(d) for acc, d in dossiers.items()}
        return dossiers, judgments

    def render_dossier(self, account_id: str) -> str:
        """Natural-language account dossier — the only input the pure LLM gets."""
        acc = self.store.get(account_id)
        if not acc:
            return f"账号：{account_id}\n（账户不存在）"
        lines = [f"账号：{account_id}", f"开户行：{acc.properties.get('bank', '')}"]
        owner = self._owner_of(account_id)
        if owner:
            lines.append(owner)
        for txn in self.store.search("Transaction"):
            p = txn.properties
            if p["from_account"] == account_id or p["to_account"] == account_id:
                direction = "转出 → " + p["to_account"] if p["from_account"] == account_id else "← 转入自 " + p["from_account"]
                lines.append(
                    f"交易 {txn.instance_id}：{p['timestamp']} {direction}，"
                    f"金额 ¥{p['amount']:,.0f}，附言 {p.get('memo', '')}"
                )
        return "\n".join(lines)

    def _owner_of(self, account_id: str) -> str:
        for co in self.store.search("Company"):
            if account_id in [a.instance_id for a in self.store.get_linked(co.instance_id, "company_owns_account")]:
                return (
                    f"户主：{co.properties.get('name', co.instance_id)}，"
                    f"注册资本 ¥{co.properties.get('registered_capital', 0):,.0f}，"
                    f"经营范围：{co.properties.get('business_scope', '')}"
                )
        for cu in self.store.search("Customer"):
            if account_id in [a.instance_id for a in self.store.get_linked(cu.instance_id, "customer_holds_account")]:
                return f"户主：{cu.properties.get('name', cu.instance_id)}（个人客户）"
        return ""

    # -- full pipeline ---------------------------------------------------------

    def run(self, compare_accounts: list[str] | None = None) -> PipelineResult:
        self.extract_registry()
        self.load_core()
        hits = self.run_rules()
        verdicts = self.decide(hits)
        accounts = compare_accounts or sorted(
            {a.instance_id for a in self.store.search("Account")}
            - {"A9001"}  # overseas counterparty is not a bank customer account
        )
        dossiers, judgments = self.compare(accounts)
        self.review_sars(verdicts)
        hidden = discover_hidden_links(self.store, sorted(verdicts))
        nl_examples = [nl_ask(self.ontology, self.store, self.llm, q) for q in DEMO_QUESTIONS]
        return PipelineResult(
            store=self.store,
            audit=self.audit,
            hits=hits,
            verdicts=verdicts,
            llm_judgments=judgments,
            dossiers=dossiers,
            llm_name=self.llm.name,
            extraction_errors=self.extraction_errors,
            hidden_links=hidden,
            nl_examples=nl_examples,
            traditional_baseline=sorted(traditional_large_txn_baseline(self.store)),
        )
