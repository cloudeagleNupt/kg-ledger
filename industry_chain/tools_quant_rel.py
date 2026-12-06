"""两模块关系的四种量化方法一次性实跑（2026-10-31）。

① 事件研究法：AR/CAR + t 检验（BMP 思想），按 方向×窗口×环境 分组
② 贝叶斯更新：基线涨跌概率 → 判断后验（提升度）
③ Logistic 校准：P(兑现) = f(方向, 窗口, 普跌日, 事件类型)，交叉验证
④ Granger 因果：每日信号强度序列 vs 每日基准收益序列（诚实预期：样本稀疏）

用法：python tools_quant_rel.py
输出：outputs/quant_rel.json + 控制台报告
"""

import csv
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

PKG_ROOT = Path(__file__).resolve().parent
STORES = [("AI链", PKG_ROOT / "data" / "icg_store.db", PKG_ROOT / "data" / "prices.csv"),
          ("示例新材", PKG_ROOT / "data" / "anchor_store.db", PKG_ROOT / "data" / "prices_anchor.csv")]


def load_records():
    recs = []
    for name, db, csvp in STORES:
        bench = {}
        for r in csv.DictReader(open(csvp, encoding="utf-8")):
            if r["ticker"] == "SH000300":
                bench[r["date"]] = float(r["pct_change"])
        c = sqlite3.connect(db)
        for iid, pj in c.execute(
                "select instance_id, properties from objects where object_type_id='BacktestResult'"):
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
            day = bt.get("evaluated_at", "")
            if day not in bench or bt.get("actual_pct") is None:
                continue
            recs.append({
                "store": name, "direction": pred["direction"],
                "tag": pred.get("event_tag") or "传导",
                "horizon": bt.get("horizon") or "T+1",
                "actual": float(bt["actual_pct"]), "bench": bench[day],
                "hit": bool(bt["hit"]), "risk_off": bool(bt.get("risk_off_day")),
                "date": day,
            })
    return recs


def event_study(recs):
    """① AR = actual - bench；按 窗口×方向 分组报均值/t 值；CAR 语义=单窗 AR（已是累计）。"""
    groups = defaultdict(list)
    for r in recs:
        groups[(r["horizon"], r["direction"])].append(r["actual"] - r["bench"])
    out = {}
    for (hz, d), ars in sorted(groups.items()):
        a = np.array(ars)
        t = float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))) if len(a) > 1 and a.std() > 0 else 0.0
        out[f"{hz}/{d}"] = {"n": len(a), "mean_AR": round(float(a.mean()), 3),
                            "t": round(t, 2), "significant": abs(t) >= 1.96}
    return out


def bayesian(recs):
    """② 基线 P(涨) → 各方向判断的后验与提升度。"""
    n = len(recs)
    base_up = sum(1 for r in recs if r["actual"] > 0) / n
    base_down = 1 - base_up
    out = {"base_up": round(base_up, 3)}
    for d in ("利好", "利空"):
        sub = [r for r in recs if r["direction"] == d]
        if not sub:
            continue
        agree = sum(1 for r in sub if (r["actual"] > 0) == (d == "利好")) / len(sub)
        # 提升度：判断兑现方向概率 / 基线该方向概率
        base_dir = base_up if d == "利好" else base_down
        out[d] = {"n": len(sub), "posterior": round(agree, 3),
                  "base": round(base_dir, 3), "lift": round(agree / base_dir, 2) if base_dir else None}
    return out


def logistic_calibration(recs):
    """③ P(兑现) ~ 方向+窗口+普跌+事件类型；交叉验证准确率 vs 基线命中率。"""
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import cross_val_score

    X, y = [], []
    tags = sorted({r["tag"] for r in recs})
    for r in recs:
        X.append([1 if r["direction"] == "利好" else 0,
                  {"T+1": 0, "T+5": 1, "T+20": 2}.get(r["horizon"], 0),
                  1 if r["risk_off"] else 0]
                 + [1 if r["tag"] == t else 0 for t in tags])
        y.append(int(r["hit"]))
    X, y = np.array(X), np.array(y)
    base = max(y.mean(), 1 - y.mean())
    if len(recs) < 30 or len(set(y)) < 2:
        return {"note": "样本不足", "n": len(recs)}
    m = LogisticRegression(max_iter=1000)
    cv = cross_val_score(m, X, y, cv=5, scoring="accuracy")
    m.fit(X, y)
    coef = dict(zip(["利好", "窗口", "普跌日"] + ["tag_" + t for t in tags],
                    [round(float(c), 3) for c in m.coef_[0]]))
    return {"n": len(recs), "cv_accuracy": round(float(cv.mean()), 3),
            "cv_std": round(float(cv.std()), 3), "baseline": round(float(base), 3),
            "coef": coef}


def granger(recs):
    """④ 每日信号强度（方向加权的判断计数）→ 基准次日收益。预期不显著（稀疏）。"""
    from statsmodels.tsa.stattools import grangercausalitytests
    sig = defaultdict(float)
    for r in recs:
        sig[r["date"]] += 1 if r["direction"] == "利好" else -1
    if len(sig) < 10:
        return {"note": "信号日不足（<10）", "signal_days": len(sig)}
    days = sorted(sig)
    series = np.array([[sig[d], recs_by_date_bench(recs, d)] for d in days])
    try:
        res = grangercausalitytests(series, maxlag=2)
        p = min(r[0]["ssr_ftest"][1] for r in res.values())
        return {"signal_days": len(days), "min_pvalue": round(float(p), 4),
                "significant": bool(p < 0.05)}
    except Exception as e:
        return {"note": f"检验失败: {e}", "signal_days": len(days)}


def recs_by_date_bench(recs, day):
    return next((r["bench"] for r in recs if r["date"] == day), 0.0)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    recs = load_records()
    print(f"有效样本（有基准覆盖的回测记录）：{len(recs)}\n")

    print("=" * 20, "① 事件研究法（AR/CAR + t 检验）", "=" * 20)
    es = event_study(recs)
    for k, v in es.items():
        mark = "✅显著" if v["significant"] else "不显著"
        print(f"  {k:12s} n={v['n']:3d}  平均超额 {v['mean_AR']:+.3f}%  t={v['t']:+.2f}  {mark}")

    print("\n" + "=" * 20, "② 贝叶斯更新", "=" * 20)
    by = bayesian(recs)
    print(f"  基线 P(涨)={by['base_up']}")
    for d in ("利好", "利空"):
        if d in by:
            v = by[d]
            print(f"  {d}判断后验兑现率 {v['posterior']}（基线 {v['base']}，提升度 {v['lift']}×，n={v['n']}）")

    print("\n" + "=" * 20, "③ Logistic 校准", "=" * 20)
    lg = logistic_calibration(recs)
    print(" ", json.dumps(lg, ensure_ascii=False, indent=2))

    print("\n" + "=" * 20, "④ Granger 因果", "=" * 20)
    gr = granger(recs)
    print(" ", json.dumps(gr, ensure_ascii=False))

    out = PKG_ROOT / "outputs"
    out.mkdir(exist_ok=True)
    (out / "quant_rel.json").write_text(json.dumps(
        {"event_study": es, "bayesian": by, "logistic": lg, "granger": gr,
         "n": len(recs)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n完整结果：{out / 'quant_rel.json'}")


if __name__ == "__main__":
    main()
