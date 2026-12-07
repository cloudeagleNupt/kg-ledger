"""决策仪表盘：展示壳（评分/方向/点位/风险/催化/检查清单）+ 我们的决策核。

决策核纪律（与"AI 决策仪表盘"的本质区别）：
- 每条判断挂来源与证据分级（证实 validated / 影子 shadow / 证伪 disproven /
  规则 rules / 技术 tech / 市场 market / 台账 ledger），无任何裸 LLM 输出。
- 方向为台账 pending 的投票结果；"弃权"是合法且常见的输出（台账约 40% 弃权）。
- 点位只给区间与触发条件（收复/跌破打开什么），不给裸单点。
- 评分公式确定性：方向项（pending 得分）+ 台账项（命中率先验）+ 资金项
  （当日主力幅度）+ 技术项（超买/超卖/门控），可复算、可审计。
"""

import json
import math
import sqlite3
from pathlib import Path

from icg.fetch_moneyflow import flow_indicators, flow_regime_change, load_moneyflow
from icg.fetch_valuation import load_valuation, valuation_reasoning
from icg.flow_forecast import load_ledger, track_stats
from icg.market_ctx import gate_state, load_market_ctx


def _clamp(x, lo=0, hi=100):
    return max(lo, min(hi, x))


def _sign(x):
    return (x > 0) - (x < 0)


def _events_recent(root: Path, name: str, limit: int = 3) -> list[dict]:
    """图谱最近事件（证据链来源）：[{date, title, url}]，无库/无事件返回空。"""
    db = root / "data" / "anchor_store.db"
    if not db.is_file() or not name:
        return []
    c = sqlite3.connect(db)
    hits = []
    for (props,) in c.execute("select properties from objects where object_type_id='Event'"):
        try:
            p = json.loads(props)
        except json.JSONDecodeError:
            continue
        t, d = p.get("title", ""), p.get("event_date", "")
        if name in t and d:
            hits.append({"date": d, "title": t, "url": p.get("source_url", "")})
    hits.sort(key=lambda x: x["date"], reverse=True)
    return hits[:limit]


def _streak_end_close(flows: list[dict]) -> float | None:
    """最近一次大额流入 streak（≥2000 万连入 ≥2 天）末日收盘价，作阻力参考。"""
    n = len(flows)
    for i in range(n - 1, 0, -1):
        if (flows[i].get("r0_wan") or 0) >= 2000 and (flows[i - 1].get("r0_wan") or 0) >= 2000:
            return flows[i].get("close")
    return None


