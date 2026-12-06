"""资金流向预测·自学习跟踪：每日出具次日主力净流入方向预测，收盘后验证，胜率台账积累。

设计纪律（与系统"诚实优先"一致）：
- 预测对象是资金流向本身（次日主力净流入 r0 的符号），不是股价——
  三模型共识已证明本标的上"流向→股价"无统计基础，不预测没有基础的东西；
- 权重为**状态条件权重**：按近 regime_window 日流向符号延续率识别当前
  趋势态/回归态/混沌态，再取该状态桶在全历史逐日重放学出的命中率——
  解决"权重在趋势态学到、评估落在回归态"的失效根因（2026-11 复盘结论）；
- 出具线 abstain_score 以下**弃权不出具**；台账只作验证记录（不再供权重）；
- backfill() 对历史行情做严格前推重放（每日只用当时之前的数据），无前视偏差。

    from icg.flow_forecast import backfill, update_ledger, load_ledger
"""

import json
from pathlib import Path

from icg.model_config import cfg as _mcfg


# --- 基础信号（各出 +1 流入 / -1 流出 / 0 弃权 一票；假设均可审计） ----------------

def _sig_streak(flows) -> int:
    """动量延续：主力连续净流入/流出 ≥2 日，赌延续。"""
    streak = 0
    for f in reversed(flows):
        s = 1 if f["r0_wan"] > 0 else (-1 if f["r0_wan"] < 0 else 0)
        if s == 0 or (streak and s != (1 if streak > 0 else -1)):
            break
        streak += s
    return (1 if streak >= 2 else (-1 if streak <= -2 else 0))


def _sig_extreme_revert(flows) -> int:
    """极端分位回归：今日净流入处历史 ≥80% 分位赌次日回落流出，≤20% 分位赌回流。"""
    hi, lo = _mcfg("flow.pctile_alert_hi") or 80, _mcfg("flow.pctile_alert_lo") or 20
    r0 = [f["r0_wan"] for f in flows]
    pctile = sum(1 for x in r0 if x <= r0[-1]) / len(r0) * 100
    if pctile >= hi:
        return -1
    if pctile <= lo:
        return 1
    return 0


def _sig_momentum5(flows) -> int:
    """5 日动量：近 5 日累计净流入方向延续。"""
    if len(flows) < 5:
        return 0
    s5 = sum(f["r0_wan"] for f in flows[-5:])
    return 1 if s5 > 0 else (-1 if s5 < 0 else 0)


def _sig_range_game(flows) -> int:
    """高抛低吸节奏：今日大额流入（≥big_day_wan）赌次日派发流出，大额流出赌次日低吸流入。"""
    big = _mcfg("flow.big_day_wan") or 2000
    r0 = flows[-1]["r0_wan"]
    if r0 >= big:
        return -1
    if r0 <= -big:
        return 1
    return 0


SIGNALS = [("streak", "动量延续（连流≥2日）", _sig_streak),
           ("revert", "极端分位回归（≥80%分位回落）", _sig_extreme_revert),
           ("mom5", "5 日动量延续", _sig_momentum5),
           ("range", "高抛低吸节奏（大额后反向）", _sig_range_game)]


def _all_signals() -> list:
    """主投票池 = 基础信号 + 经验库已晋升信号（experience_rules.json status=active）。"""
    from icg.experience import active_signals
    return SIGNALS + [(rid, name, fn) for rid, name, fn in active_signals()]


# --- 大资金流入概率（条件频率估计 + 收缩 + 校准跟踪） ------------------------------

def _cond_amount_up(w: list[dict]) -> bool:
    """成交额较前日放大 ≥20%（量能抬升常伴随后续大额流向）。"""
    if len(w) < 2:
        return False
    a0, a1 = w[-2].get("amount_yi"), w[-1].get("amount_yi")
    return bool(a0 and a1 and a1 >= a0 * 1.2)


def _big_conds() -> list:
    big = _mcfg("flow.big_day_wan") or 2000
    return [("streak2", "连续流入≥2日", lambda w: _sig_streak(w) == 1),
            ("big_today", f"今日大额流入（≥{big}万）", lambda w: w[-1]["r0_wan"] >= big),
            ("mom5_pos", "5 日动量为正", lambda w: _sig_momentum5(w) == 1),
            ("pctile_hi", "今日处流入高分位（≥80%）", lambda w: _sig_extreme_revert(w) == -1),
            ("amount_up", "成交额较前日放大≥20%", _cond_amount_up),
            # P14 天量分歧日：大额流入+换手≥8% → 次日承接衰减（305 天 48 次，次日大额 38% vs 基准 50.7%，p=0.046）
            ("vol_div", "天量分歧日（大额流入+换手≥8%）",
             lambda w: w[-1]["r0_wan"] >= big and (w[-1].get("turnover_pct") or 0) >= 8.0)]


