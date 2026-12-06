"""AMLSim evaluation — rules vs baselines on IBM's sample dataset at scale.

Dataset: third_party/AMLSim sample ``20K_fanin200cycle200`` (IBM 官方预生成):
20,000 accounts (1,804 labeled fraud: 200 cycle patterns + 200 fan-in patterns)
and 120,558 transactions (abstract value/time-step units).

Methodological notes:
- AMLSim GGS 样本只有账户与交易，无地址/设备/企业属性 → R1/R3/R4 不适用；
  本轮评测 R2/R5/R6（纯交易图规则），口径差异在此记录。
- 规则阈值按该数据分布标定（见 ``_apply_amlsim_params``：分位数与模式语义，
  非按标签网格搜索），并在结果中输出以便审阅。
- 纯 LLM 臂：分层抽样（默认 200 fraud + 200 normal，seed 固定）逐户判断，
  混淆矩阵仅基于该样本（全量 2 万户逐户调用成本不现实）。
"""

import csv
import json
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

import aml.rules as rules_mod
from aml.benchmark import confusion_matrix, parse_verdict
from aml.llm import LLMClient, default_client
from aml.ontology_def import build_ontology
from aml.rules import ALL_RULES
from foundry_ontology.engine.object_store import ObjectStore

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "data" / "amlsim" / "20K_fanin200cycle200"
_BASE_TS = datetime(2026, 1, 1)

# 评测适用规则（AMLSim 无地址/设备/企业属性，R1/R3/R4 不适用）
_APPLICABLE = ("R2", "R5", "R6")

# 规则参数按该数据分布标定（分位数/模式语义），评测时临时覆盖模块常量
_AMLSIM_PARAMS = {
    "R2_MIN_INFLOW": 500.0,        # ≈p90 金额
    "R2_OUT_WINDOW_HOURS": 24.0,   # 1 时间步 = 1 小时
    "R5_MIN_TOTAL": 1_000.0,       # ≈2×p99 单笔下可能的环流总额下限
    "R5_WINDOW_HOURS": 149.0,      # 覆盖全时间域
    "R5_MAX_CYCLE_LEN": 6,
    "R6_MIN_SOURCES": 10,          # fraud 高度 hub 约 556 个（≥10 来源）
    "R6_WINDOW_HOURS": 149.0,
}
_ORIGINAL: dict[str, float] = {}

TRADITIONAL_THRESHOLD = 590.0      # 传统基线：单笔 ≥ p99 即告警付款方


def _apply_amlsim_params() -> None:
    for k, v in _AMLSIM_PARAMS.items():
        _ORIGINAL[k] = getattr(rules_mod, k)
        setattr(rules_mod, k, v)


def _restore_params() -> None:
    for k, v in _ORIGINAL.items():
        setattr(rules_mod, k, v)
    _ORIGINAL.clear()


