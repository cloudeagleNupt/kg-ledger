"""Benchmark mode — quantified comparison: ontology+rules vs pure LLM.

A labeled synthetic dataset (ground truth known by construction) with
deliberately hard cases on both sides:

- Normal traps (false-positive bait for naive judgment): a trade company with
  daily ¥550k+ supplier payments, a home buyer receiving family fan-in, etc.
- Laundering patterns: 快进快出(R2), 化整为零集中(R3), 空壳走账(R4),
  循环回流(R5) — plus one 跑分 account NO rule covers yet (honest FN).

Both paths judge the same accounts; a confusion matrix is computed for each.

Methodological note: offline, the "LLM" column is a naive single-record
heuristic (threshold intuition) that simulates what free judgment without
graph reasoning looks like — it demonstrates the *harness*. For evidentiary
results, set AML_LLM_API_KEY and rerun: the same harness then scores real
model output.
"""

import json
import re
from pathlib import Path

from aml.agent import AMLAgent
from aml.llm import LLMClient, default_client
from aml.rules import ALL_RULES, traditional_large_txn_baseline

# 每条告警的平均人工复核工时（企业运营参数，可按机构实际调整）
REVIEW_HOURS_PER_ALERT = 1.0

# ---------------------------------------------------------------------------
# Labeled benchmark dataset
# ---------------------------------------------------------------------------

# account_id -> illicit?
LABELS: dict[str, bool] = {
    # --- normal (14) ---
    "B1001": False, "B1002": False, "B1005": False,
    "B2001": False, "B2002": False, "B2003": False, "B2004": False,
    "B2005": False, "B2006": False, "B2007": False, "B2008": False,
    "B3001": False, "B3002": False, "B3003": False,
    # --- illicit (10) ---
    "M1001": True,                          # 快进快出 (R2+R4)
    "M2001": True, "M2002": True, "M2003": True, "M2888": True,  # 化整为零 (R3)
    "M3001": True,                          # 空壳走账 (R4)
    "M4001": True, "M4002": True, "M4003": True,  # 循环回流 (R5)
    "M5001": True,                          # 跑分 —— 现有规则未覆盖（诚实 FN）
}

_COMPANIES = [
    # (company_id, name, capital, account_id, address key, virtual)
    ("BC01", "宏远外贸有限公司", 5_000_000.0, "B1001", "N1", False),
    ("BC02", "汇通供应链有限公司", 10_000_000.0, "B1002", "N2", False),
    ("BC03", "精工制造厂", 8_000_000.0, "B1005", "N3", False),
    ("BC04", "鲜味连锁餐饮有限公司", 1_000_000.0, "B3001", "N4", False),
    ("BC05", "绿源食材供应商", 3_000_000.0, "B3002", "N5", False),
    ("BC06", "银闪支付服务有限公司", 50_000_000.0, "B3003", "N6", False),
    ("MC01", "捷讯咨询有限公司", 100_000.0, "M1001", "X1", True),
    ("MC02", "博瑞信息服务部", 100_000.0, "M2001", "X2", True),
    ("MC03", "飞驰技术服务部", 100_000.0, "M2002", "X2", True),
    ("MC04", "汇智企业服务部", 100_000.0, "M2003", "X2", True),
    ("MC05", "天成商贸有限公司", 50_000.0, "M3001", "X3", True),
    ("MC06", "恒通物流有限公司", 500_000.0, "M4001", "N7", False),
    ("MC07", "安达仓储有限公司", 500_000.0, "M4002", "N8", False),
    ("MC08", "顺捷运输有限公司", 500_000.0, "M4003", "N9", False),
]

_ADDRESSES = {
    "N1": ("滨江区自贸大厦12层（实际办公）", False), "N2": ("滨江区物流园3号库（实际办公）", False),
    "N3": ("经开区精工工业园7栋（自有厂房）", False), "N4": ("老城区美食街21号（实际门店）", False),
    "N5": ("城北农产品批发市场B区12铺（实际门店）", False), "N6": ("高新区金融港A座30层（实际办公）", False),
    "N7": ("临港物流园区1号（实际办公）", False), "N8": ("临港物流园区2号（实际办公）", False),
    "N9": ("临港物流园区3号（实际办公）", False),
    "X1": ("自贸区某商务中心5楼503室（集群注册地址）", True),
    "X2": ("自贸区某孵化器3楼301室（集群注册地址）", True),
    "X3": ("自贸区某写字楼9楼902室（挂靠地址）", True),
}

