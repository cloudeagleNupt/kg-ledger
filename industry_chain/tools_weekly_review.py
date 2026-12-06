"""每周复盘自动生成：把双库台账、新判断、清单变化、系统修订汇成一页周报。

    python tools_weekly_review.py [--days 7]

数据源：icg_store.db / anchor_store.db（含回填守卫与判重口径）、kb_anchor 清单与 changelog。
输出：output/weekly_review_YYYYMMDD.md
"""

import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))


def _load(db: Path, days: int) -> dict:
    c = sqlite3.connect(db)
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    out = {"new_preds": [], "new_bts": [], "preds_total": 0, "bts_total": 0}
    for iid, pj, ca in c.execute(
            "select instance_id, properties, created_at from objects where object_type_id='Prediction'"):
        p = json.loads(pj)
        out["preds_total"] += 1
        if ca >= cutoff and not p.get("is_duplicate"):
            co = c.execute("select properties from objects where instance_id=?",
                           (p["company_id"],)).fetchone()
            out["new_preds"].append({
                "co": json.loads(co[0]).get("name", "?") if co else "?",
                "dir": p["direction"], "rules": p.get("rule_ids", ""),
                "tag": p.get("event_tag", ""), "date": ca[:10],
                "narr": p.get("narrative", "")[:60]})
    for iid, pj in c.execute(
            "select instance_id, properties from objects where object_type_id='BacktestResult'"):
        p = json.loads(pj)
        out["bts_total"] += 1
        if p.get("evaluated_at", "") >= cutoff[:10] and not p.get("is_duplicate"):
            pr = c.execute("select properties from objects where instance_id=?",
                           (p["prediction_id"],)).fetchone()
            if pr:
                pp = json.loads(pr[0])
                co = c.execute("select properties from objects where instance_id=?",
                               (pp["company_id"],)).fetchone()
                out["new_bts"].append({
                    "co": json.loads(co[0]).get("name", "?") if co else "?",
                    "dir": pp["direction"], "hz": p.get("horizon") or "T+1",
                    "pct": p.get("actual_pct"), "hit": p["hit"],
                    "risk_off": p.get("risk_off_day"), "date": p.get("evaluated_at", "")})
    return out


def _bayes_block(d: dict) -> str:
    """贝叶斯提升度：判断兑现率 / 基线上涨率（信息含量口径，四法实验后的固定指标）。"""
    if not d["new_bts"]:
        return ""
    ups = sum(1 for b in d["new_bts"] if b["pct"] > 0)
    base = ups / len(d["new_bts"])
    hits = sum(1 for b in d["new_bts"] if b["hit"])
    post = hits / len(d["new_bts"])
    lift = post / base if base else 0
    return (f"- 贝叶斯提升度：兑现率 {post:.0%} / 基线上涨率 {base:.0%} = **{lift:.2f}×**"
            f"（>1 有信息增量，≈1 无增量）")


def _checklist_block() -> list[str]:
    f = PKG_ROOT / "kb_anchor" / "observations" / "2026Q4_checklist.md"
    if not f.is_file():
        return []
    text = f.read_text(encoding="utf-8")
    rows = [ln for ln in text.splitlines() if ln.strip().startswith("|") and "✅" in ln or "❌" in ln]
    rec = [ln for ln in text.splitlines() if ln.strip().startswith("- 2026-")]
    return [f"- 清单当前：{text.count('✅')} 证实 · {text.count('❌')} 证伪",
                *rows[-4:], "", "- 最近核验记录：", *rec[-3:]]


def _changelog_block() -> list[str]:
    kb = PKG_ROOT / "kb_anchor" / "kb.json"
    if not kb.is_file():
        return []
    log = json.loads(kb.read_text(encoding="utf-8")).get("changelog", [])
    return [f"- {e.get('date')}: {e.get('note')}" for e in log[-3:]]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 7
    today = datetime.now().strftime("%Y-%m-%d")
    stores = [("AI 算力链", PKG_ROOT / "data" / "icg_store.db"),
              ("示例新材锚点", PKG_ROOT / "data" / "anchor_store.db")]
    L = [f"# 产业链图谱周报 · {today}（近 {days} 天）\n"]
    for name, db in stores:
        d = _load(db, days)
        L.append(f"\n## {name}\n")
        L.append(f"- 台账：判断累计 {d['preds_total']} · 回测累计 {d['bts_total']}")
        L.append(f"- 本周新判断 {len(d['new_preds'])} 条：")
        for p in d["new_preds"]:
            L.append(f"  - [{p['date']}] {p['co']} · {p['dir']}（{p['rules']}{'·'+p['tag'] if p['tag'] else ''}）：{p['narr']}")
        L.append(f"- 本周到期回测 {len(d['new_bts'])} 条：")
        for b in d["new_bts"]:
            mark = "✅" if b["hit"] else "❌"
            off = "（普跌日）" if b["risk_off"] else ""
            L.append(f"  - [{b['date']}] {b['hz']} {b['co']} {b['dir']} {b['pct']:+.2f}% {mark}{off}")
        bayes = _bayes_block(d)
        if bayes:
            L.append(bayes)
    L.append("\n## 观察清单\n")
    L.extend(_checklist_block())
    L.append("\n## 规则与系统修订（kb changelog 尾部）\n")
    L.extend(_changelog_block())
    L.append("\n## 下周看点\n")
    L.append("- 触发线：质押第三笔 / 质押比例 35%（晨报单列；命中即触发线告警）")
    L.append("- 共跃星辰设备调试完成口径核验（2026 年底到期）")
    L.append("- T+20 窗口首批到期（业绩/传导类长窗验证）")
    out = PKG_ROOT / "output" / f"weekly_review_{datetime.now().strftime('%Y%m%d')}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"周报已生成：{out}")


if __name__ == "__main__":
    main()
