"""知识库加载器：kb 目录（graph/*.json + rules/rules.json）→ 图谱对象 + 声明式规则。

知识库是数据，不是代码：实体图谱与股票专属规则全部文件化维护，
加载器负责把它们物化进 ObjectStore 并解释执行 KeywordRule。
"""

import json
from pathlib import Path

from foundry_ontology.engine.object_store import ObjectStore

from icg.rules import RuleHit, _event_companies, _name, _neighbors


def load_kb_graph(store: ObjectStore, kb_dir: str | Path) -> None:
    """载入 kb/graph/*.json（幂等）。返回锚点 company_id。"""
    kb_dir = Path(kb_dir) / "graph"
    for c in json.loads((kb_dir / "companies.json").read_text(encoding="utf-8")):
        if not store.get(c["company_id"]):
            store.create("Company", {
                "company_id": c["company_id"], "name": c["name"],
                "ticker": c.get("ticker", ""), "exchange": c.get("exchange", ""),
                "sector": c.get("sector", ""), "listed": bool(c.get("listed", True)),
            }, created_by="kb")
    for c in json.loads((kb_dir / "components.json").read_text(encoding="utf-8")):
        if not store.get(c["component_id"]):
            store.create("Component", {
                "component_id": c["component_id"], "name": c["name"],
                "category": c.get("category", ""),
            }, created_by="kb")
    rel = json.loads((kb_dir / "relations.json").read_text(encoding="utf-8"))
    for a, b in rel.get("upstream_of", []):
        store.create_link("upstream_of", a, b)
    for a, b in rel.get("produces", []):
        store.create_link("produces", a, b)
    for a, b in rel.get("supplies_to", []):
        store.create_link("supplies_to", a, b)
    for a, b in rel.get("competes_with", []):
        store.create_link("competes_with", a, b)
        store.create_link("competes_with", b, a)


def kb_anchor_id(kb_dir: str | Path) -> str:
    meta = json.loads((Path(kb_dir) / "kb.json").read_text(encoding="utf-8"))
    return meta["anchor"]["company_id"]


class KeywordRulesFromKb:
    """解释执行 kb/rules/rules.json 中的声明式规则（KeywordRule v1）。"""

    def __init__(self, kb_dir: str | Path):
        self.kb_dir = Path(kb_dir)
        doc = json.loads((self.kb_dir / "rules" / "rules.json").read_text(encoding="utf-8"))
        self.anchor = kb_anchor_id(kb_dir)
        self.rules = [r for r in doc.get("rules", []) if r.get("enabled", True)]

    def evaluate(self, store: ObjectStore) -> list[RuleHit]:
        hits: list[RuleHit] = []
        for ev in store.search("Event"):
            title = ev.properties.get("title", "")
            mentioned = _event_companies(store, ev.instance_id)
            for rule in self.rules:
                trig = rule.get("trigger", {})
                if trig.get("title_any") and not any(k in title for k in trig["title_any"]):
                    continue
                if trig.get("not_title_any") and any(k in title for k in trig["not_title_any"]):
                    continue
                subjects = list(mentioned)
                if trig.get("anchor_only") and self.anchor not in subjects:
                    continue
                if trig.get("company_ids"):
                    subjects = [c for c in subjects if c in set(trig["company_ids"])]
                for cid in subjects:
                    hits.append(self._hit(store, rule, ev, cid))
                    # 传导落点
                    for mode in rule.get("propagate", []):
                        if mode == "suppliers":
                            for s in _neighbors(store, cid)[0]:
                                hits.append(self._hit(store, rule, ev, s, via=cid))
                        elif mode == "anchor_supplies":
                            for co in store.search("Company"):
                                if cid in [t.instance_id for t in store.get_linked(co.instance_id, "supplies_to")]:
                                    hits.append(self._hit(store, rule, ev, co.instance_id, via=cid))
        return hits

    def _hit(self, store: ObjectStore, rule: dict, ev, cid: str, via: str | None = None) -> RuleHit:
        base = f"[{rule['rule_id']}] {rule['name']}"
        if via:
            summary = f"{base}：{_name(store, cid)} 受 {_name(store, via)}（{ev.properties.get('title','')[:26]}…）传导"
            chain = f"{_name(store, via)} -{rule['name']}→ {_name(store, cid)}"
        else:
            summary = f"{base}：{_name(store, cid)}（{ev.properties.get('title','')[:34]}…）"
            chain = f"{ev.properties.get('title','')[:20]}… → {_name(store, cid)}"
        return RuleHit(
            rule_id=rule["rule_id"], subject_id=cid,
            direction=rule.get("direction", "中性"), summary=summary,
            evidence={"event_id": ev.instance_id, "kb_rule": rule["rule_id"],
                              "via": via, "case": rule.get("case", "")},
            chain_path=chain,
        )


def load_kb_rules(kb_dir: str | Path) -> list:
    """返回可作为规则对象使用的列表（供 ALL_RULES 合并）。"""
    return [KeywordRulesFromKb(kb_dir)]
