"""市场上下文层：大盘（创业板指数）+ 行业热度（自产篮子）——个股信号的第二、三层门。

    from icg.market_ctx import build_market_ctx, load_market_ctx, gate_state

数据源（全部免费可达）：
- 创业板指 sz399006：腾讯 ifzq 日K（与行情同源通道）；
- 行业篮子：用本系统池内标的等权合成——功能材料链（anchor 池）与 AI 算力链（icg 池），
  零外部依赖、口径自控、每日随 moneyflow.json 自然延伸。

纪律：本层只做"门"（何时信号可用/置信升降），不直接产生买卖方向。
"""

import json
import urllib.request
from pathlib import Path

_INDEX_URL = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
              "?param=sz399006,day,,,{days},qfq")
_UA = {"User-Agent": "Mozilla/5.0 (KG-Ledger research)"}


def fetch_index(days: int = 320) -> list[dict]:
    """创业板指日序列：[{date, close, pct}] 升序；失败返回 []。"""
    try:
        req = urllib.request.Request(_INDEX_URL.format(days=days), headers=_UA)
        data = json.loads(urllib.request.urlopen(req, timeout=10).read()
                          .decode("utf-8", errors="replace"))
        rows = data["data"]["sz399006"].get("qfqday") or data["data"]["sz399006"]["day"]
        out = []
        prev = None
        for r in rows:
            close = float(r[2])
            out.append({"date": r[0], "close": close,
                        "pct": round((close / prev - 1) * 100, 2) if prev else 0.0})
            prev = close
        return out
    except Exception:
        return []


def basket_series(mf: dict, tickers: set[str]) -> list[dict]:
    """池内标的等权涨跌篮子：[{date, pct}]（当日有数据标的的均值）。"""
    by_date: dict[str, list[float]] = {}
    for tk in tickers:
        for f in mf.get(tk, {}).get("flow", []):
            if f.get("pct") is not None:
                by_date.setdefault(f["date"], []).append(f["pct"])
    return [{"date": d, "pct": round(sum(v) / len(v), 2)}
            for d, v in sorted(by_date.items()) if v]


def build_market_ctx(json_path: str | Path, mf: dict,
                     anchor_tickers: set[str]) -> dict:
    """构建并写盘：创业板指数 + 两条行业篮子。返回 ctx dict。"""
    icg_tickers = set(mf.keys()) - set(anchor_tickers)
    ctx = {
        "chinext": fetch_index(),
        "basket_anchor": basket_series(mf, set(anchor_tickers)),
        "basket_icg": basket_series(mf, icg_tickers),
    }
    json_path = Path(json_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf-8")
    return ctx


def load_market_ctx(path: str | Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _ma(rows: list[dict], n: int) -> float | None:
    closes = [r["close"] for r in rows[-n:]]
    return sum(closes) / n if len(closes) >= n else None


def gate_state(ctx: dict) -> dict:
    """当前大盘/行业状态：创业板 5 日动量 + 与 MA20 关系 + 两篮子 5 日涨跌。
    tailwind=True 表示大盘与行业均顺风（个股信号置信可上调）。"""
    out = {"ok": False}
    cx = ctx.get("chinext", [])
    if len(cx) >= 21:
        mom5 = round((cx[-1]["close"] / cx[-6]["close"] - 1) * 100, 2)
        ma20 = _ma(cx, 20)
        out.update({"chinext_mom5": mom5,
                    "chinext_above_ma20": bool(ma20 and cx[-1]["close"] >= ma20),
                    "chinext_date": cx[-1]["date"]})
    for name, key in (("anchor", "basket_anchor"), ("icg", "basket_icg")):
        rows = ctx.get(key, [])
        if len(rows) >= 6:
            out[f"{key}_sum5"] = round(sum(r["pct"] for r in rows[-5:]), 2)
            out[f"{key}_date"] = rows[-1]["date"]
    out["ok"] = bool(cx) and "chinext_mom5" in out
    out["tailwind"] = bool(out.get("chinext_mom5", -99) > 0
                           and out.get("chinext_above_ma20")
                           and out.get("basket_anchor_sum5", -99) > 0)
    return out


def gate_state_at(ctx: dict, date: str, basket_key: str = "basket_anchor") -> bool | None:
    """某历史日的顺风判定：创业板 5 日动量>0 且 站上MA20 且 行业篮子 5 日累计>0。
    数据不足返回 None（调用方按"不启用门"处理，不冤枉历史信号）。"""
    cx = ctx.get("chinext", [])
    bk = ctx.get(basket_key, [])
    cx_i = next((i for i, r in enumerate(cx) if r["date"] == date), None)
    bk_i = next((i for i, r in enumerate(bk) if r["date"] == date), None)
    if cx_i is None or bk_i is None or cx_i < 20 or bk_i < 4:
        return None
    mom5 = cx[cx_i]["close"] / cx[cx_i - 5]["close"] - 1
    ma20 = sum(r["close"] for r in cx[cx_i - 19:cx_i + 1]) / 20
    above = cx[cx_i]["close"] >= ma20
    sum5 = sum(r["pct"] for r in bk[bk_i - 4:bk_i + 1])
    return bool(mom5 > 0 and above and sum5 > 0)
