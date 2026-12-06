"""产业链传导规则 —— 确定性图谱推理，命中即带证据链。

R1 直接冲击：事件命中公司 → 一阶上下游联动标记
R2 招标传导：大额招标 → 招标方利好 + 其供应商（订单预期）+ 组件上游
R3 招股书新玩家：招股书事件涉及链外公司 → 识别其主营与链上组件重叠，标记竞争/入链候选
"""

from dataclasses import dataclass, field
import re

from foundry_ontology.engine.object_store import ObjectStore

TENDER_AMOUNT_THRESHOLD_YI = 5.0  # R2：招标金额阈值（亿元）


@dataclass
class RuleHit:
    rule_id: str
    subject_id: str
    summary: str
    direction: str                       # 利好 / 利空 / 中性
    evidence: dict = field(default_factory=dict)
    chain_path: str = ""                 # 可读传导链


def _name(store: ObjectStore, cid: str) -> str:
    inst = store.get(cid)
    return inst.properties.get("name", cid) if inst else cid


def _neighbors(store: ObjectStore, cid: str) -> tuple[list[str], list[str]]:
    """一阶上下游：customers（我供货给谁）与 suppliers（谁供货给我）。"""
    customers = [c.instance_id for c in store.get_linked(cid, "supplies_to")]
    suppliers = [c.instance_id for c in store.search("Company")
                 if cid in [t.instance_id for t in store.get_linked(c.instance_id, "supplies_to")]]
    return suppliers, customers


def _event_companies(store: ObjectStore, event_id: str) -> list[str]:
    return [c.instance_id for c in store.get_linked(event_id, "event_mentions")]


# R1 重大性门槛：例行治理公告（股东会/法律意见/续聘审计…）不构成"冲击"
# 词表案例：2026-10-08 洁美科技《发行股份购买资产…获受理》曾被漏检，补入两个词形；
#           2026-10-27 洁美科技《关于投资建设"年产4万吨光学级BOPET膜及7.68亿平方米高端离型膜项目"的公告》
#           ——A股扩产的标准措辞是"投资建设…项目"，不含"扩产"字面，补"投资建设/新建"词形
_MATERIAL_POSITIVE = ["中标", "重大合同", "收购", "购买资产", "发行股份", "扩产", "投产", "产能",
                      "投资建设", "新建", "增持", "回购", "战略合作", "量产", "研发突破", "订单"]
_MATERIAL_NEGATIVE = ["减持", "诉讼", "处罚", "立案", "警示函", "亏损", "退市"]
_ROUTINE = ["股东会", "董事会", "监事会", "法律意见", "核查意见", "决议公告", "通知",
            "续聘", "审计报告", "验资报告", "披露报表", "自查报告", "独立董事",
            "募集资金专户", "监管协议", "通函", "通告", "代理人委任"]