def big_inflow_prob(flows: list[dict]) -> dict:
    """次日主力**大额净流入**（≥ flow.big_day_wan）概率估计，可复算、可校准。

    估计量 = 当日激活条件的条件频率按样本量加权平均；每个条件的历史频率
    向基准频率收缩（shrinkage α，样本越少收缩越重）；无激活条件退回基准。
    钳制 [2%, 95%]：小样本下不说满话。样本对 < big_min_hist 不出具（prob=None）。

    最特异条件优先：vol_div（天量分歧日，P14）激活且有历史时，概率直接取
    该条件的收缩频率，不再与其他条件混合——大额流入+高换手的交互效应对
    次日承接的压制已被实测（38% vs 基准 50.7%），与宽松条件池平均会稀释信号。
    """
    big = _mcfg("flow.big_day_wan") or 2000
    shrink = _mcfg("forecast.big_shrink") or 8
    min_hist = _mcfg("forecast.big_min_hist") or 15
    # 样本对：(截至 t 日的可见窗口, t+1 日是否大额净流入)——只用已发生数据，无前视
    samples = [(flows[:t + 1], flows[t + 1]["r0_wan"] >= big)
               for t in range(1, len(flows) - 1)]
    if len(samples) < min_hist:
        return {"prob": None, "base": None, "conds": [], "n": len(samples), "big_wan": big}
    base = sum(1 for _, o in samples if o) / len(samples)
    conds, active, vol_div_est = [], [], None
    for key, label, fn in _big_conds():
        subset = [(w, o) for w, o in samples if fn(w)]
        cur = fn(flows)
        if not subset:
            conds.append({"key": key, "label": label, "active": cur, "n": 0})
            continue
        k = sum(1 for _, o in subset if o)
        est = (k + shrink * base) / (len(subset) + shrink)
        conds.append({"key": key, "label": label, "active": cur, "n": len(subset),
                      "freq": round(k / len(subset) * 100, 0), "est": round(est * 100, 0)})
        if cur:
            if key == "vol_div":
                vol_div_est = est
            else:
                active.append((est, len(subset)))
    if vol_div_est is not None:
        prob = vol_div_est  # 最特异条件（P14 交互效应）覆盖混合估计
    else:
        prob = (sum(e * n for e, n in active) / sum(n for _, n in active)) if active else base
    prob = min(max(prob, 0.02), 0.95)
    return {"prob": round(prob, 3), "base": round(base, 3), "conds": conds,
            "n": len(samples), "big_wan": big}


def _regime(flows: list[dict], end: int | None = None) -> tuple[str, float | None]:
    """状态识别：近 regime_window 个交易日的流向符号延续率判趋势/回归。

    延续率 = 相邻交易日 r0 符号一致的比例（>trend_hi 趋势态，<revert_lo 回归态，
    之间为混沌态）。end 指定截止下标（含），缺省用最新数据（无前视）。"""
    window = _mcfg("forecast.regime_window") or 10
    hi = _mcfg("forecast.trend_hi") or 0.55
    lo = _mcfg("forecast.revert_lo") or 0.45
    end = len(flows) - 1 if end is None else end
    start = end - window
    if start < 0:
        return "mixed", None
    pairs = [(flows[i]["r0_wan"] > 0) == (flows[i + 1]["r0_wan"] > 0)
             for i in range(start, end)]
    rate = sum(pairs) / len(pairs)
    if rate >= hi:
        return "trend", round(rate, 2)
    if rate <= lo:
        return "revert", round(rate, 2)
    return "mixed", round(rate, 2)