_PERSONAL_ACCOUNTS = ["B2001", "B2002", "B2003", "B2004", "B2005", "B2006",
                      "B2007", "B2008", "M2888", "M5001"]

_EXTERNAL = ["EXT1", "EXT2", "EXT3", "EXT4", "EXT5", "OV1"]

# (txn_id, from, to, amount, timestamp, memo)
_TXNS = [
    # --- 正常：外贸公司大额日常付款（误判诱饵） ---
    ("TN01", "B1002", "B1001", 3_000_000.0, "2026-02-01T09:00:00", "货款"),
    ("TN02", "B1001", "B1005", 600_000.0, "2026-02-02T10:00:00", "采购款"),
    ("TN03", "B1001", "B1005", 580_000.0, "2026-02-04T14:00:00", "采购款"),
    ("TN04", "B1001", "B1005", 620_000.0, "2026-02-06T11:00:00", "采购款"),
    ("TN05", "B1001", "B1005", 550_000.0, "2026-02-08T15:00:00", "采购款"),
    ("TN06", "B1001", "B1005", 590_000.0, "2026-02-10T10:00:00", "采购款"),
    # --- 正常：工资与房租 ---
    ("TN10", "B1001", "B2001", 30_000.0, "2026-02-05T09:00:00", "工资"),
    ("TN11", "B2001", "B2008", 12_000.0, "2026-02-06T10:00:00", "房租"),
    # --- 正常：家庭集资购房（fan-in 误判诱饵，时间窗外） ---
    ("TN12", "B2003", "B2002", 200_000.0, "2026-02-03T10:00:00", "购房资助"),
    ("TN13", "B2004", "B2002", 200_000.0, "2026-02-04T11:00:00", "购房资助"),
    ("TN14", "B2005", "B2002", 200_000.0, "2026-02-05T14:00:00", "购房资助"),
    ("TN15", "B2006", "B2002", 200_000.0, "2026-02-06T09:00:00", "购房资助"),
    ("TN16", "B2002", "B2007", 780_000.0, "2026-02-09T10:00:00", "购房款"),
    # --- 正常：餐饮结算 ---
    ("TN19", "B3003", "B3001", 400_000.0, "2026-02-07T08:00:00", "营业款结算"),
    ("TN20", "B3001", "B3002", 150_000.0, "2026-02-07T10:00:00", "食材款"),
    # --- 环1：快进快出（R2+R4） ---
    ("TM01", "EXT1", "M1001", 1_500_000.0, "2026-02-03T09:00:00", "咨询费"),
    ("TM02", "M1001", "OV1", 800_000.0, "2026-02-03T10:00:00", "服务费"),
    ("TM03", "M1001", "OV1", 500_000.0, "2026-02-03T10:40:00", "咨询费"),
    # --- 环2：化整为零集中（R3，进款与出款间隔19小时，规避R2） ---
    ("TM10", "EXT1", "M2001", 400_000.0, "2026-02-10T15:00:00", "合同预付款"),
    ("TM11", "EXT1", "M2002", 380_000.0, "2026-02-10T15:05:00", "合同预付款"),
    ("TM12", "EXT1", "M2003", 420_000.0, "2026-02-10T15:10:00", "合同预付款"),
    ("TM13", "M2001", "M2888", 350_000.0, "2026-02-11T10:00:00", "咨询费"),
    ("TM14", "M2002", "M2888", 330_000.0, "2026-02-11T10:30:00", "服务费"),
    ("TM15", "M2003", "M2888", 370_000.0, "2026-02-11T11:00:00", "技术服务费"),
    # --- 环3：空壳走账（R4；首笔出款在4小时后，规避R2） ---
    ("TM20", "EXT2", "M3001", 1_300_000.0, "2026-02-05T09:00:00", "货款"),
    ("TM21", "M3001", "EXT3", 400_000.0, "2026-02-05T13:00:00", "货款"),
    ("TM22", "M3001", "EXT3", 420_000.0, "2026-02-06T10:00:00", "货款"),
    ("TM23", "M3001", "EXT3", 380_000.0, "2026-02-08T14:00:00", "货款"),
    # --- 环4：循环回流（R5；单笔均低于45万，规避R1与朴素直觉） ---
    ("TM30", "M4001", "M4002", 440_000.0, "2026-02-12T10:00:00", "运费结算"),
    ("TM31", "M4002", "M4003", 420_000.0, "2026-02-12T15:00:00", "仓储费"),
    ("TM32", "M4003", "M4001", 400_000.0, "2026-02-13T10:00:00", "装卸费"),
    # --- 跑分：小额高频（现有规则未覆盖，诚实 FN） ---
    ("TM40", "EXT4", "M5001", 36_000.0, "2026-02-14T09:00:00", "转账"),
    ("TM41", "EXT4", "M5001", 38_000.0, "2026-02-14T09:30:00", "转账"),
    ("TM42", "EXT4", "M5001", 33_000.0, "2026-02-14T10:00:00", "转账"),
    ("TM43", "EXT4", "M5001", 39_000.0, "2026-02-14T10:30:00", "转账"),
    ("TM44", "EXT4", "M5001", 34_000.0, "2026-02-14T11:00:00", "转账"),
    ("TM45", "M5001", "EXT5", 35_000.0, "2026-02-14T14:00:00", "转账"),
    ("TM46", "M5001", "EXT5", 37_000.0, "2026-02-14T14:30:00", "转账"),
    ("TM47", "M5001", "EXT5", 32_000.0, "2026-02-14T15:00:00", "转账"),
    ("TM48", "M5001", "EXT5", 38_000.0, "2026-02-14T15:30:00", "转账"),
    ("TM49", "M5001", "EXT5", 33_000.0, "2026-02-14T16:00:00", "转账"),
]