class DirectImpactRule:
    """R1 直接冲击：重大性事件命中的公司 + 一阶上下游联动。

    真实公告流教训：例行治理公告占 95%+，R1 必须过滤例行标题，
    只对有金额/幅度或重大事项关键词的事件开火（否则告警洪水）。
    """

    rule_id = "R1"

    @staticmethod
    def _is_material(ev) -> tuple[bool, str]:
        p = ev.properties
        title = p.get("title", "")
        # B2 复合标题拆分：含例行词的标题先按"暨/、/，"切子句——任一子句含重大事项关键词
        # 且无例行词即视为实质（案例：三环"回购完成结果暨董事会决议公告"曾被整体误杀）。
        # 无重大事项词的标题，含例行词直接过滤。
        clauses = [c for c in re.split(r"[暨、，,]|——|－", title) if c]
        if any(w in title for w in _ROUTINE):
            if not any(any(w in c for w in _MATERIAL_POSITIVE + _MATERIAL_NEGATIVE)
                       and not any(r in c for r in _ROUTINE) for c in clauses):
                return False, "中性"
        if p.get("amount_yi") or p.get("pct_change"):
            return True, "利好" if (p.get("pct_change") or 1) > 0 else "利空"
        if any(w in title for w in _MATERIAL_NEGATIVE):
            return True, "利空"
        if any(w in title for w in _MATERIAL_POSITIVE):
            return True, "利好"
        return p.get("event_type") != "news", "中性"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            material, direction = self._is_material(ev)
            if not material:
                continue
            mentioned = _event_companies(store, ev.instance_id)
            for cid in mentioned:
                suppliers, customers = _neighbors(store, cid)
                chain_bits = [f"{_name(store, cid)}（直接命中）"]
                chain_bits += [f"← 上游 {_name(store, s)}" for s in suppliers]
                chain_bits += [f"→ 下游 {_name(store, c)}" for c in customers]
                hits.append(RuleHit(
                    rule_id=self.rule_id,
                    subject_id=cid,
                    direction=direction,
                    summary=(
                        f"[R1] {ev.properties.get('title', '')} 直接命中 {_name(store, cid)}；"
                        f"一阶联动：上游 {[_name(store, s) for s in suppliers]}、"
                        f"下游 {[_name(store, c) for c in customers]}"
                    ),
                    evidence={
                        "event_id": ev.instance_id,
                        "suppliers": suppliers, "customers": customers,
                    },
                    chain_path=" ".join(chain_bits),
                ))
        return hits


class TenderPropagationRule:
    """R2 招标传导：大额招标 → 招标方 + 供应商（扩产订单预期）+ 组件上游。"""

    rule_id = "R2"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for tender in store.search("Tender"):
            p = tender.properties
            if (p.get("amount_yi") or 0) < TENDER_AMOUNT_THRESHOLD_YI:
                continue
            issuers = [c.instance_id for c in store.get_linked(tender.instance_id, "tender_issued_by")]
            for issuer in issuers:
                suppliers, _ = _neighbors(store, issuer)
                chain = f"{_name(store, issuer)}（招标方） ← 供应商 {[ _name(store, s) for s in suppliers ]}"
                hits.append(RuleHit(
                    rule_id=self.rule_id, subject_id=issuer, direction="利好",
                    summary=(f"[R2] {_name(store, issuer)} 大额招标 {p['amount_yi']:.1f} 亿元"
                             f"（{p.get('sector', '')}）：招标方扩产信号，供应商订单预期"),
                    evidence={"tender_id": tender.instance_id,
                              "event_id": p.get("event_id") or "",
                              "amount_yi": p["amount_yi"],
                              "suppliers": suppliers},
                    chain_path=chain,
                ))
                for s in suppliers:  # 供应商是传导的第二落点
                    hits.append(RuleHit(
                        rule_id=self.rule_id, subject_id=s, direction="利好",
                        summary=(f"[R2] {_name(store, s)} 为 {_name(store, issuer)} 供应商，"
                                 f"受益于其 {p['amount_yi']:.1f} 亿元招标的扩产订单预期"),
                        evidence={"tender_id": tender.instance_id,
                                  "event_id": p.get("event_id") or "", "via": issuer},
                        chain_path=f"{_name(store, issuer)} -招标→ {_name(store, s)}（供货关系）",
                    ))
        return hits


class ProspectusWatchRule:
    """R3 招股书新玩家：招股书事件中的公司若与链上组件重叠，标记竞争/入链候选。"""

    rule_id = "R3"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            if ev.properties.get("event_type") != "prospectus":
                continue
            for cid in _event_companies(store, ev.instance_id):
                co = store.get(cid)
                if not co:
                    continue
                # 该公司生产什么组件？与谁竞争？
                comps = [c for c in store.get_linked(cid, "produces")]
                comp_names = [c.properties.get("name", "") for c in comps]
                rivals = []
                for c in comps:
                    for other in store.search("Company"):
                        if other.instance_id != cid and c.instance_id in [
                            x.instance_id for x in store.get_linked(other.instance_id, "produces")
                        ]:
                            rivals.append(other.instance_id)
                rivals = sorted(set(rivals))
                listed = co.properties.get("listed", True)
                hits.append(RuleHit(
                    rule_id=self.rule_id, subject_id=cid,
                    direction="利空" if rivals else "中性",
                    summary=(
                        f"[R3] 招股书事件：{_name(store, cid)}{'（链外新玩家）' if not listed else ''}，"
                        f"主营重叠组件 {comp_names}，链上在位者 {[ _name(store, r) for r in rivals ]} 面临份额重估"
                    ),
                    evidence={"event_id": ev.instance_id, "components": comp_names, "rivals": rivals},
                    chain_path=f"{_name(store, cid)} -招股书→ 组件 {comp_names} ←在位者- {[ _name(store, r) for r in rivals ]}",
                ))
        return hits


