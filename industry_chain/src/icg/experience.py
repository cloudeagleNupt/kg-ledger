"""经验规则库：网上可考的实操经验 → 结构化候选信号 → 影子验证 → 晋升/淘汰。

设计纪律（与全系统一致）：
- 经验原文只是"假设"，不是真理——每条规则编码为确定性信号函数
  （与 flow_forecast 主信号同构：flows → +1 流入 / -1 流出 / 0 弃权）；
- 注册表 data/experience_rules.json 存元数据（来源链接、假设、状态），
  状态机：shadow（影子验证，记录不影响主预测）→ active（晋升，进主投票池）
  / retired（淘汰，停用留档）；晋升 = 改注册表状态，可审计、可回滚；
- 晋升标准（track_stats 判定并页面公示）：投票样本 ≥10 且影子命中率 ≥55%；
- 每条规则带来源链接，页面可点查原文；来源只证明"有人这么说"，
  是否有效由本系统自己的前推验证说了算。
"""

import json
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[2] / "data" / "experience_rules.json"

_cache: list | None = None
_cache_mtime: float = -1.0


def load_rules() -> list[dict]:
    """读注册表（按 mtime 自刷新缓存：页面/预测高频调用不重复读盘）；
    缺失/损坏返回空列表。"""
    global _cache, _cache_mtime
    try:
        mtime = REGISTRY.stat().st_mtime
    except OSError:
        return []
    if _cache is not None and mtime == _cache_mtime:
        return _cache
    try:
        rules = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        rules = []
    _cache, _cache_mtime = rules, mtime
    return rules


# --- 信号函数（flows → +1/-1/0；与 flow_forecast.SIGNALS 同构） ---------------------

def _streak3(flows) -> int:
    """E1 主力连流3日看多（聚宽经典）：连续3日净流入赌第4日延续；连续3日净流出反向。"""
    if len(flows) < 3:
        return 0
    last3 = [f["r0_wan"] for f in flows[-3:]]
    if all(x > 0 for x in last3):
        return 1
    if all(x < 0 for x in last3):
        return -1
    return 0


def _vol_breakout(flows) -> int:
    """E2 放量突破+净流入=启动（360doc 资金驱动策略）：
    成交额 > 20 日均额 1.5 倍 且 收盘创 20 日新高 且 当日净流入为正 → 赌次日延续。"""
    if len(flows) < 21:
        return 0
    amounts = [f.get("amount_yi") for f in flows]
    closes = [f.get("close") for f in flows]
    if any(a is None for a in amounts) or any(c is None for c in closes):
        return 0
    ma20 = sum(amounts[-21:-1]) / 20
    cond = (amounts[-1] > 1.5 * ma20
            and closes[-1] >= max(closes[-20:])
            and flows[-1]["r0_wan"] > 0)
    return 1 if cond else 0


def _dip_volume(flows) -> int:
    """E3 缩量回调后放量阳线低吸（社区通行量价经验）：
    前 2 日连续下跌 且 今日放量（>1.5×前 5 日均额）收阳 且 净流入转正 → 赌次日延续。"""
    if len(flows) < 6:
        return 0
    pcts = [f.get("pct") for f in flows]
    amounts = [f.get("amount_yi") for f in flows]
    if any(p is None for p in pcts[-3:]) or any(a is None for a in amounts):
        return 0
    ma5 = sum(amounts[-6:-1]) / 5
    cond = (pcts[-2] < 0 and pcts[-3] < 0
            and amounts[-1] > 1.5 * ma5
            and pcts[-1] > 0
            and flows[-1]["r0_wan"] > 0)
    return 1 if cond else 0


def _turnover_dip(flows) -> int:
    """E4 换手沉淀反转（2026-11-30 调研实证：斯迪克高换手日 T+5 显著跑输低换手日，
    t=-2.3）：今日换手率 ≤3% → 看多 5 日；≥8% → 看空 5 日；其余弃权。
    预测目标为价格（price5），不走流向台账。"""
    to = flows[-1].get("turnover_pct")
    if to is None:
        return 0
    if to <= 3.0:
        return 1
    if to >= 8.0:
        return -1
    return 0


def _news_sentiment(flows) -> int:
    """新闻舆情影子信号（news_sentiment.py enrich 进 flows 的 news_score 符号投票）。
    无舆情数据弃权——与"舆情只做信号、不进事件图谱"的纪律一致。"""
    from icg.news_sentiment import vote_from_flows
    return vote_from_flows(flows)


_SIGNAL_FNS = {"streak3": _streak3, "vol_breakout": _vol_breakout, "dip_volume": _dip_volume,
               "turnover_dip": _turnover_dip, "news_sentiment": _news_sentiment}


def validate_price(flows: list[dict], fn, horizon: int = 5, min_hist: int = 15,
                   gate_fn=None) -> dict:
    """价格口径规则的前推验证：fn(截至 t 日数据) 投票方向 vs t+horizon 日收盘涨跌。
    gate_fn(date) → bool/None：给出时仅统计"门开"（gate_fn 返回 True）的日子——
    供冷市规则这类大盘/行业条件信号使用（如 E4 只在非顺风日启用）。
    返回 {n, hits, hit_pct, avg_fwd_pct}；无前视偏差。"""
    hits = n = 0
    rets = []
    for t in range(min_hist, len(flows) - horizon):
        if gate_fn is not None:
            g = gate_fn(flows[t]["date"])
            if g is not True:
                continue
        v = fn(flows[:t + 1])
        if v == 0:
            continue
        c0, c1 = flows[t].get("close"), flows[t + horizon].get("close")
        if not c0 or not c1:
            continue
        fwd = (c1 / c0 - 1) * 100
        n += 1
        rets.append(fwd * v)  # 方向加权收益（按信号方向计价）
        if fwd * v > 0:
            hits += 1
    return {"n": n, "hits": hits, "hit_pct": round(hits / n * 100, 0) if n else None,
            "avg_fwd_pct": round(sum(rets) / n, 2) if n else None}


def _signals_of(status: str) -> list[tuple[str, str, object]]:
    """按状态取信号：[(rule_id, 规则名, fn)]；注册表 signal 键无对应函数则跳过。"""
    out = []
    for r in load_rules():
        fn = _SIGNAL_FNS.get(r.get("signal", ""))
        if r.get("status") == status and fn:
            out.append((r["id"], r.get("name", r["id"]), fn))
    return out


def shadow_signals() -> list[tuple[str, str, object]]:
    """影子验证中的规则信号（记录投票，不影响主预测）。"""
    return _signals_of("shadow")


def active_signals() -> list[tuple[str, str, object]]:
    """已晋升的规则信号（并入 flow_forecast 主投票池）。"""
    return _signals_of("active")


def validate_rule(flows: list[dict], fn, min_hist: int = 15) -> dict:
    """单规则前推验证：从第 min_hist 日起逐日"用当时数据投票、次日验证"。
    返回 {n（投票次数）, hits, hit_pct}；无前视偏差。"""
    hits = n = 0
    for t in range(min_hist, len(flows) - 1):
        v = fn(flows[:t + 1])
        if v == 0:
            continue
        n += 1
        if (flows[t + 1]["r0_wan"] > 0) == (v > 0):
            hits += 1
    return {"n": n, "hits": hits, "hit_pct": round(hits / n * 100, 0) if n else None}