def build_dashboard(root: str | Path, ticker: str = "300806") -> dict:
    """装配仪表盘数据。root 为 industry_chain 根目录。"""
    root = Path(root)
    mf = load_moneyflow(root / "data" / "moneyflow.json")
    entry = mf.get(ticker) or {}
    name = entry.get("name", ticker)
    flows = entry.get("flow", [])
    tech = entry.get("tech", {})
    ind = flow_indicators(flows)
    rc = flow_regime_change(flows)
    today = ind.get("today", {})

    le = load_ledger(root / "data" / "flow_forecast.json").get(ticker, {})
    pend = le.get("pending") or {}
    st = track_stats(le.get("history", []))
    v = load_valuation(root / "data" / "valuation.json").get(ticker, {})
    gate = gate_state(load_market_ctx(root / "data" / "market_ctx.json"))

    patterns = []
    try:
        patterns = json.loads((root / "data" / "patterns.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    cat_map = {"validated": "证实", "structure": "结构", "shadow": "影子", "disproven": "证伪"}

    # ── 方向（台账投票，弃权合法） ──
    votes = pend.get("votes") or {}
    weights = pend.get("weights") or {}
    direction = pend.get("direction", 0)
    dir_label = {1: "偏流入", -1: "偏流出", 0: "弃权"}[direction]
    vote_rows = [{"signal": k, "vote": votes.get(k, 0), "weight": round(weights.get(k, 0), 2)}
                 for k in sorted(votes, key=lambda x: -weights.get(x, 0))]
    abstain_reason = ""
    if direction == 0 and votes:
        neg = [k for k, vv in votes.items() if vv < 0]
        pos = [k for k, vv in votes.items() if vv > 0]
        abstain_reason = (f"投票分裂 {len(pos)}:{len(neg)}（{'+'.join(pos) or '无'} vs "
                          f"{'-'.join(neg) or '无'}），综合得分 {pend.get('score', 0):+.2f} 低于弃权线")

    # ── 评分（确定性公式，可复算） ──
    score_parts = {
        "direction": round(_clamp(pend.get("score", 0) * 40, -20, 20), 1),
        "ledger": round(((st.get("hit_pct") or 60) - 60) / 2, 1),
        "flow": round(_sign(today.get("r0_wan", 0)) * min(10, abs(today.get("r0_wan", 0)) / 2000), 1),
        "tech": 0,
    }
    rsi = tech.get("rsi6")
    if rsi is not None:
        score_parts["tech"] += -5 if rsi > 80 else (3 if rsi < 20 else 0)
    if gate.get("ok") and not gate.get("tailwind"):
        score_parts["tech"] -= 3
    score = round(_clamp(50 + sum(score_parts.values())))

    # ── 点位（区间+触发条件，不给裸单点） ──
    streak_end = _streak_end_close(flows)
    levels = {
        "close": tech.get("close"),
        "ma5": tech.get("ma5"), "ma20": tech.get("ma20"),
        "low20": tech.get("low20"), "high20": tech.get("high20"),
        "streak_end": streak_end,
    }

    # ── 风险（每条挂来源+分级） ──
    risks = []
    if rsi is not None and rsi > 80:
        risks.append({"tag": "技术", "text": f"RSI6 = {rsi}（超买区 >80），追高谨慎"})
    elif rsi is not None and rsi < 20:
        risks.append({"tag": "技术", "text": f"RSI6 = {rsi}（超卖区 <20），关注反抽"})
    to = today.get("turnover_pct")
    big_in = (today.get("r0_wan") or 0) >= 2000
    if to is not None and to >= 8:
        p10 = next((p for p in patterns if p["id"] == "P10"), None)
        risks.append({"tag": cat_map.get((p10 or {}).get("category"), "影子"),
                      "text": f"高换手 {to}%（P10：高换手日 T+5 显著跑输低换手日，t=-2.25）"})
        if big_in and gate.get("tailwind"):
            risks.append({"tag": "影子",
                          "text": "大额流入+高换手=天量分歧日（P14：顺风日子集次日净流入概率降至 44%）"})
    if gate.get("ok") and not gate.get("tailwind"):
        risks.append({"tag": "市场", "text": "非顺风（大盘或行业偏弱）：冷市规则门控生效，"
                                            "事件驱动回测普跌日命中率仅 8%（P2）"})
    if v:
        for line in valuation_reasoning("中性", v)[:2]:
            risks.append({"tag": "基本面", "text": line})

    # ── 催化剂（图谱最近事件） ──
    catalysts = [{"tag": "证据链", "date": e["date"], "text": e["title"], "url": e["url"]}
                 for e in _events_recent(root, name)]

    # ── 检查清单（条件触发式） ──
    checklist = []
    streak = ind.get("streak")
    if streak and streak > 0:
        checklist.append(f"今日主力净流入若 ≥2000 万：大额连入第 {streak} 天；"
                         f"≥3 天结束后进入 P13 时钟（结束后 T+1 历史 76% 下跌）")
    else:
        checklist.append("今日主力净流入若 ≥2000 万：新 streak 第 1 天，P13 下跌窗口关闭")
    if levels["ma5"]:
        checklist.append(f"收复 MA5（{levels['ma5']}）：超跌修复确认；"
                         f"再上 {streak_end or levels['high20']} 打开新高空间")
    if levels["ma20"]:
        checklist.append(f"跌破 MA20（{levels['ma20']}）：趋势组切换，"
                         f"P13 下降趋势组 T+5 均值 -4.8% 路径打开")
    if pend.get("date"):
        checklist.append(f"台账 pending（{pend['date']} 出具：{dir_label}）今晚放数后结算命中/未中")

    # ── 规律库概览（分级计数） ──
    pat_counts = {cat_map[c]: sum(1 for p in patterns if p["category"] == c)
                  for c in cat_map}

    return {
        "ticker": ticker, "name": name, "asof": today.get("date", tech.get("asof", "")),
        "score": score, "score_parts": score_parts,
        "direction": {"label": dir_label, "score": pend.get("score", 0),
                      "regime": pend.get("regime"), "big_prob": (pend.get("big") or {}).get("prob"),
                      "votes": vote_rows, "abstain_reason": abstain_reason},
        "ledger": {"n": st["n"], "issued": st["issued"], "abstained": st["abstained"],
                   "hit_pct": st.get("hit_pct"), "abstain_rate": (round(st["abstained"] / st["n"] * 100, 1)
                                                                    if st["n"] else None)},
        "flow_today": today, "ind": ind, "tech": tech, "regime_change": rc,
        "levels": levels, "risks": risks, "catalysts": catalysts,
        "checklist": checklist, "patterns": pat_counts,
    }