EARNINGS_SURPRISE_PCT = 30.0   # R4：业绩超预期幅度阈值（%）


class EarningsSurpriseRule:
    """R4 业绩超预期传导：业绩大增 → 公司利好 + 同组件同行（行业景气佐证）。

    案例来源：光模块 2025–2026 业绩预告季的真实传导（中际旭创/新易盛联动）。
    """

    rule_id = "R4"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            p = ev.properties
            pct = p.get("pct_change")
            if p.get("event_type") != "earnings" or pct is None or abs(pct) < EARNINGS_SURPRISE_PCT:
                continue
            direction = "利好" if pct > 0 else "利空"
            for cid in _event_companies(store, ev.instance_id):
                comps = [c for c in store.get_linked(cid, "produces")]
                peers = sorted({
                    o.instance_id for c in comps for o in store.search("Company")
                    if o.instance_id != cid
                    and c.instance_id in [x.instance_id for x in store.get_linked(o.instance_id, "produces")]
                })
                hits.append(RuleHit(
                    rule_id=self.rule_id, subject_id=cid, direction=direction,
                    summary=(f"[R4] {_name(store, cid)} 业绩变动 {pct:+.0f}%（超 {EARNINGS_SURPRISE_PCT:.0f}% 阈值）"),
                    evidence={"event_id": ev.instance_id, "pct_change": pct, "peers": peers},
                    chain_path=f"{_name(store, cid)}（业绩{pct:+.0f}%）",
                ))
                for peer in peers:
                    hits.append(RuleHit(
                        rule_id=self.rule_id, subject_id=peer, direction=direction,
                        summary=(f"[R4] 同组件（{[c.properties.get('name') for c in comps]}）公司 "
                                 f"{_name(store, cid)} 业绩 {pct:+.0f}%，{_name(store, peer)} 同环节景气佐证"),
                        evidence={"event_id": ev.instance_id, "via": cid},
                        chain_path=f"{_name(store, cid)} -业绩{ pct:+.0f}%→ 同组件景气 → {_name(store, peer)}",
                    ))
        return hits


class HoldingReductionRule:
    """R5 大额减持预警：公告含"减持" → 标的公司利空（筹码面）。

    案例来源：高位科技股减持公告对情绪的压制是 A 股常态。
    """

    rule_id = "R5"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            if "减持" not in (ev.properties.get("title", "") + ev.properties.get("summary", "")):
                continue
            if "增持" in ev.properties.get("title", "") and "减持" not in ev.properties.get("title", ""):
                continue
            for cid in _event_companies(store, ev.instance_id):
                hits.append(RuleHit(
                    rule_id=self.rule_id, subject_id=cid, direction="利空",
                    summary=f"[R5] {_name(store, cid)} 出现减持公告：{ev.properties.get('title','')}",
                    evidence={"event_id": ev.instance_id},
                    chain_path=f"减持公告 → {_name(store, cid)}（筹码面压力）",
                ))
        return hits


_PRICE_KEYWORDS = {
    "光模块": "C-OPT", "封装测试": "C-PKG", "封测": "C-PKG", "存储": "C-HBM",
    "晶圆": "C-FOUNDRY", "基膜": "C-BOPET", "离型膜": "C-RELEASE",
    "光学胶": "C-OCA", "胶粘": "C-ADHESIVE", "MLCC": "C-MLCC", "硅片": "C-SILICON",
}


