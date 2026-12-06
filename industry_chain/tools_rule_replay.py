"""往期数据验证三件套（2026-10-31）：

① 普跌日标记回填：存量 BacktestResult 按评估日沪深300 涨跌补算 risk_off_day
② 词表规则回放：历史公告原文重新过当前规则，对比存量判断，报告覆盖率变化
③ 老判断离线 T+20：回填守卫拦截的老判断，台账外离线计算 T+20（仅供研究，不入台账）

用法：python tools_rule_replay.py
"""

import csv
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

RISK_OFF_PCT = -1.0


def load_bench(csv_path: Path) -> dict:
    bench = {}
    if Path(csv_path).is_file():
        for r in csv.DictReader(open(csv_path, encoding="utf-8")):
            if r["ticker"] == "SH000300":
                bench[r["date"]] = float(r["pct_change"])
    return bench


def backfill_risk_off(db: Path, bench: dict) -> tuple[int, int]:
    c = sqlite3.connect(db)
    n = updated = 0
    for iid, pj in c.execute("select instance_id, properties from objects where object_type_id='BacktestResult'"):
        p = json.loads(pj)
        if p.get("risk_off_day") is not None:
            continue
        b = bench.get(p.get("evaluated_at", ""))
        if b is None:
            continue
        p["risk_off_day"] = b <= RISK_OFF_PCT
        c.execute("update objects set properties=? where instance_id=?",
                  (json.dumps(p, ensure_ascii=False), iid))
        updated += 1
        n += 1
    c.commit()
    return n, updated


def replay_rules(db: Path, events_done: Path, kb_dir: str | None, anchor: bool):
    """新建内存图谱，把 done/ 历史公告重新过一遍当前规则，返回 {事件ID: [规则IDs]}。"""
    from aml.llm import MockLLM
    from icg.pipeline import DailyPipeline

    with tempfile.TemporaryDirectory() as td:
        pend = Path(td) / "pending"
        pend.mkdir()
        for f in events_done.glob("*.md"):
            (pend / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        pipe = DailyPipeline(llm=MockLLM(), store_path=":memory:", anchor=anchor, kb_dir=kb_dir)
        r = pipe.run(td)  # 无价格文件，不回测
    replay = {}
    for pid in r.predictions:
        p = pipe.store.get(pid)
        if p:
            replay.setdefault(p.properties["event_id"], []).append(p.properties["rule_ids"])
    return replay, len(r.events)


def production_map(db: Path) -> dict:
    c = sqlite3.connect(db)
    out = {}
    for iid, pj in c.execute("select instance_id, properties from objects where object_type_id='Prediction'"):
        p = json.loads(pj)
        if not p.get("is_duplicate"):
            out.setdefault(p.get("event_id", ""), []).append(p.get("rule_ids", ""))
    return out


def offline_t20(db: Path, csv_path: Path) -> list[dict]:
    """回填守卫拦截的老判断（入库晚于事件 7 天+）的离线 T+20。"""
    from datetime import datetime

    prices: dict[str, list] = {}
    for r in csv.DictReader(open(csv_path, encoding="utf-8")):
        prices.setdefault(r["ticker"], []).append((r["date"], float(r["pct_change"])))
    for v in prices.values():
        v.sort()
    c = sqlite3.connect(db)
    out = []
    for iid, pj, ca in c.execute(
            "select instance_id, properties, created_at from objects where object_type_id='Prediction'"):
        p = json.loads(pj)
        if p.get("direction") == "中性" or p.get("is_duplicate"):
            continue
        ev = c.execute("select properties from objects where instance_id=?",
                       (p["event_id"],)).fetchone()
        co = c.execute("select properties from objects where instance_id=?",
                       (p["company_id"],)).fetchone()
        if not ev or not co:
            continue
        ev_date = json.loads(ev[0]).get("event_date", "")
        ticker = json.loads(co[0]).get("ticker", "")
        if not ticker or not ev_date:
            continue
        lag = (datetime.fromisoformat(ca).date()
               - datetime.strptime(ev_date, "%Y-%m-%d").date()).days
        if lag <= 7:
            continue  # 非回填，走台账正常 T+20
        future = [(d, pct) for d, pct in prices.get(ticker, []) if d > ev_date]
        if len(future) < 20:
            continue
        d20, pct20 = future[19]
        hit = (p["direction"] == "利好" and pct20 > 0) or (p["direction"] == "利空" and pct20 < 0)
        out.append({"prediction": iid, "company": json.loads(co[0]).get("name"),
                    "direction": p["direction"], "t20_date": d20, "pct": pct20, "hit": hit})
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    stores = [("AI链", PKG_ROOT / "data" / "icg_store.db", PKG_ROOT / "data" / "prices.csv",
               PKG_ROOT / "data" / "events" / "done", None, False),
              ("示例新材", PKG_ROOT / "data" / "anchor_store.db", PKG_ROOT / "data" / "prices_anchor.csv",
               PKG_ROOT / "data" / "events_anchor" / "done", str(PKG_ROOT / "kb_anchor"), True)]

    for name, db, csvp, done_dir, kb, anchor in stores:
        print(f"\n{'='*20} {name} {'='*20}")
        bench = load_bench(csvp)

        n, upd = backfill_risk_off(db, bench)
        print(f"① 普跌日标记回填：{upd} 条存量回测已补标（风险日 {RISK_OFF_PCT}% 阈值）")

        replay, n_ev = replay_rules(db, done_dir, kb, anchor)
        prod = production_map(db)
        new_hits = {ev: rules for ev, rules in replay.items() if ev not in prod}
        lost = {ev: rules for ev, rules in prod.items() if ev not in replay}
        print(f"② 规则回放：{n_ev} 条历史事件重放 → 回放产生判断的事件 {len(replay)} 个，"
              f"存量台账有判断的事件 {len(prod)} 个")
        print(f"   新规则补命中（以前漏检）: {len(new_hits)} 个事件")
        for ev, rules in sorted(new_hits.items()):
            print(f"     + {ev} → {','.join(sorted(set(','.join(rules).split(','))))}")
        if lost:
            print(f"   ⚠️ 回放丢失（存量有、回放无，需查因）: {len(lost)} 个：{sorted(lost)[:5]}")

        t20 = offline_t20(db, csvp)
        print(f"③ 老判断离线 T+20（台账外研究口径）：{len(t20)} 条可计算")
        for r in t20:
            print(f"   {r['company']} {r['direction']} T+20({r['t20_date']}) {r['pct']:+.2f}% "
                  f"{'✅' if r['hit'] else '❌'}")


if __name__ == "__main__":
    main()
