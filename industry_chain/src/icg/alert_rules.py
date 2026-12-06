"""自定义告警线：用户按标的设阈值规则（价格/涨跌/换手/主力净流入/成交额），
晨跑按最新快照判定，命中即出告警文件（复用 alerts.emit_alert）。

注册表 data/alert_rules.json：
[{"id", "ticker", "metric", "op", "value", "note", "status", "added"}]

    from icg.alert_rules import load_rules, add_rule, remove_rule, eval_rules
"""

import json
import re
from datetime import datetime
from pathlib import Path

RULES = Path(__file__).resolve().parents[2] / "data" / "alert_rules.json"

_METRICS = {"close": "现价", "pct": "涨跌幅%", "turnover_pct": "换手率%",
            "r0_wan": "主力净流入（万）", "amount_yi": "成交额（亿）"}
_OPS = {">=": "≥", "<=": "≤"}


def load_rules() -> list[dict]:
    try:
        return json.loads(RULES.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(rules: list[dict]) -> None:
    RULES.parent.mkdir(parents=True, exist_ok=True)
    tmp = RULES.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rules, ensure_ascii=False, indent=1), encoding="utf-8")
    import os
    os.replace(tmp, RULES)


def add_rule(ticker: str, metric: str, op: str, value: float, note: str = "") -> tuple[bool, str]:
    if not re.fullmatch(r"\d{6}", ticker.strip()):
        return False, "代码需为 6 位数字"
    if metric not in _METRICS:
        return False, f"指标须为 {list(_METRICS)}"
    if op not in _OPS:
        return False, "比较符须为 >= 或 <="
    rules = load_rules()
    rid = f"AL{len(rules) + 1:02d}"
    rules.append({"id": rid, "ticker": ticker.strip(), "metric": metric, "op": op,
                  "value": float(value), "note": note, "status": "active",
                  "added": datetime.now().strftime("%Y-%m-%d")})
    _save(rules)
    return True, f"规则 {rid} 已加：{ticker} {_METRICS[metric]} {_OPS[op]} {value}"


def remove_rule(rid: str) -> None:
    _save([r for r in load_rules() if r["id"] != rid])


def eval_rules(mf: dict, rules: list[dict] | None = None) -> list[dict]:
    """按最新资金快照判定全部 active 规则，返回命中列表（含当日实际值）。"""
    out = []
    for r in (rules if rules is not None else load_rules()):
        if r.get("status") != "active":
            continue
        fl = mf.get(r["ticker"], {}).get("flow", [])
        if not fl:
            continue
        today = fl[-1]
        actual = today.get(r["metric"])
        if actual is None:
            continue
        hit = actual >= r["value"] if r["op"] == ">=" else actual <= r["value"]
        if hit:
            out.append({"rule": r, "actual": actual, "date": today.get("date", ""),
                        "name": mf.get(r["ticker"], {}).get("name", r["ticker"])})
    return out


def metric_label(metric: str) -> str:
    return _METRICS.get(metric, metric)
