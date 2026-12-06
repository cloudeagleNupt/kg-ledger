"""T+5 批次复盘分析器：业绩蓄力假设的批次验证（供 11/04–05 收割后直接跑）。

    python tools_t5_harvest.py [--since 2026-10-26]

分析口径：
- 按事件日分组，统计 T+1 vs T+5 兑现率（同判断双窗口配对）
- 分事件类型（业绩/资本运作/传导/风险）与分环境（普跌日剔除）
- 输出判定：蓄力假设（T+5 兑现率显著高于 T+1）是否成立
- 全部结果留 outputs/t5_harvest.json
"""

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent


def load(db_path: Path, since: str) -> list[dict]:
    c = sqlite3.connect(db_path)
    out = []
    for iid, pj in c.execute(
            "select instance_id, properties from objects where object_type_id='BacktestResult'"
            " and json_extract(properties,'$.evaluated_at') >= ?", (since,)):
        bt = json.loads(pj)
        if bt.get("is_duplicate"):
            continue
        pr = c.execute("select properties from objects where instance_id=?",
                       (bt["prediction_id"],)).fetchone()
        if not pr:
            continue
        pred = json.loads(pr[0])
        if pred.get("is_duplicate") or pred.get("direction") == "中性":
            continue
        ev = c.execute("select properties from objects where instance_id=?",
                       (pred["event_id"],)).fetchone()
        out.append({
            "prediction_id": bt["prediction_id"],
            "company": pred["company_id"],
            "direction": pred["direction"],
            "tag": pred.get("event_tag") or "传导",
            "event_date": json.loads(ev[0]).get("event_date", "") if ev else "",
            "horizon": bt.get("horizon") or "T+1",
            "pct": bt.get("actual_pct"), "hit": bool(bt["hit"]),
            "risk_off": bool(bt.get("risk_off_day")),
            "evaluated": bt.get("evaluated_at", ""),
        })
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-10-26")
    args = ap.parse_args()

    recs = load(PKG_ROOT / "data" / "icg_store.db", args.since) \
         + load(PKG_ROOT / "data" / "anchor_store.db", args.since)
    print(f"样本（{args.since} 后到期，含重复判断已排除）：{len(recs)} 条\n")

    # 同一判断的双窗口配对（判断 id 同时有 T+1 与 T+5 记录）
    pairs: dict[str, dict] = defaultdict(dict)
    for r in recs:
        pairs[r["prediction_id"]][r["horizon"]] = r

    both = [p for p in pairs.values() if "T+1" in p and "T+5" in p]
    only1 = [p for p in pairs.values() if "T+1" in p and "T+5" not in p]
    print(f"双窗口配对 {len(both)} 组 · 仅 T+1 到期 {len(only1)} 组（T+5 在途）\n")

    def rate(recs_):
        n = len(recs_)
        return f"{sum(x['hit'] for x in recs_)}/{n}={sum(x['hit'] for x in recs_)/n:.0%}" if n else "—"

    print("== 全量对比（配对组内）==")
    print(f"  T+1: {rate([p['T+1'] for p in both])}")
    print(f"  T+5: {rate([p['T+5'] for p in both])}")

    normal = [p for p in both if not p["T+1"]["risk_off"]]
    print("\n== 非普跌日口径 ==")
    print(f"  T+1: {rate([p['T+1'] for p in normal])}")
    print(f"  T+5: {rate([p['T+5'] for p in normal])}")

    by_tag = defaultdict(list)
    for p in both:
        by_tag[p["T+1"]["tag"]].append(p)
    print("\n== 分事件类型（配对组）==")
    for tag, ps in sorted(by_tag.items()):
        print(f"  {tag:6s} n={len(ps):2d}  T+1 {rate([p['T1'] for p in [(p_,) for p_ in ps]][0]) if False else rate([p['T+1'] for p in ps])}  T+5 {rate([p['T+5'] for p in ps])}")

    flips = {"转命中": 0, "转未中": 0, "保持命中": 0, "保持未中": 0}
    for p in both:
        a, b = p["T+1"]["hit"], p["T+5"]["hit"]
        flips["转命中" if not a and b else "转未中" if a and not b else
              "保持命中" if a and b else "保持未中"] += 1
    print("\n== 窗口翻转（T+1→T+5 命运变化）==")
    for k, v in flips.items():
        print(f"  {k}: {v} 组")

    n_flip_up = flips["转命中"]
    verdict = ("蓄力假设获得本批次支持（T+5 兑现率显著高于 T+1）"
               if both and n_flip_up > flips["转未中"] and
               sum(p["T+5"]["hit"] for p in both) / len(both) >
               sum(p["T+1"]["hit"] for p in both) / len(both) + 0.1
               else "蓄力假设本批次未获支持（样本不足或差异不显著）")
    print(f"\n判定：{verdict}")

    out = PKG_ROOT / "outputs"
    out.mkdir(exist_ok=True)
    (out / "t5_harvest.json").write_text(json.dumps(
        {"since": args.since, "n": len(recs), "pairs": len(both),
         "flips": flips, "verdict": verdict}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"结果存至 {out / 't5_harvest.json'}")


if __name__ == "__main__":
    main()