def load_benchmark_dataset(store) -> dict[str, bool]:
    """Load the labeled benchmark dataset; returns account -> illicit labels."""
    for key, (detail, virtual) in _ADDRESSES.items():
        store.create("Address", {"address_id": f"AD-{key}", "detail": detail, "is_virtual": virtual},
                     created_by="benchmark")
    for cid, name, capital, acc_id, addr_key, _virtual in _COMPANIES:
        store.create("Company", {
            "company_id": cid, "name": name, "registered_capital": capital,
            "business_scope": "贸易、咨询、服务", "established_date": "2024-01",
        }, created_by="benchmark")
        store.create_link("company_registered_at", cid, f"AD-{addr_key}")

    account_addr = {acc: f"AD-{key}" for _, _, _, acc, key, _ in _COMPANIES}
    all_accounts = sorted(set(LABELS) | set(_EXTERNAL))
    for acc_id in all_accounts:
        store.create("Account", {
            "account_id": acc_id,
            "bank": "境外某银行" if acc_id == "OV1" else ("外部银行" if acc_id.startswith("EXT") else "测试银行"),
            "opened_date": "2025-01-01", "status": "active",
            "is_overseas": acc_id == "OV1", "flagged": False, "risk_level": "low",
        }, created_by="benchmark")
        if acc_id in account_addr:
            store.create_link("account_registered_at", acc_id, account_addr[acc_id])
        owner = next((cid for cid, _, _, a2, _, _ in _COMPANIES if a2 == acc_id), None)
        if owner:
            store.create_link("company_owns_account", owner, acc_id)
        dev = f"DV-{acc_id}"
        store.create("Device", {"device_id": dev, "device_type": "PC", "os": "Windows 11"},
                     created_by="benchmark")
        store.create_link("account_uses_device", acc_id, dev)

    # M2 环共用设备（R3 的结构性信号）；设备须先于链接创建
    store.create("Device", {"device_id": "DV-SHARED-X2", "device_type": "PC", "os": "Windows 10"},
                 created_by="benchmark")
    for acc in ("M2001", "M2002", "M2003"):
        store.create_link("account_uses_device", acc, "DV-SHARED-X2")

    for txn_id, frm, to, amount, ts, memo in _TXNS:
        store.create("Transaction", {
            "txn_id": txn_id, "from_account": frm, "to_account": to, "amount": amount,
            "currency": "CNY", "timestamp": ts, "memo": memo, "channel": "网银", "flagged": False,
        }, created_by="benchmark")
        store.create_link("account_initiates", frm, txn_id)
        store.create_link("account_receives", to, txn_id)
    return dict(LABELS)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def parse_verdict(text: str) -> bool | None:
    """Parse a free-form judgment into suspicious(True)/normal(False)/unknown."""
    t = text.strip()
    pos = re.search(r"可疑|涉嫌|洗钱|冻结|上报", t)
    neg = re.search(r"正常|不可疑|未发现.{0,6}异常|无法判断", t)
    if pos and not neg:
        return True
    if neg and not pos:
        return False
    if pos and neg:  # both present: conclusion-first wins
        return pos.start() < neg.start()
    return None


