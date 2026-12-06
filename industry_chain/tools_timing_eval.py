"""择时改进项验证脚本：用真实判断台账 + 行情历史检验三个假设。

H1 公告前位置：前 20 交易日涨幅高的利好，兑现率更低（→ 高位降级规则是否成立）
H2 市场状态过滤：普跌日（沪深300 ≤ -1%）发出的判断兑现率系统性更低（→ regime filter 是否成立）
H3 相对基准口径：把 hit 定义从绝对涨跌换成跑赢/跑输基准后，命中率变化（→ 口径切换的价值）

用法：python tools_timing_eval.py
输出：outputs/timing_eval.json + 控制台摘要
"""

import csv
import json
import sqlite3
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
STORES = [("AI链", PKG_ROOT / "data" / "icg_store.db", PKG_ROOT / "data" / "prices.csv"),
          ("示例新材", PKG_ROOT / "data" / "anchor_store.db", PKG_ROOT / "data" / "prices_anchor.csv")]
HIGH_POS_PCT = 15.0   # H1：前 20 交易日累计涨幅阈值
RISK_OFF_PCT = -1.0   # H2：沪深300 普跌日阈值


def load_prices(path):
    by_ticker = {}
    for r in csv.DictReader(open(path, encoding="utf-8")):
        by_ticker.setdefault(r["ticker"], []).append((r["date"], float(r["pct_change"])))
    for v in by_ticker.values():
        v.sort()
    return by_ticker


def pre20_return(rows, ev_date):
    """事件日前 20 个交易日的累计涨幅（%），数据不足返回 None。"""
    past = [p for d, p in rows if d < ev_date][-20:]
    if len(past) < 10:
        return None
    acc = 1.0
    for p in past:
        acc *= 1 + p / 100
    return round((acc - 1) * 100, 2)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    records = []
    for name, db, csvp in STORES:
        prices = load_prices(csvp)
        bench = dict(prices.get("SH000300", []))
        c = sqlite3.connect(db)
        for iid, pj in c.execute("select instance_id, properties from objects where object_type_id='BacktestResult'"):
            bt = json.loads(pj)
            if bt.get("is_duplicate"):
                continue
            prow = c.execute("select properties from objects where instance_id=?",
                             (bt["prediction_id"],)).fetchone()
            if not prow:
                continue
            pred = json.loads(prow[0])
            if pred.get("is_duplicate") or pred.get("direction") == "中性":
                continue
            ev = c.execute("select properties from objects where instance_id=?",
                           (pred["event_id"],)).fetchone()
            if not ev:
                continue
            evd = json.loads(ev[0]).get("event_date", "")
            co = c.execute("select properties from objects where instance_id=?",
                           (pred["company_id"],)).fetchone()
            ticker = json.loads(co[0]).get("ticker", "") if co else ""
            rows = prices.get(ticker, [])
            actual = bt.get("actual_pct")
            day = bt.get("evaluated_at", "")
            bench_pct = bench.get(day)
            if actual is None or not day:
                continue
            hit_abs = bt["hit"]
            if bench_pct is None:
                hit_rel = None
            else:
                excess = actual - bench_pct
                hit_rel = (excess > 0) if pred["direction"] == "利好" else (excess < 0)
            records.append({
                "store": name, "horizon": bt.get("horizon") or "T+1",
                "direction": pred["direction"], "rules": pred.get("rule_ids", ""),
                "pre20": pre20_return(rows, evd), "actual": actual,
                "bench_pct": bench_pct, "hit_abs": hit_abs, "hit_rel": hit_rel,
                "risk_off": (bench_pct is not None and bench_pct <= RISK_OFF_PCT),
            })

    def rate(rs):
        return f"{sum(r['hit_abs'] for r in rs)}/{len(rs)} = {sum(r['hit_abs'] for r in rs)/len(rs):.0%}" if rs else "无样本"

    print(f"总样本：{len(records)} 条回测记录\n")

    print("== H1 公告前位置（前 20 交易日涨幅）==")
    hi = [r for r in records if r["pre20"] is not None and r["pre20"] >= HIGH_POS_PCT and r["direction"] == "利好"]
    lo = [r for r in records if r["pre20"] is not None and r["pre20"] < HIGH_POS_PCT and r["direction"] == "利好"]
    print(f"  高位置（≥{HIGH_POS_PCT}%）利好: {rate(hi)}")
    print(f"  低位置（<{HIGH_POS_PCT}%）利好: {rate(lo)}")
    mid = [r for r in records if r["pre20"] is not None and r["direction"] == "利好"]
    mid.sort(key=lambda r: r["pre20"])
    if len(mid) >= 8:
        half = len(mid) // 2
        print(f"  对半分（更稳口径）: 上半区 {rate(mid[half:])} / 下半区 {rate(mid[:half])}")

    print("\n== H2 普跌日过滤（沪深300 ≤ -1%）==")
    off = [r for r in records if r["risk_off"]]
    on = [r for r in records if not r["risk_off"]]
    print(f"  普跌日判断: {rate(off)}")
    print(f"  非普跌日判断: {rate(on)}")
    off_l = [r for r in off if r["direction"] == "利好"]
    on_l = [r for r in on if r["direction"] == "利好"]
    print(f"  其中利好 普跌日 {rate(off_l)} / 非普跌日 {rate(on_l)}")

    print("\n== H3 相对基准口径 ==")
    rel = [r for r in records if r["hit_rel"] is not None]
    abs_h = sum(r["hit_abs"] for r in rel)
    rel_h = sum(1 for r in rel if r["hit_rel"])
    print(f"  有基准覆盖 {len(rel)} 条：绝对命中 {abs_h}/{len(rel)} = {abs_h/len(rel):.0%} "
          f"→ 相对命中 {rel_h}/{len(rel)} = {rel_h/len(rel):.0%}")
    by_hz = {}
    for r in rel:
        by_hz.setdefault(r["horizon"], []).append(r)
    for hz, rs in sorted(by_hz.items()):
        a = sum(r["hit_abs"] for r in rs)
        b = sum(1 for r in rs if r["hit_rel"])
        print(f"  {hz}: 绝对 {a/len(rs):.0%} → 相对 {b/len(rs):.0%}（n={len(rs)}）")

    out = PKG_ROOT / "outputs"
    out.mkdir(exist_ok=True)
    (out / "timing_eval.json").write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已存 {out / 'timing_eval.json'}")


if __name__ == "__main__":
    main()
