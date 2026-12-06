"""AML rule engine — deterministic rules evaluated over the ontology graph.

Design borrows from palantir/policy-bot: each rule is a named, self-contained
unit that evaluates to a set of *hits*; every hit carries the complete
evidence (object ids, amounts, timestamps, link paths) so the conclusion is
fully traceable. The LLM never decides — these rules do.

Rules:
- R1 大额交易: single transaction >= ¥500,000
- R2 快进快出: >= 80% of a large inflow moved out within 2 hours
- R3 关联账户集中交易: accounts sharing an address/device send to the same
  target within a short window (structuring / smurfing detection)
- R4 空壳企业: low registered capital + virtual address + transaction volume
  grossly disproportionate to capital
- R5 循环转账: funds flow back to the origin through a time-ordered cycle of
  3-4 accounts with decaying amounts (layering / 资金回流)
"""

from dataclasses import dataclass, field
from datetime import datetime

from foundry_ontology.engine.object_store import ObjectInstance, ObjectStore

# R1 大额交易报告标准 —— 对标《金融机构大额交易和可疑交易报告管理办法》
# （人民银行令〔2016〕第3号）第五条，按客户身份与资金去向分档：
PBOC_ENTERPRISE_THRESHOLD = 2_000_000.0        # 非自然人账户转账 ≥ 200 万
PBOC_INDIVIDUAL_DOMESTIC = 500_000.0           # 自然人账户境内转账 ≥ 50 万
PBOC_INDIVIDUAL_CROSSBORDER = 200_000.0        # 自然人账户跨境转账 ≥ 20 万
R2_MIN_INFLOW = 200_000.0                # R2
R2_OUT_WINDOW_HOURS = 2.0
R2_OUT_RATIO = 0.8
R3_MIN_SOURCES = 2                       # R3
R3_WINDOW_HOURS = 4.0
R3_MIN_TOTAL = 1_000_000.0
R4_MAX_CAPITAL = 100_000.0               # R4
R4_MIN_OUT_VOLUME = 1_000_000.0
R5_MIN_CYCLE_LEN = 3                     # R5
R5_MAX_CYCLE_LEN = 4
R5_WINDOW_HOURS = 72.0
R5_MIN_TOTAL = 600_000.0
R5_MIN_DECAY = 0.7                       # each hop keeps >= 70% of the previous amount
R6_MIN_SOURCES = 6                       # R6
R6_WINDOW_HOURS = 720.0                  # 30 days
# 抗噪条件（默认关闭）：要求来源中“专注供养者”占比——其出账高度集中于本账户。
# 归集/跑分网络的供养账户出账几乎全部流向中心；自然流量的来账则天然分散。
R6_FEEDER_MIN_RATIO = 0.7                # 来源出账流向本账户的比例阈值
R6_FEEDER_MIN_FRAC = 0.0                 # 要求专注供养者占来源的比例下限（0=不启用）


@dataclass
class RuleHit:
    """A single rule firing, with the full evidence chain."""

    rule_id: str
    subject_type: str            # Account / Transaction / Company
    subject_id: str
    summary: str                 # human-readable conclusion (Chinese)
    evidence: dict = field(default_factory=dict)
    related_ids: list[str] = field(default_factory=list)

    def accounts_involved(self) -> list[str]:
        """Accounts that should be flagged because of this hit."""
        ids: list[str] = []
        if self.subject_type == "Account":
            ids.append(self.subject_id)
        for a in self.evidence.get("accounts", []):
            if a not in ids:
                ids.append(a)
        return ids


@dataclass
class AMLRule:
    rule_id: str
    name: str
    description: str
    severity: str                # LOW / MEDIUM / HIGH

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _txns(store: ObjectStore) -> list[ObjectInstance]:
    return store.search("Transaction")


def _ts(txn: ObjectInstance) -> datetime:
    return datetime.fromisoformat(txn.properties["timestamp"])