def _weights(flows: list[dict]) -> dict:
    """状态条件权重（替代旧台账权重）：在全历史逐日重放各信号投票，
    按"当日状态"分桶统计次日命中率，取当前状态桶的命中率为权重。
    样本不足（< learn_min_votes）走学习期低权重 0.25；命中率 ≤50% 归零。"""
    learn_min = _mcfg("forecast.learn_min_votes") or 5
    regime_now, _ = _regime(flows)
    signals = _all_signals()
    stats: dict[tuple[str, str], list[int]] = {}
    for t in range(15, len(flows) - 1):
        r_t, _ = _regime(flows, end=t)
        if r_t == "mixed":
            continue  # 混沌日不贡献学习样本（两种状态都难学出规律）
        actual = flows[t + 1]["r0_wan"] > 0
        for name, _, fn in signals:
            v = fn(flows[:t + 1])
            if not v:
                continue
            st = stats.setdefault((name, r_t), [0, 0])
            st[1] += 1
            if (v > 0) == actual:
                st[0] += 1
    weights = {}
    for name, _, _ in signals:
        h, n = stats.get((name, regime_now), [0, 0])
        weights[name] = 0.25 if n < learn_min else round(max(h / n - 0.5, 0.0) * 2, 3)
    return weights


def forecast_next(flows: list[dict], history: list[dict]) -> dict:
    """用截至今日的行情出具次日主力净流入方向预测。

    权重为状态条件权重（按近 regime_window 日符号延续率判当前趋势/回归，
    取该状态桶学习出的命中率）；history 参数保留兼容（旧台账权重已弃用，
    台账转纯验证记录）。返回 {votes, weights, regime, regime_rate, score, direction, big}；
    direction ∈ {+1 偏流入, -1 偏流出, 0 弃权}。
    """
    votes = {name: fn(flows) for name, _, fn in _all_signals()}
    from icg.experience import shadow_signals
    shadow = {rid: fn(flows) for rid, _, fn in shadow_signals()}
    w = _weights(flows)
    regime, regime_rate = _regime(flows)
    score = round(sum(w[k] * votes[k] for k in w), 3)
    abstain = _mcfg("forecast.abstain_score") or 0.3
    direction = 1 if score >= abstain else (-1 if score <= -abstain else 0)
    return {"votes": votes, "shadow": shadow, "weights": w,
            "regime": regime, "regime_rate": regime_rate,
            "score": score, "direction": direction,
            "big": big_inflow_prob(flows)}


def _eval_pending(pending: dict, flows: list[dict]) -> dict | None:
    """待定预测遇到新行情：取发行日之后首个交易日的 r0 符号为实际值，判定命中。

    弃权预测（direction=0）不参与胜率统计（actual 记实际值但 hit 记 None）。
    还没有新交易日数据返回 None（保持待定）。
    """
    later = [f for f in flows if f["date"] > pending["date"]]
    if not later:
        return None
    actual = later[0]["r0_wan"]
    done = dict(pending)
    done["target_date"] = later[0]["date"]
    done["actual"] = actual
    if done.get("big") and done["big"].get("prob") is not None:
        done["big_actual"] = actual >= (done["big"].get("big_wan") or 2000)
    if pending["direction"] == 0:
        done["hit"] = None
    else:
        done["hit"] = (actual > 0) == (pending["direction"] > 0)
    return done


