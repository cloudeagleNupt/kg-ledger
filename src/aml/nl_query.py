"""Natural-language query interface — schema-constrained, hallucination-proof.

Same pattern as AEGIS's NL→Cypher pipeline: the LLM first reads the ontology
schema (the "instruction manual"), then emits a **structured query spec** in a
small JSON DSL — never free-form code. The spec is validated against the
ontology before execution: unknown object types, properties or link types are
rejected, so a hallucinated schema element can never reach the data.

Spec DSL::

    {
      "start_type": "Account",                 # required, must be an ObjectType
      "filters": {"flagged": true,             # property = value (equality)
                  "amount": {"$gte": 500000}}, # or operator dict
      "steps": [                               # optional link navigations
        {"link": "account_uses_device"},                     # forward
        {"link": "account_uses_device", "direction": "reverse"},
      ],
      "limit": 20
    }

Supported operators: ``$gte`` ``$lte`` ``$gt`` ``$lt`` ``$contains`` ``$ne``.
"""

import json
import re
from dataclasses import dataclass, field

from foundry_ontology.core.ontology import Ontology
from foundry_ontology.engine.object_store import ObjectInstance, ObjectStore

from aml.llm import LLMClient

_OPERATORS = ("$gte", "$lte", "$gt", "$lt", "$contains", "$ne")


@dataclass
class NLQueryResult:
    question: str
    spec: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    result_ids: list[str] = field(default_factory=list)
    answer: str = ""


# ---------------------------------------------------------------------------
# Schema description — the LLM reads this before generating anything
# ---------------------------------------------------------------------------


def describe_schema(ontology: Ontology) -> str:
    lines = ["# 本体 Schema（唯一可信来源）", "## 对象类型"]
    for ot in ontology.object_types.values():
        props = "、".join(
            f"{p.name}({p.property_type.value}{'，主键' if p.is_primary_key else ''})"
            for p in ot.properties.values()
        )
        lines.append(f"- {ot.type_id} {ot.display_name}：{props}")
    lines.append("## 关系类型（source → target）")
    for lt in ontology.link_types.values():
        lines.append(f"- {lt.link_id} {lt.display_name}：{lt.source_type} → {lt.target_type}")
    return "\n".join(lines)


DSL_DOC = """\
你只输出一个 JSON 查询规格，不要输出其他内容。格式：
{
  "start_type": "<对象类型ID，必须存在于 Schema>",
  "filters": {"<属性名>": <值> 或 {"$gte|$lte|$gt|$lt|$contains|$ne": <值>}},
  "steps": [{"link": "<关系类型ID>", "direction": "forward|reverse(默认forward)",
             "filters": {同上}}],
  "limit": <整数，默认20>
}
约束：start_type、属性名、关系类型ID必须逐字来自 Schema，禁止编造。"""


# ---------------------------------------------------------------------------
# Validation & execution
# ---------------------------------------------------------------------------


def validate_spec(ontology: Ontology, spec: dict) -> list[str]:
    errors: list[str] = []
    start = spec.get("start_type")
    if start not in ontology.object_types:
        return [f"未知对象类型: {start!r}（允许值：{sorted(ontology.object_types)}）"]

    def check_filters(type_id: str, filters: dict, where: str) -> None:
        ot = ontology.object_types[type_id]
        for prop, cond in filters.items():
            if prop not in ot.properties:
                errors.append(f"{where}: 类型 {type_id} 不存在属性 {prop!r}")
            if isinstance(cond, dict):
                bad = [op for op in cond if op not in _OPERATORS]
                if bad:
                    errors.append(f"{where}: 不支持的运算符 {bad}")

    check_filters(start, spec.get("filters", {}), "filters")
    current = start
    for i, step in enumerate(spec.get("steps", [])):
        link = step.get("link")
        lt = ontology.link_types.get(link)
        direction = step.get("direction", "forward")
        if lt is None:
            errors.append(f"steps[{i}]: 未知关系类型: {link!r}")
            continue
        if direction == "forward":
            if lt.source_type != current:
                errors.append(f"steps[{i}]: 关系 {link} 的源类型是 {lt.source_type}，不能从 {current} 正向导航")
                continue
            current = lt.target_type
        elif direction == "reverse":
            if lt.target_type != current:
                errors.append(f"steps[{i}]: 关系 {link} 的目标类型是 {lt.target_type}，不能从 {current} 反向导航")
                continue
            current = lt.source_type
        else:
            errors.append(f"steps[{i}]: direction 只能是 forward/reverse")
            continue
        check_filters(current, step.get("filters", {}), f"steps[{i}].filters")
    return errors