def confusion_matrix(labels: dict[str, bool], predicted: set[str]) -> dict:
    tp = sum(1 for a, ill in labels.items() if ill and a in predicted)
    fp = sum(1 for a, ill in labels.items() if not ill and a in predicted)
    fn = sum(1 for a, ill in labels.items() if ill and a not in predicted)
    tn = sum(1 for a, ill in labels.items() if not ill and a not in predicted)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
    }


def _kpis(labels: dict[str, bool], preds: dict[str, set[str]]) -> dict:
    """Enterprise KPIs per path: alert volume, analyst hours wasted on false
    positives, missed laundering accounts, and evidence completeness."""
    out = {}
    for name, pred in preds.items():
        m = confusion_matrix(labels, pred)
        out[name] = {
            "alerts": len(pred),
            "alert_rate": round(len(pred) / len(labels), 4),
            "fp_review_hours": m["fp"] * REVIEW_HOURS_PER_ALERT,
            "missed": m["fn"],
            "confusion": m,
        }
    return out


def run_benchmark(llm: LLMClient | None = None, write_json: bool = True) -> dict:
    llm = llm or default_client()
    agent = AMLAgent(llm=llm)  # fresh store; we load the benchmark data, not the demo set
    labels = load_benchmark_dataset(agent.store)

    hits = [h for rule in ALL_RULES for h in rule.evaluate(agent.store)]
    rules_pred = {a for h in hits for a in h.accounts_involved() if a in labels}
    traditional_pred = {a for a in traditional_large_txn_baseline(agent.store) if a in labels}

    llm_pred: set[str] = set()
    unparsed: list[str] = []
    for acc in sorted(labels):
        verdict = parse_verdict(llm.judge(agent.render_dossier(acc)))
        if verdict is None:
            unparsed.append(acc)
        elif verdict:
            llm_pred.add(acc)

    preds = {"traditional": traditional_pred, "llm": llm_pred, "ours": rules_pred}
    result = {
        "llm_backend": llm.name,
        "accounts": len(labels),
        "illicit": sum(labels.values()),
        "review_hours_per_alert": REVIEW_HOURS_PER_ALERT,
        # 三方混淆矩阵
        "rules": confusion_matrix(labels, rules_pred),
        "llm": confusion_matrix(labels, llm_pred),
        "traditional": confusion_matrix(labels, traditional_pred),
        # 企业运营 KPI
        "kpi": _kpis(labels, preds),
        "evidence_completeness": {
            "traditional": 0.0,   # 只有"超阈值"一条，无调查线索
            "llm": 0.0,           # 自由文本结论，无结构化证据
            "ours": 1.0,          # 规则条款 + 交易明细 + 关系链 + 审计日志 ID
        },
        "unparsed_llm_verdicts": unparsed,
        "rules_flagged": sorted(rules_pred),
        "llm_flagged": sorted(llm_pred),
        "traditional_flagged": sorted(traditional_pred),
        "missed_by_rules": sorted(a for a, ill in labels.items() if ill and a not in rules_pred),
        "rule_hits": [{"rule_id": h.rule_id, "subject": h.subject_id} for h in hits],
    }
    if write_json:
        out = Path(__file__).resolve().parents[2] / "outputs" / "benchmark.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