def _atomic_write_json(path: Path, data: dict) -> None:
    """原子写 JSON：先写临时文件再 os.replace——台账每标的各写一次全量文件，
    非原子写会在窗口期产生空/截断文件（2026-11-29 晨跑并发读取实测踩坑）。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    import os
    os.replace(tmp, path)


def update_ledger(json_path: str | Path, ticker: str, flows: list[dict]) -> dict:
    """每日流水线调用：先结算昨日待定预测，再出具次日新预测。幂等（同日重复跑不重复出具）。"""
    json_path = Path(json_path)
    data = {}
    if json_path.is_file():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    ent = data.setdefault(ticker, {"history": [], "pending": None})
    history, pending = ent["history"], ent.get("pending")
    today = flows[-1]["date"]
    if pending:
        done = _eval_pending(pending, flows)
        if done:
            history.append(done)
            pending = None
    if pending is None and ent.get("_issued_date") != today:
        # 出具次日预测；_issued_date 防同日重复出具（幂等）
        fc = forecast_next(flows, history)
        pending = {"date": today, **fc}
        ent["_issued_date"] = today
    keep = _mcfg("forecast.track_keep") or 120
    ent["history"] = history[-keep:]
    ent["pending"] = pending
    _atomic_write_json(json_path, data)
    return ent


def backfill(json_path: str | Path, ticker: str, flows: list[dict]) -> dict:
    """历史前推重放：从第 6 个交易日起逐日"用当时数据预测次日、次日验证"，
    生成无前视偏差的种子台账。重复调用会先清空该标的历史再重放（幂等）。"""
    json_path = Path(json_path)
    data = {}
    if json_path.is_file():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    ent = {"history": [], "pending": None, "_issued_date": None}
    data[ticker] = ent
    for t in range(5, len(flows) - 1):
        window = flows[:t + 1]           # 截至 t 日的可见数据
        nxt = flows[t + 1]               # t+1 日实际值（验证用）
        fc = forecast_next(window, ent["history"])
        fc = {"date": window[-1]["date"], **fc}
        done = _eval_pending(fc, [window[-1], nxt])
        ent["history"].append(done)
    keep = _mcfg("forecast.track_keep") or 120
    ent["history"] = ent["history"][-keep:]
    ent["pending"] = {"date": flows[-1]["date"], **forecast_next(flows, ent["history"])}
    _atomic_write_json(json_path, data)
    return ent


def load_ledger(path: str | Path) -> dict:
    """渲染层读取：{ticker: {history, pending}}；文件缺失/损坏返回 {}。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def track_stats(history: list[dict]) -> dict:
    """台账统计：总出具/弃权/命中率 + 各信号命中率 + 大额概率校准 + 影子规则验证。"""
    issued = [h for h in history if h["direction"] != 0 and h.get("hit") is not None]
    hits = sum(1 for h in issued if h["hit"])
    per = {}
    for name, label, _ in _all_signals():
        voted = [h for h in history if h["votes"].get(name) and h.get("actual") is not None]
        if voted:
            vh = sum(1 for h in voted if (h["actual"] > 0) == (h["votes"][name] > 0))
            per[name] = {"label": label, "n": len(voted),
                         "hit_pct": round(vh / len(voted) * 100, 0)}
    st = {"n": len(history), "issued": len(issued), "abstained": len(history) - len(issued),
          "hit_pct": round(hits / len(issued) * 100, 0) if issued else None,
          "signals": per}
    # 大额流入概率校准：Brier 分数（越低越好）+ 预测概率分桶对照实际发生率
    bigs = [h for h in history if h.get("big") and h.get("big_actual") is not None]
    if bigs:
        brier = sum((h["big"]["prob"] - (1.0 if h["big_actual"] else 0.0)) ** 2
                    for h in bigs) / len(bigs)
        occ = sum(1 for h in bigs if h["big_actual"])
        buckets = {}
        for lo, hi in ((0.0, 0.3), (0.3, 0.6), (0.6, 1.01)):
            sub = [h for h in bigs if lo <= h["big"]["prob"] < hi]
            if sub:
                buckets[f"{int(lo * 100)}–{int(min(hi, 1.0) * 100)}%"] = {
                    "n": len(sub),
                    "avg_p": round(sum(h["big"]["prob"] for h in sub) / len(sub) * 100, 0),
                    "occ_pct": round(sum(1 for h in sub if h["big_actual"]) / len(sub) * 100, 0)}
        st["big"] = {"n": len(bigs), "occ_pct": round(occ / len(bigs) * 100, 0),
                     "brier": round(brier, 3), "buckets": buckets}
    # 经验规则影子验证：每条规则的逐日投票命中率与晋升判定（样本≥10 且命中率≥55% 可晋升）
    from icg.experience import load_rules
    rules = []
    for r in load_rules():
        rid = r.get("id", "")
        status = r.get("status", "shadow")
        if status == "active" and rid in per:
            # 已晋升：影子列改显示主投票池战绩（晋升后不再记影子票）
            rules.append({"id": rid, "name": r.get("name", rid), "url": r.get("url", ""),
                          "source": r.get("source", ""), "hypothesis": r.get("hypothesis", ""),
                          "status": status, "n": per[rid]["n"], "hit_pct": per[rid]["hit_pct"],
                          "promotable": False, "signal": r.get("signal", ""),
                          "target": r.get("target", ""), "gate": r.get("gate", "")})
            continue
        voted = [h for h in history if h.get("shadow", {}).get(rid)
                 and h.get("actual") is not None]
        hp = None
        if voted:
            vh = sum(1 for h in voted
                     if (h["actual"] > 0) == (h["shadow"][rid] > 0))
            hp = round(vh / len(voted) * 100, 0)
        promotable = (status == "shadow" and hp is not None
                      and len(voted) >= 10 and hp >= 55)
        rules.append({"id": rid, "name": r.get("name", rid), "url": r.get("url", ""),
                      "source": r.get("source", ""), "hypothesis": r.get("hypothesis", ""),
                      "status": status, "n": len(voted), "hit_pct": hp,
                      "promotable": promotable, "signal": r.get("signal", ""),
                      "target": r.get("target", ""), "gate": r.get("gate", "")})
    st["rules"] = rules
    return st