class PriceChangeRule:
    """R6 涨价/降价传导：价格函事件命中组件 → 生产者利好、下游使用者利空（涨价）；降价反向。

    案例驱动：材料行业涨价函是常态事件（基膜/树脂/光模块涨价），
    对锚点材料商，"卖的东西涨"与"买的东西涨"方向相反，必须按图谱角色判定。
    """

    rule_id = "R6"

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            title = ev.properties.get("title", "") + ev.properties.get("summary", "")
            up = any(w in title for w in ("涨价", "提价", "上调"))
            down = any(w in title for w in ("降价", "下调"))
            if not (up or down):
                continue
            matched = {c for kw, c in _PRICE_KEYWORDS.items() if kw in title}
            if not matched:
                continue
            for comp_id in matched:
                comp = store.get(comp_id)
                if not comp:
                    continue
                cname = comp.properties.get("name", comp_id)
                # 生产者（卖价上调 → 利好/下调 → 利空）
                producers = [c.instance_id for c in store.search("Company")
                             if comp_id in [x.instance_id for x in store.get_linked(c.instance_id, "produces")]]
                # 使用者（该组件下游：谁买这个组件生产）——produces 其产品 upstream_of 该组件
                users = [c.instance_id for c in store.search("Company")
                         if any(comp_id in [u.instance_id for u in store.get_linked(p.instance_id, "upstream_of")]
                                for p in store.get_linked(c.instance_id, "produces"))]
                for cid in producers:
                    hits.append(RuleHit(
                        rule_id=self.rule_id, subject_id=cid,
                        direction="利好" if up else "利空",
                        summary=(f"[R6] {cname}{'涨价' if up else '降价'}：{_name(store, cid)} 为生产者，"
                                 f"{'售价端受益' if up else '售价端承压'}"),
                        evidence={"event_id": ev.instance_id, "component": comp_id, "role": "producer"},
                        chain_path=f"{cname}{'↑' if up else '↓'} → 生产者 {_name(store, cid)}",
                    ))
                for cid in users:
                    hits.append(RuleHit(
                        rule_id=self.rule_id, subject_id=cid,
                        direction="利空" if up else "利好",
                        summary=(f"[R6] {cname}{'涨价' if up else '降价'}：{_name(store, cid)} 为下游使用者，"
                                 f"{'成本端承压' if up else '成本端受益'}"),
                        evidence={"event_id": ev.instance_id, "component": comp_id, "role": "consumer"},
                        chain_path=f"{cname}{'↑' if up else '↓'} → 下游使用 {_name(store, cid)}",
                    ))
        return hits


class DownstreamExpansionRule:
    """R7 下游扩产传导：公司扩产/投产/新增产能 → 其供应商获得需求拉动。

    案例驱动：示例新材 BOPET 基膜扩产（对上游是采购拉动？不——示例新材自产基膜）；
    更典型的：MLCC 厂扩产 → 离型膜需求拉动（示例新材/洁美）。
    """

    rule_id = "R7"
    _KWS = ["扩产", "投产", "新增产能", "产能扩张", "扩建", "增产", "投资建设", "新建"]

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits = []
        for ev in store.search("Event"):
            if not any(k in ev.properties.get("title", "") for k in self._KWS):
                continue
            for cid in _event_companies(store, ev.instance_id):
                suppliers, _ = _neighbors(store, cid)
                for s in suppliers:
                    hits.append(RuleHit(
                        rule_id=self.rule_id, subject_id=s, direction="利好",
                        summary=(f"[R7] {_name(store, cid)} 扩产（{ev.properties.get('title','')[:30]}…）："
                                 f"{_name(store, s)} 作为供应商获需求拉动"),
                        evidence={"event_id": ev.instance_id, "via": cid},
                        chain_path=f"{_name(store, cid)} 扩产 → 采购需求 → 供应商 {_name(store, s)}",
                    ))
        return hits


ALL_RULES = [
    DirectImpactRule(), TenderPropagationRule(), ProspectusWatchRule(),
    EarningsSurpriseRule(), HoldingReductionRule(), PriceChangeRule(),
    DownstreamExpansionRule(),
]