def _money(x: float) -> str:
    return f"¥{x:,.0f}"


def _accounts_by_link_reverse(store: ObjectStore, link_type: str) -> dict[str, list[str]]:
    """target_id -> [source account ids] for Account->X links."""
    groups: dict[str, list[str]] = {}
    for acc in store.search("Account"):
        for tgt in store.get_linked(acc.instance_id, link_type):
            groups.setdefault(tgt.instance_id, []).append(acc.instance_id)
    return groups


def _is_enterprise_account(store: ObjectStore, account_id: str) -> bool:
    """账户是否由企业持有（影响 R1 适用的大额报告档位）。"""
    for co in store.search("Company"):
        if account_id in [a.instance_id for a in store.get_linked(co.instance_id, "company_owns_account")]:
            return True
    return False


def pboc_threshold(store: ObjectStore, from_account: str, to_account: str) -> tuple[float, str]:
    """适用的大额交易报告档位（付款方视角）。返回 (阈值, 档位说明)。"""
    if _is_enterprise_account(store, from_account):
        return PBOC_ENTERPRISE_THRESHOLD, "非自然人账户转账"
    to_acc = store.get(to_account)
    if to_acc and to_acc.properties.get("is_overseas"):
        return PBOC_INDIVIDUAL_CROSSBORDER, "自然人账户跨境转账"
    return PBOC_INDIVIDUAL_DOMESTIC, "自然人账户境内转账"


# ---------------------------------------------------------------------------
# R1 大额交易
# ---------------------------------------------------------------------------


class LargeTransactionRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R1",
            name="大额交易",
            description=(
                "按人民银行令〔2016〕3号令第五条分档：非自然人账户转账 ≥ 200 万；"
                "自然人境内转账 ≥ 50 万；自然人跨境转账 ≥ 20 万。"
                "交易级监测：仅标记交易并留痕，不单独令账户可疑（需与 R2/R3/R4 组合）"
            ),
            severity="MEDIUM",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for t in _txns(store):
            p = t.properties
            frm, to = p["from_account"], p["to_account"]
            threshold, tier = pboc_threshold(store, frm, to)
            if p["amount"] >= threshold:
                hits.append(RuleHit(
                    rule_id=self.rule_id,
                    subject_type="Transaction",
                    subject_id=t.instance_id,
                    summary=(
                        f"交易 {t.instance_id}：{frm} → {to}，"
                        f"单笔 {_money(p['amount'])} ≥ {tier}报告标准 {_money(threshold)}"
                        "（央行〔2016〕3号令）"
                    ),
                    evidence={
                        "txn_id": t.instance_id,
                        "amount": p["amount"],
                        "threshold": threshold,
                        "regulation_tier": tier,
                        "regulation": "人民银行令〔2016〕第3号第五条",
                        "timestamp": p["timestamp"],
                        "memo": p.get("memo", ""),
                        # 大额交易不等于可疑：空 accounts → 不触发账户级标记
                        "accounts": [],
                        "from_account": frm,
                        "to_account": to,
                    },
                    related_ids=[frm, to],
                ))
        return hits


# ---------------------------------------------------------------------------
# R2 快进快出
# ---------------------------------------------------------------------------


class RapidInOutRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R2",
            name="快进快出",
            description=(
                f"大额流入（≥{_money(R2_MIN_INFLOW)}）后 {R2_OUT_WINDOW_HOURS:.0f} 小时内"
                f"转出比例 ≥ {R2_OUT_RATIO:.0%}"
            ),
            severity="HIGH",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        txns = _txns(store)
        inflows: dict[str, list[ObjectInstance]] = {}
        outflows: dict[str, list[ObjectInstance]] = {}
        for t in txns:
            inflows.setdefault(t.properties["to_account"], []).append(t)
            outflows.setdefault(t.properties["from_account"], []).append(t)

        for acc, ins in inflows.items():
            for tin in ins:
                amount_in = tin.properties["amount"]
                if amount_in < R2_MIN_INFLOW:
                    continue
                t0 = _ts(tin)
                outs = [
                    t for t in outflows.get(acc, [])
                    if 0 <= (_ts(t) - t0).total_seconds() <= R2_OUT_WINDOW_HOURS * 3600
                ]
                out_sum = sum(t.properties["amount"] for t in outs)
                ratio = out_sum / amount_in if amount_in else 0.0
                if ratio >= R2_OUT_RATIO and outs:
                    span_min = int((max(_ts(t) for t in outs) - t0).total_seconds() // 60)
                    hits.append(RuleHit(
                        rule_id=self.rule_id,
                        subject_type="Account",
                        subject_id=acc,
                        summary=(
                            f"账户 {acc}：{tin.properties['timestamp']} 流入 {_money(amount_in)}（{tin.instance_id}），"
                            f"{span_min} 分钟内转出 {_money(out_sum)}（{ratio:.0%}），"
                            f"去向：{sorted({t.properties['to_account'] for t in outs})}"
                        ),
                        evidence={
                            "inflow_txn": tin.instance_id,
                            "inflow_amount": amount_in,
                            "outflow_txns": [t.instance_id for t in outs],
                            "outflow_amount": out_sum,
                            "ratio": round(ratio, 4),
                            "window_minutes": span_min,
                            "accounts": [acc],
                        },
                        related_ids=[tin.instance_id] + [t.instance_id for t in outs],
                    ))
        return hits


# ---------------------------------------------------------------------------
# R3 关联账户集中交易
# ---------------------------------------------------------------------------


class SharedInfrastructureRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R3",
            name="关联账户集中交易",
            description=(
                f"共用注册地址/登录设备的 ≥{R3_MIN_SOURCES} 个账户，在 {R3_WINDOW_HOURS:.0f} 小时内"
                f"向同一目标账户转账合计 ≥ {_money(R3_MIN_TOTAL)}"
            ),
            severity="HIGH",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        txns = _txns(store)
        groups: dict[str, dict] = {}
        for link_type, kind in (("account_registered_at", "address"), ("account_uses_device", "device")):
            for target_id, members in _accounts_by_link_reverse(store, link_type).items():
                if len(members) >= R3_MIN_SOURCES:
                    groups[f"{kind}:{target_id}"] = {"kind": kind, "infra_id": target_id, "members": members}

        hits: list[RuleHit] = []
        seen: set[tuple[str, str]] = set()  # (account, target) dedupe
        for g in groups.values():
            members = set(g["members"])
            by_target: dict[str, list[ObjectInstance]] = {}
            for t in txns:
                if t.properties["from_account"] in members:
                    by_target.setdefault(t.properties["to_account"], []).append(t)
            for target, outs in by_target.items():
                if target in members:
                    continue
                sources = sorted({t.properties["from_account"] for t in outs})
                if len(sources) < R3_MIN_SOURCES:
                    continue
                tmin, tmax = min(_ts(t) for t in outs), max(_ts(t) for t in outs)
                span_h = (tmax - tmin).total_seconds() / 3600
                total = sum(t.properties["amount"] for t in outs)
                if span_h > R3_WINDOW_HOURS or total < R3_MIN_TOTAL:
                    continue
                all_below_r1 = all(t.properties["amount"] < PBOC_INDIVIDUAL_DOMESTIC for t in outs)
                for acc in sources:
                    if (acc, target) in seen:
                        continue
                    seen.add((acc, target))
                    infra = store.get(g["infra_id"])
                    infra_desc = infra.properties.get("detail", g["infra_id"]) if infra else g["infra_id"]
                    hits.append(RuleHit(
                        rule_id=self.rule_id,
                        subject_type="Account",
                        subject_id=acc,
                        summary=(
                            f"账户 {acc}：与 {len(sources)} 个账户共用"
                            f"{'注册地址' if g['kind'] == 'address' else '登录设备'}"
                            f"（{infra_desc}），{span_h:.1f} 小时内向同一账户 {target} "
                            f"集中转账合计 {_money(total)}"
                            + ("；各笔均低于大额阈值，疑似化整为零" if all_below_r1 else "")
                        ),
                        evidence={
                            "shared_infra_type": g["kind"],
                            "shared_infra_id": g["infra_id"],
                            "shared_infra_detail": infra_desc,
                            "member_accounts": sources,
                            "target_account": target,
                            "txn_ids": [t.instance_id for t in outs],
                            "total_amount": total,
                            "window_hours": round(span_h, 2),
                            "structuring_below_threshold": all_below_r1,
                            "accounts": sources + [target],
                        },
                        related_ids=[t.instance_id for t in outs] + [target, g["infra_id"]],
                    ))
        return hits


# ---------------------------------------------------------------------------
# R4 空壳企业
# ---------------------------------------------------------------------------


class ShellCompanyRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R4",
            name="空壳企业特征",
            description=(
                f"注册资本 ≤ {_money(R4_MAX_CAPITAL)}，且注册地址为虚拟/挂靠地址，"
                f"且账户转出规模 ≥ {_money(R4_MIN_OUT_VOLUME)}（与经营规模严重不符）"
            ),
            severity="MEDIUM",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        txns = _txns(store)
        out_volume: dict[str, float] = {}
        memos: dict[str, set] = {}
        for t in txns:
            frm = t.properties["from_account"]
            out_volume[frm] = out_volume.get(frm, 0.0) + t.properties["amount"]
            memos.setdefault(frm, set()).add(t.properties.get("memo", ""))

        for co in store.search("Company"):
            p = co.properties
            capital = p.get("registered_capital") or 0.0
            if capital > R4_MAX_CAPITAL:
                continue
            addresses = store.get_linked(co.instance_id, "company_registered_at")
            virtual = any(a.properties.get("is_virtual") for a in addresses)
            if not virtual:
                continue
            accounts = [a.instance_id for a in store.get_linked(co.instance_id, "company_owns_account")]
            volume = sum(out_volume.get(a, 0.0) for a in accounts)
            if volume < R4_MIN_OUT_VOLUME:
                continue
            addr_desc = addresses[0].properties["detail"] if addresses else ""
            used_memos = sorted({m for a in accounts for m in memos.get(a, set()) if m})
            scope = p.get("business_scope", "")
            goods_scope = any(k in scope for k in ("批发", "零售", "进出口", "制造", "贸易"))
            service_memos = any(any(k in m for k in ("服务费", "咨询费")) for m in used_memos)
            mismatch = goods_scope and service_memos
            hits.append(RuleHit(
                rule_id=self.rule_id,
                subject_type="Company",
                subject_id=co.instance_id,
                summary=(
                    f"企业 {co.instance_id}（{p.get('name', '')}）：注册资本 {_money(capital)}，"
                    f"注册地址为虚拟地址（{addr_desc}），账户转出合计 {_money(volume)}"
                    f"（为注册资本的 {volume / capital:.0f} 倍）"
                    + ("；交易附言均为服务/咨询费，与经营范围（货物贸易）不符" if mismatch else "")
                ),
                evidence={
                    "registered_capital": capital,
                    "address": addr_desc,
                    "address_is_virtual": True,
                    "out_volume": volume,
                    "volume_to_capital": round(volume / capital, 1) if capital else None,
                    "business_scope": scope,
                    "txn_memos": used_memos,
                    "scope_memo_mismatch": mismatch,
                    "accounts": accounts,
                },
                related_ids=accounts,
            ))
        return hits


# ---------------------------------------------------------------------------
# R5 循环转账（资金回流）
# ---------------------------------------------------------------------------


class CircularFlowRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R5",
            name="循环转账",
            description=(
                f"资金经 {R5_MIN_CYCLE_LEN}–{R5_MAX_CYCLE_LEN} 个账户按时间顺序回流原点，"
                f"{R5_WINDOW_HOURS:.0f} 小时内总额 ≥ {_money(R5_MIN_TOTAL)}，"
                f"逐跳金额保留 ≥ {R5_MIN_DECAY:.0%}（层层过账特征）"
            ),
            severity="HIGH",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        from bisect import bisect_right

        txns_all = _txns(store)
        ts_of = {t.instance_id: _ts(t) for t in txns_all}  # parse ISO once, not per DFS step
        # adjacency: from_account -> (sorted_ts_list, [(to_account, txn)]), time-ordered traversal
        adj: dict[str, tuple[list, list[tuple[str, ObjectInstance]]]] = {}
        for t in txns_all:
            adj.setdefault(t.properties["from_account"], []).append((t.properties["to_account"], t))
        in_nodes = {t.properties["to_account"] for t in txns_all}
        adj_sorted: dict[str, tuple[list, list]] = {}
        for node, edges in adj.items():
            edges.sort(key=lambda e: ts_of[e[1].instance_id])
            adj_sorted[node] = ([ts_of[e[1].instance_id] for e in edges], edges)

        cycles: dict[tuple[str, ...], list[ObjectInstance]] = {}

        def dfs(start: str, node: str, path: list[str], txns: list[ObjectInstance]) -> None:
            if len(path) > R5_MAX_CYCLE_LEN:
                return
            entry = adj_sorted.get(node)
            if entry is None:
                return
            ts_list, edges = entry
            idx = bisect_right(ts_list, ts_of[txns[-1].instance_id]) if txns else 0
            for nxt, txn in edges[idx:]:
                if nxt == start and len(path) >= R5_MIN_CYCLE_LEN:
                    key_nodes = path[:]  # cycle = path + back to start
                    # rotation-normalize so the same cycle is recorded once
                    i = key_nodes.index(min(key_nodes))
                    key = tuple(key_nodes[i:] + key_nodes[:i])
                    cycles.setdefault(key, txns + [txn])
                elif nxt not in path:
                    dfs(start, nxt, path + [nxt], txns + [txn])

        for start in adj_sorted:
            if start in in_nodes:  # 无入边的节点不可能成环
                dfs(start, start, [start], [])

        hits: list[RuleHit] = []
        for nodes, txns in cycles.items():
            total = sum(t.properties["amount"] for t in txns)
            if total < R5_MIN_TOTAL:
                continue
            span_h = (_ts(txns[-1]) - _ts(txns[0])).total_seconds() / 3600
            if span_h > R5_WINDOW_HOURS:
                continue
            amounts = [t.properties["amount"] for t in txns]
            decays = [amounts[i + 1] / amounts[i] for i in range(len(amounts) - 1)]
            if any(d < R5_MIN_DECAY for d in decays):
                continue
            chain = " → ".join(nodes + (nodes[0],))
            for acc in nodes:
                hits.append(RuleHit(
                    rule_id=self.rule_id,
                    subject_type="Account",
                    subject_id=acc,
                    summary=(
                        f"账户 {acc}：处于 {len(nodes)} 户循环转账链路（{chain}），"
                        f"{span_h:.1f} 小时内过账合计 {_money(total)}，"
                        f"逐跳保留 {min(decays):.0%}–{max(decays):.0%}，资金回流原点"
                    ),
                    evidence={
                        "cycle_nodes": list(nodes),
                        "txn_ids": [t.instance_id for t in txns],
                        "amounts": amounts,
                        "total_amount": total,
                        "window_hours": round(span_h, 2),
                        "decay_ratios": [round(d, 3) for d in decays],
                        "accounts": list(nodes),
                    },
                    related_ids=[t.instance_id for t in txns],
                ))
        return hits


# ---------------------------------------------------------------------------
# R6 归集特征（fan-in）
# ---------------------------------------------------------------------------


class FanInAggregationRule(AMLRule):
    def __init__(self) -> None:
        super().__init__(
            rule_id="R6",
            name="归集特征",
            description=(
                f"账户在 {R6_WINDOW_HOURS / 24:.0f} 天内接收来自 ≥{R6_MIN_SOURCES} 个不同来源的"
                "转入（资金归集/跑分收集特征）"
            ),
            severity="HIGH",
        )

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        inflows: dict[str, list[ObjectInstance]] = {}
        out_totals: dict[str, float] = {}
        for t in _txns(store):
            inflows.setdefault(t.properties["to_account"], []).append(t)
            frm = t.properties["from_account"]
            out_totals[frm] = out_totals.get(frm, 0.0) + t.properties["amount"]

        hits = []
        for acc, ins in inflows.items():
            sources = {t.properties["from_account"] for t in ins}
            if len(sources) < R6_MIN_SOURCES:
                continue
            # sliding window: any R6_WINDOW_HOURS window holding >= R6_MIN_SOURCES distinct sources
            hit_window = None
            for t0 in sorted(_ts(t) for t in ins):
                in_window = [
                    t for t in ins
                    if 0 <= (_ts(t) - t0).total_seconds() <= R6_WINDOW_HOURS * 3600
                ]
                src_in_window = {t.properties["from_account"] for t in in_window}
                if len(src_in_window) >= R6_MIN_SOURCES:
                    hit_window = (t0, max(_ts(t) for t in in_window), src_in_window)
                    break
            if not hit_window:
                continue
            t0, t_end, src_in_window = hit_window

            # 抗噪条件：来源中“专注供养者”（出账 ≥R6_FEEDER_MIN_RATIO 流向本账户）占比须达标
            feeders: set[str] = set()
            if R6_FEEDER_MIN_FRAC > 0:
                for s in src_in_window:
                    to_hub = sum(
                        t.properties["amount"] for t in ins if t.properties["from_account"] == s
                    )
                    if to_hub >= R6_FEEDER_MIN_RATIO * out_totals.get(s, 0.0) > 0:
                        feeders.add(s)
                if len(feeders) < R6_FEEDER_MIN_FRAC * len(src_in_window):
                    continue
            total = sum(
                t.properties["amount"] for t in ins
                if t0 <= _ts(t) <= t_end and t.properties["from_account"] in src_in_window
            )
            hits.append(RuleHit(
                rule_id=self.rule_id,
                subject_type="Account",
                subject_id=acc,
                summary=(
                    f"账户 {acc}：{t0:%Y-%m-%d} 至 {t_end:%Y-%m-%d} 期间接收 "
                    f"{len(src_in_window)} 个不同来源转入合计 {_money(total)}，疑似资金归集"
                ),
                evidence={
                    "distinct_sources": sorted(src_in_window),
                    "source_count": len(src_in_window),
                    "feeder_count": len(feeders) if R6_FEEDER_MIN_FRAC > 0 else None,
                    "window_start": t0.isoformat(),
                    "window_end": t_end.isoformat(),
                    "total_amount": total,
                    "accounts": [acc],
                },
                related_ids=[t.instance_id for t in ins if t.properties["from_account"] in src_in_window],
            ))
        return hits


ALL_RULES: list[AMLRule] = [
    LargeTransactionRule(),
    RapidInOutRule(),
    SharedInfrastructureRule(),
    ShellCompanyRule(),
    CircularFlowRule(),
    FanInAggregationRule(),
]


def traditional_large_txn_baseline(store: ObjectStore) -> set[str]:
    """银行现状基线：仅以央行大额报告标准（R1）命中交易的付款账户为告警对象。

    这是多数机构当前实际运行的规则形态 —— 用于在评测中代表"传统方案"，
    量化其告警误报与结构性漏报。
    """
    pred: set[str] = set()
    for h in LargeTransactionRule().evaluate(store):
        pred.add(h.evidence["from_account"])
    return pred