def _match(props: dict, filters: dict) -> bool:
    for prop, cond in filters.items():
        val = props.get(prop)
        if isinstance(cond, dict):
            for op, expected in cond.items():
                if op == "$gte" and not (val is not None and val >= expected):
                    return False
                if op == "$lte" and not (val is not None and val <= expected):
                    return False
                if op == "$gt" and not (val is not None and val > expected):
                    return False
                if op == "$lt" and not (val is not None and val < expected):
                    return False
                if op == "$ne" and not (val != expected):
                    return False
                if op == "$contains" and not (val is not None and str(expected) in str(val)):
                    return False
        elif val != cond:
            return False
    return True


def _reverse_linked(store: ObjectStore, target_id: str, link_type: str) -> list[ObjectInstance]:
    lt = store.ontology.link_types[link_type]
    out = []
    for src in store.search(lt.source_type):
        if target_id in [t.instance_id for t in store.get_linked(src.instance_id, link_type)]:
            out.append(src)
    return out


def execute_spec(store: ObjectStore, spec: dict, default_limit: int = 20) -> list[ObjectInstance]:
    """Execute a validated spec. Call ``validate_spec`` first."""
    items = [
        inst for inst in store.search(spec["start_type"])
        if _match(inst.properties, spec.get("filters", {}))
    ]
    for step in spec.get("steps", []):
        link = step.get("link")
        direction = step.get("direction", "forward")
        filters = step.get("filters", {})
        seen: dict[str, ObjectInstance] = {}
        for inst in items:
            if direction == "forward":
                linked = store.get_linked(inst.instance_id, link)
            else:
                linked = _reverse_linked(store, inst.instance_id, link)
            for tgt in linked:
                if tgt.instance_id not in seen and _match(tgt.properties, filters):
                    seen[tgt.instance_id] = tgt
        items = list(seen.values())
    limit = int(spec.get("limit", default_limit))
    return sorted(items, key=lambda i: i.instance_id)[:limit]


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------


def _render_answer(store: ObjectStore, results: list[ObjectInstance]) -> str:
    if not results:
        return "查询完成：无匹配对象。"
    labels = []
    for inst in results:
        name = inst.properties.get("name")
        labels.append(f"{name}({inst.instance_id})" if name else inst.instance_id)
    return f"查询到 {len(results)} 个对象：" + "、".join(labels)


def ask(ontology: Ontology, store: ObjectStore, llm: LLMClient, question: str) -> NLQueryResult:
    """LLM proposes a spec → ontology validates → engine executes."""
    result = NLQueryResult(question=question)
    spec = llm.generate_query_spec(question, describe_schema(ontology), DSL_DOC)
    if not isinstance(spec, dict) or "error" in spec:
        result.errors = [str(spec.get("error", "LLM 未能生成查询规格")) if isinstance(spec, dict) else "LLM 未能生成查询规格"]
        result.answer = "无法解析该问题。"
        return result
    result.spec = spec
    result.errors = validate_spec(ontology, spec)
    if result.errors:
        result.answer = "查询规格未通过 Schema 校验（已拦截）：" + "；".join(result.errors)
        return result
    found = execute_spec(store, spec)
    result.result_ids = [i.instance_id for i in found]
    result.answer = _render_answer(store, found)
    return result