def load_amlsim(
    store: ObjectStore,
    sample_dir: Path = SAMPLE_DIR,
    normal_quota: int | None = None,
    seed: int = 42,
) -> dict[str, bool]:
    """nodes.csv -> Account + labels; transactions.csv -> Transaction + links.

    ``normal_quota``: 保结构抽样 —— 保留全部 fraud 节点及所有与 fraud 相连的
    交易（环/归集模式完整），背景正常账户随机抽取 quota 个（seed 固定）。
    None 表示全量加载。sqlite 层在批量装载期间分离（避免 24 万次逐条提交）。
    """
    # first pass: labels + optional structure-preserving subsample
    labels: dict[str, bool] = {}
    with open(sample_dir / "nodes.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            labels[r["nodeid"]] = r["isFraud"] == "1"

    keep: set[str] | None = None
    if normal_quota is not None:
        fraud_ids = sorted(a for a, v in labels.items() if v)
        normals = sorted(a for a, v in labels.items() if not v)
        keep = set(fraud_ids)
        keep.update(random.Random(seed).sample(normals, min(normal_quota, len(normals))))

    conn = store._conn
    store._conn = None  # detach sql layer during bulk load (restored below)
    try:
        for acc_id in sorted(labels):
            if keep is not None and acc_id not in keep:
                continue
            store.create("Account", {
                "account_id": acc_id, "bank": "AMLSim", "opened_date": "2026-01-01",
                "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low",
            }, created_by="amlsim")
        with open(sample_dir / "transactions.csv", newline="", encoding="utf-8") as f:
            for i, r in enumerate(csv.DictReader(f)):
                src, tgt = r["sourceNodeId"], r["targetNodeId"]
                if keep is not None and not (src in keep and tgt in keep):
                    continue
                txn_id = f"AM{i}"
                ts = (_BASE_TS + timedelta(hours=int(r["time"]))).isoformat()
                store.create("Transaction", {
                    "txn_id": txn_id, "from_account": src,
                    "to_account": tgt, "amount": float(r["value"]),
                    "currency": "SIM", "timestamp": ts, "memo": "", "channel": "sim",
                    "flagged": False,
                }, created_by="amlsim")
                store.create_link("account_initiates", src, txn_id)
                store.create_link("account_receives", tgt, txn_id)
    finally:
        store._conn = conn
    # 抽样模式下仅保留已加载账户的标签
    if keep is not None:
        labels = {a: v for a, v in labels.items() if a in keep}
    return labels


def _traditional_baseline(store: ObjectStore, labels: dict[str, bool]) -> set[str]:
    """金额阈值基线：任何单笔 ≥ p99 的交易，付款方告警。"""
    return {
        t.properties["from_account"]
        for t in store.search("Transaction")
        if t.properties["amount"] >= TRADITIONAL_THRESHOLD
        and t.properties["from_account"] in labels
    }


def _render_dossier(store: ObjectStore, account_id: str) -> str:
    ins = outs = 0
    total_in = total_out = 0.0
    max_single = 0.0
    counterparties: set[str] = set()
    for t in store.search("Transaction"):
        p = t.properties
        if p["from_account"] == account_id:
            outs += 1
            total_out += p["amount"]
            max_single = max(max_single, p["amount"])
            counterparties.add(p["to_account"])
        elif p["to_account"] == account_id:
            ins += 1
            total_in += p["amount"]
            max_single = max(max_single, p["amount"])
            counterparties.add(p["from_account"])
    return (
        f"账号：{account_id}\n"
        f"流入 {ins} 笔合计 {total_in:.0f}，流出 {outs} 笔合计 {total_out:.0f}，"
        f"单笔最大 {max_single:.0f}，交易对手 {len(counterparties)} 个。"
        "请判断该账户是否涉嫌洗钱（可疑/正常）。"
    )


def stratified_split(labels: dict[str, bool], seed: int = 42) -> tuple[set[str], set[str]]:
    """分层对半分割：开发集（调参）/测试集（报告），防止按标签过拟合。"""
    rng = random.Random(seed)
    fraud = sorted(a for a, v in labels.items() if v)
    normal = sorted(a for a, v in labels.items() if not v)
    rng.shuffle(fraud)
    rng.shuffle(normal)
    dev = set(fraud[: len(fraud) // 2]) | set(normal[: len(normal) // 2])
    test = set(fraud[len(fraud) // 2:]) | set(normal[len(normal) // 2:])
    return dev, test


def _confusion_on(labels: dict[str, bool], pred: set[str], subset: set[str]) -> dict:
    sub_labels = {a: labels[a] for a in subset}
    return confusion_matrix(sub_labels, {a for a in pred if a in subset})


def tune_r6(
    sample_dir: Path = SAMPLE_DIR,
    seed: int = 42,
    write_json: bool = True,
) -> dict:
    """在全量数据上为 R6 调参：开发集扫参数，测试集报指标。

    扫参空间锚定模式语义（来源数 / 时间窗 / 专注供养者占比），非穷举；
    测试集指标才是最终报告值。
    """
    store = ObjectStore(build_ontology())
    labels = load_amlsim(store)
    dev, test = stratified_split(labels, seed)

    rule = rules_mod.FanInAggregationRule()

    def eval_with(k: int, window: float, frac: float, subset: set[str]) -> dict:
        orig = (rules_mod.R6_MIN_SOURCES, rules_mod.R6_WINDOW_HOURS, rules_mod.R6_FEEDER_MIN_FRAC)
        rules_mod.R6_MIN_SOURCES, rules_mod.R6_WINDOW_HOURS, rules_mod.R6_FEEDER_MIN_FRAC = k, window, frac
        try:
            pred = {h.subject_id for h in rule.evaluate(store)}
        finally:
            (rules_mod.R6_MIN_SOURCES, rules_mod.R6_WINDOW_HOURS,
             rules_mod.R6_FEEDER_MIN_FRAC) = orig
        return _confusion_on(labels, pred, subset)

    baseline = (rules_mod.R6_MIN_SOURCES, rules_mod.R6_WINDOW_HOURS, rules_mod.R6_FEEDER_MIN_FRAC)
    grid = [(k, w, f) for k in (6, 8, 10) for w in (24.0, 72.0, 149.0) for f in (0.0, 0.5, 0.7)]
    sweep = []
    for k, w, f in grid:
        m = eval_with(k, w, f, dev)
        sweep.append({"k": k, "window": w, "feeder_frac": f, "dev": m})
    best = max(sweep, key=lambda r: (r["dev"]["f1"], r["dev"]["precision"]))

    result = {
        "dataset": "IBM AMLSim sample 20K_fanin200cycle200 (full)",
        "split": {"dev": len(dev), "test": len(test), "seed": seed},
        "baseline_params": {"k": baseline[0], "window": baseline[1], "feeder_frac": baseline[2]},
        "baseline_dev": eval_with(*baseline, subset=dev),
        "baseline_test": eval_with(*baseline, subset=test),
        "best_params": {"k": best["k"], "window": best["window"], "feeder_frac": best["feeder_frac"]},
        "best_dev": best["dev"],
        "best_test": eval_with(best["k"], best["window"], best["feeder_frac"], subset=test),
        "sweep": sweep,
        "note": "参数在开发集上选择，报告指标为未见过的测试集；feeder_frac=0 为改造前基线",
    }
    if write_json:
        out = Path(__file__).resolve().parents[2] / "outputs" / "amlsim_r6_tuning.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run_amlsim_eval(
    llm: LLMClient | None = None,
    llm_sample_per_class: int = 200,
    seed: int = 42,
    normal_quota: int | None = 2_000,
    write_json: bool = True,
) -> dict:
    llm = llm or default_client()
    store = ObjectStore(build_ontology())
    labels = load_amlsim(store, normal_quota=normal_quota, seed=seed)

    _apply_amlsim_params()
    try:
        hits = [h for rule in ALL_RULES if rule.rule_id in _APPLICABLE for h in rule.evaluate(store)]
    finally:
        _restore_params()

    rules_pred = {a for h in hits for a in h.accounts_involved() if a in labels}
    trad_pred = _traditional_baseline(store, labels)

    per_rule = {}
    for rid in _APPLICABLE:
        pred = {a for h in hits if h.rule_id == rid for a in h.accounts_involved() if a in labels}
        per_rule[rid] = {"flagged": len(pred), "confusion": confusion_matrix(labels, pred)}

    # 纯 LLM 臂：分层抽样
    rng = random.Random(seed)
    fraud_ids = sorted(a for a, v in labels.items() if v)
    normal_ids = sorted(a for a, v in labels.items() if not v)
    sample = sorted(rng.sample(fraud_ids, min(llm_sample_per_class, len(fraud_ids)))
                    + rng.sample(normal_ids, min(llm_sample_per_class, len(normal_ids))))
    llm_labels = {a: labels[a] for a in sample}
    llm_pred: set[str] = set()
    unparsed: list[str] = []
    for acc in sample:
        verdict = parse_verdict(llm.judge(_render_dossier(store, acc)))
        if verdict is None:
            unparsed.append(acc)
        elif verdict:
            llm_pred.add(acc)

    result = {
        "llm_backend": llm.name,
        "dataset": "IBM AMLSim sample 20K_fanin200cycle200",
        "accounts": len(labels),
        "transactions": store.count("Transaction"),
        "fraud": sum(labels.values()),
        "normal_quota": normal_quota,
        "applicable_rules": list(_APPLICABLE),
        "params": dict(_AMLSIM_PARAMS),
        "rules_union": confusion_matrix(labels, rules_pred),
        "per_rule": per_rule,
        "traditional": confusion_matrix(labels, trad_pred),
        "traditional_threshold": TRADITIONAL_THRESHOLD,
        "llm_sample": {"n": len(llm_labels), "fraud": sum(llm_labels.values()),
                       "confusion": confusion_matrix(llm_labels, llm_pred),
                       "unparsed": unparsed},
        "rules_flagged_count": len(rules_pred),
        "note": "R1/R3/R4 不适用（数据无地址/设备/企业属性）；LLM 臂为分层抽样评估；"
                "normal_quota 抽样保留全部 fraud 及其相连交易（模式完整），"
                "fraud-正常背景边被裁掉（噪声略低于全量，指标偏乐观）",
    }
    if write_json:
        out = Path(__file__).resolve().parents[2] / "outputs" / "amlsim_eval.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
