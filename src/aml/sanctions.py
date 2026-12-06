"""Sanctions-network evaluation on REAL public data (OpenSanctions).

Scenario: 制裁名单穿透筛查 — multi-hop questions over the UN Security Council
and EU FSF sanctions lists (downloaded daily-updated snapshots into
``data/sanctions/``). Ground truth is derived deterministically from the graph,
so accuracy is measurable without human labeling.

Two answering arms are compared on the same questions:

- **纯 LLM（RAG 式）**: the model only sees the raw NDJSON records that
  name-retrieval finds for the question's anchor entities — mirroring how a
  plain LLM+RAG system operates over 19k records. Multi-hop structure is
  invisible to it unless every linked record happens to be retrieved.
- **LLM+本体**: the model emits one small tool-call JSON; deterministic graph
  tools compute the answer from the ontology. Cheap and graph-exact.

Cost is reported as prompt characters (≈ tokens/4) per question; the
"full-context feasibility" line shows what the plain LLM would need in
context to even *see* all relevant records.

OpenSanctions data: © OpenSanctions contributors, used with attribution;
commercial use requires their license.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from foundry_ontology.engine.object_store import ObjectStore

from aml.graph_analysis import all_shortest_paths, render_path
from aml.llm import LLMClient, default_client
from aml.ontology_def import build_ontology

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "sanctions"
DEFAULT_FILES = ["un_sc_sanctions.ftm.json", "eu_fsf.ftm.json"]

# ---------------------------------------------------------------------------
# Ingestion: OpenSanctions FtM NDJSON -> ontology objects
# ---------------------------------------------------------------------------


def load_sanctions(store: ObjectStore, files: list[str] | None = None) -> dict:
    """Load OpenSanctions entities into the ontology.

    Address objects reuse OpenSanctions' own deduplicated address ids, so
    shared-address structure in the real data is preserved 1:1.
    Returns stats including ``raw_index`` (entity id -> raw NDJSON line) used
    by the plain-LLM arm's retrieval simulation.
    """
    files = files or DEFAULT_FILES
    stats = {"Person": 0, "Company": 0, "Address": 0, "links": 0}
    raw_index: dict[str, str] = {}
    entities: list[tuple[dict, str]] = []

    for fname in files:
        path = DATA_DIR / fname
        if not path.is_file():
            raise FileNotFoundError(f"sanctions data missing: {path} (run the download step first)")
        dataset = fname.split(".")[0]
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                e = json.loads(line)
                entities.append((e, dataset))
                raw_index[e["id"]] = line.strip()

    # pass 1: addresses
    for e, dataset in entities:
        if e["schema"] != "Address":
            continue
        props = e["properties"]
        store.create("Address", {
            "address_id": e["id"],
            "detail": e.get("caption", e["id"]),
            "is_virtual": False,
            "country": (props.get("country") or [""])[0],
        }, created_by=f"opensanctions:{dataset}")
        stats["Address"] += 1

    # pass 2: persons & organizations + address links
    for e, dataset in entities:
        schema, props = e["schema"], e["properties"]
        if schema not in ("Person", "LegalEntity", "Organization"):
            continue
        program = props.get("programId") or props.get("program") or []
        name = (props.get("name") or [e.get("caption", e["id"])])[0]
        if schema == "Person":
            store.create("Person", {
                "person_id": e["id"], "name": name,
                "nationality": (props.get("nationality") or props.get("country") or [""])[0],
                "birth_date": (props.get("birthDate") or [""])[0],
                "sanction_program": ",".join(program),
                "source_dataset": dataset,
            }, created_by=f"opensanctions:{dataset}")
            link_type = "person_registered_at"
            stats["Person"] += 1
        else:
            store.create("Company", {
                "company_id": e["id"], "name": name,
                "sanction_program": ",".join(program),
                "source_dataset": dataset,
            }, created_by=f"opensanctions:{dataset}")
            link_type = "company_registered_at"
            stats["Company"] += 1
        for addr_id in props.get("addressEntity", []):
            if store.create_link(link_type, e["id"], addr_id):
                stats["links"] += 1

    stats["raw_index"] = raw_index
    return stats


# ---------------------------------------------------------------------------
# Ontology tools exposed to the LLM+本体 arm (Palantir Function style)
# ---------------------------------------------------------------------------


def _entity_links(store: ObjectStore, entity_id: str) -> list[str]:
    out = []
    for lt in ("person_registered_at", "company_registered_at"):
        out.extend(a.instance_id for a in store.get_linked(entity_id, lt))
    return out


def _entities_at_address(store: ObjectStore, address_id: str) -> list[str]:
    members = []
    for type_id, lt in (("Person", "person_registered_at"), ("Company", "company_registered_at")):
        for ent in store.search(type_id):
            if address_id in [a.instance_id for a in store.get_linked(ent.instance_id, lt)]:
                members.append(ent.instance_id)
    return sorted(members)


def _name_of(store: ObjectStore, entity_id: str) -> str:
    inst = store.get(entity_id)
    return inst.properties.get("name", entity_id) if inst else entity_id


TOOLS = {
    "find_entity": {
        "doc": "按名称查找实体ID（名称与ID的解析）。参数: name",
        "run": lambda store, name: [
            e.instance_id
            for t in ("Person", "Company") for e in store.search(t)
            if name.strip().upper() in e.properties.get("name", "").upper()
        ][:10] or "未找到",
    },
    "sanction_program": {
        "doc": "查询实体所属制裁项目。参数: entity_id",
        "run": lambda store, entity_id: (store.get(entity_id).properties.get("sanction_program") or "未列入")
        if store.get(entity_id) else "实体不存在",
    },
    "shared_address_entities": {
        "doc": "列出与实体共用登记地址的其他实体（名称）。参数: entity_id",
        "run": lambda store, entity_id: sorted({
            _name_of(store, m)
            for addr in _entity_links(store, entity_id)
            for m in _entities_at_address(store, addr)
            if m != entity_id
        }),
    },
    "count_at_address": {
        "doc": "统计登记在某地址上的实体数量。参数: address_id",
        "run": lambda store, address_id: len(_entities_at_address(store, address_id)),
    },
    "connection_path": {
        "doc": "判断两个实体间是否存在不超过4跳的关联路径（经共用地址）。参数: id_a, id_b",
        "run": lambda store, id_a, id_b: (
            lambda paths: f"是，{min(len(p) for p in paths)} 跳：{render_path(store, min(paths, key=len))}" if paths else "否"
        )(all_shortest_paths(store, id_a, id_b, max_depth=4)),
    },
}

TOOL_DOCS = "可用工具（输出 JSON：{\"tool\": <名称>, \"params\": {...}}）：\n" + "\n".join(
    f"- {name}: {t['doc']}" for name, t in TOOLS.items()
)


# ---------------------------------------------------------------------------
# Question generation — ground truth computed from the graph
# ---------------------------------------------------------------------------


@dataclass
class Question:
    qtype: str                 # T1 名单归属 / T2 共用地址 / T3 关联路径 / T4 地址计数
    text: str
    ground_truth: str
    tool_call: dict
    context_ids: list[str] = field(default_factory=list)  # anchor entities for RAG retrieval


def generate_questions(store: ObjectStore) -> list[Question]:
    questions: list[Question] = []

    # shared addresses (>= 2 member entities), deterministic order
    addr_members: dict[str, list[str]] = {}
    for addr in store.search("Address"):
        members = _entities_at_address(store, addr.instance_id)
        if len(members) >= 2:
            addr_members[addr.instance_id] = members
    shared = sorted(addr_members)

    # T2 共用地址
    for addr_id in shared[:10]:
        anchor = addr_members[addr_id][0]
        others = sorted(_name_of(store, m) for m in addr_members[addr_id] if m != anchor)
        questions.append(Question(
            qtype="T2",
            text=f"与 {_name_of(store, anchor)}（{anchor}）共用登记地址的实体有哪些？",
            ground_truth="、".join(others),
            tool_call={"tool": "shared_address_entities", "params": {"entity_id": anchor}},
            context_ids=[anchor],
        ))

    # T4 地址计数
    for addr_id in shared[:5]:
        caption = store.get(addr_id).properties["detail"]
        questions.append(Question(
            qtype="T4",
            text=f"登记在地址「{caption}」（{addr_id}）上的实体共有多少个？",
            ground_truth=str(len(addr_members[addr_id])),
            tool_call={"tool": "count_at_address", "params": {"address_id": addr_id}},
            context_ids=[addr_id],
        ))

    # T3 关联路径（5 正例 + 5 反例）
    positives = 0
    for addr_id in shared:
        if positives >= 5:
            break
        members = addr_members[addr_id]
        a, b = members[0], members[-1]
        questions.append(Question(
            qtype="T3",
            text=f"{_name_of(store, a)}（{a}）与 {_name_of(store, b)}（{b}）之间是否存在关联路径？",
            ground_truth="是",
            tool_call={"tool": "connection_path", "params": {"id_a": a, "id_b": b}},
            context_ids=[a, b],
        ))
        positives += 1
    negatives = 0
    for i, addr_a in enumerate(shared):
        if negatives >= 5:
            break
        for addr_b in shared[i + 1:]:
            if negatives >= 5:
                break
            a, b = addr_members[addr_a][0], addr_members[addr_b][-1]
            if not all_shortest_paths(store, a, b, max_depth=4):
                questions.append(Question(
                    qtype="T3",
                    text=f"{_name_of(store, a)}（{a}）与 {_name_of(store, b)}（{b}）之间是否存在关联路径？",
                    ground_truth="否",
                    tool_call={"tool": "connection_path", "params": {"id_a": a, "id_b": b}},
                    context_ids=[a, b],
                ))
                negatives += 1

    # T1 名单归属（单记录基线题）
    listed = [
        e for t in ("Person", "Company") for e in store.search(t)
        if e.properties.get("sanction_program")
    ][:10]
    for ent in sorted(listed, key=lambda x: x.instance_id):
        questions.append(Question(
            qtype="T1",
            text=f"{ent.properties['name']}（{ent.instance_id}）属于哪个制裁项目？",
            ground_truth=ent.properties["sanction_program"],
            tool_call={"tool": "sanction_program", "params": {"entity_id": ent.instance_id}},
            context_ids=[ent.instance_id],
        ))
    return questions


# ---------------------------------------------------------------------------
# The two answering arms
# ---------------------------------------------------------------------------


def _mock_plain_answer(q: Question, retrieved: list[str]) -> str:
    """Offline stand-in for a plain LLM: can only use what retrieval surfaced."""
    if q.qtype == "T1":
        programs = set()
        for line in retrieved:
            programs.update(re.findall(r'"(?:programId|program)":\s*\["([^"]+)"', line))
        return "、".join(sorted(programs)) if programs else "记录中未找到制裁项目信息"
    if q.qtype == "T2":
        return "检索到的记录中未发现与该实体共用地址的其他实体。"
    if q.qtype == "T3":
        return "否"
    if q.qtype == "T4":
        return str(len(retrieved))
    return ""


def answer_plain(store: ObjectStore, llm: LLMClient, q: Question, raw_index: dict[str, str]) -> tuple[str, int]:
    """纯 LLM（RAG 式）：只有名称检索能命中的原始记录进入上下文。"""
    retrieved = [raw_index[cid] for cid in q.context_ids if cid in raw_index]
    prompt = "以下是检索到的制裁名单原始记录：\n" + "\n".join(retrieved) + f"\n\n问题：{q.text}\n请只根据以上记录回答。"
    try:
        answer = llm.complete("你只根据给定的记录回答问题，不得使用记录外的知识。", prompt)
    except NotImplementedError:
        answer = _mock_plain_answer(q, retrieved)
    return answer, len(prompt)


def answer_with_ontology(store: ObjectStore, llm: LLMClient, q: Question) -> tuple[str, int]:
    """LLM+本体：LLM 输出一次小型工具调用 JSON，图谱工具确定性作答。"""
    prompt = f"{TOOL_DOCS}\n\n问题：{q.text}\n只输出工具调用 JSON。"
    try:
        out = llm.complete("你是本体工具调用生成器。", prompt)
        m = re.search(r"\{.*\}", out, re.S)
        call = json.loads(m.group(0)) if m else {}
    except NotImplementedError:
        call = q.tool_call  # offline mock: deterministic correct tool dispatch
    tool = TOOLS.get(call.get("tool", ""))
    if tool is None:
        return f"工具调用无效: {call.get('tool')}", len(prompt)
    try:
        result = tool["run"](store, **call.get("params", {}))
    except Exception as exc:  # bad params from a real LLM — counted as failure
        return f"工具执行失败: {exc}", len(prompt)
    if isinstance(result, list):
        return "、".join(result) if result else "无", len(prompt)
    return str(result), len(prompt)


# ---------------------------------------------------------------------------
# Grading & cost
# ---------------------------------------------------------------------------


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).upper()


def grade(q: Question, answer: str) -> bool:
    gt = q.ground_truth
    if q.qtype == "T1":
        return _norm(gt) in _norm(answer)
    if q.qtype == "T2":
        return all(_norm(name) in _norm(answer) for name in gt.split("、") if name)
    if q.qtype == "T3":
        if gt == "是":
            return ("是" in answer or "存在" in answer) and "不存在" not in answer and "否" not in answer[:2]
        return "否" in answer or "不存在" in answer or "无关联" in answer
    if q.qtype == "T4":
        return gt in re.findall(r"\d+", answer)
    return False


def run_sanctions_eval(llm: LLMClient | None = None, write_json: bool = True) -> dict:
    llm = llm or default_client()
    store = ObjectStore(build_ontology())
    stats = load_sanctions(store)
    raw_index = stats.pop("raw_index")
    full_context_chars = sum(len(v) for v in raw_index.values())

    questions = generate_questions(store)
    per_type: dict[str, dict[str, list[bool]]] = {}
    cost = {"plain": 0, "ontology": 0}
    real_tokens = {"plain": 0, "ontology": 0}  # actual billed tokens when using a real API
    details = []
    for q in questions:
        ans_plain, c_plain = answer_plain(store, llm, q, raw_index)
        real_tokens["plain"] += int(getattr(llm, "last_usage", {}).get("prompt_tokens") or 0)
        ans_onto, c_onto = answer_with_ontology(store, llm, q)
        real_tokens["ontology"] += int(getattr(llm, "last_usage", {}).get("prompt_tokens") or 0)
        g_plain, g_onto = grade(q, ans_plain), grade(q, ans_onto)
        per_type.setdefault(q.qtype, {"plain": [], "ontology": []})
        per_type[q.qtype]["plain"].append(g_plain)
        per_type[q.qtype]["ontology"].append(g_onto)
        cost["plain"] += c_plain
        cost["ontology"] += c_onto
        details.append({
            "qtype": q.qtype, "question": q.text, "ground_truth": q.ground_truth,
            "plain_answer": ans_plain[:200], "plain_correct": g_plain,
            "ontology_answer": ans_onto[:200], "ontology_correct": g_onto,
        })

    def acc(vals: list[bool]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    n = len(questions)
    result = {
        "llm_backend": llm.name,
        "data_stats": stats,
        "questions": n,
        "accuracy_by_type": {
            t: {"plain": acc(v["plain"]), "ontology": acc(v["ontology"]), "n": len(v["plain"])}
            for t, v in sorted(per_type.items())
        },
        "accuracy_overall": {
            "plain": acc([d["plain_correct"] for d in details]),
            "ontology": acc([d["ontology_correct"] for d in details]),
        },
        "cost": {
            "plain_prompt_chars_total": cost["plain"],
            "ontology_prompt_chars_total": cost["ontology"],
            "plain_chars_per_question": cost["plain"] // max(n, 1),
            "ontology_chars_per_question": cost["ontology"] // max(n, 1),
            "full_context_chars": full_context_chars,
            "real_prompt_tokens": real_tokens if any(real_tokens.values()) else None,
            "note": "接真实 API 时 real_prompt_tokens 为 API usage 返回的计费 token；"
                    "否则按字符计数（估算 token ≈ 字符/4）",
        },
        "details": details,
    }
    if write_json:
        out = Path(__file__).resolve().parents[2] / "outputs" / "sanctions_eval.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
