"""自选股票池（用户建池 Phase 1）：用户经门户 /pool 页添加标的，系统自动接管。

数据流：
- 注册表 data/user_pool.json：[{ticker, name, exch, added, note}]
- 添加即回填：新浪流向 300 天 merge 进 moneyflow.json + 腾讯估值快照 + 预测台账重放；
- 每日流水线（run_anchor/run_morning）把自选池并入各自公司列表的
  估值/资金面/预测步骤（事件图谱不在 Phase 1 范围，页面如实标注）；
- 删除只移出注册表，已积累数据保留（重新添加直接续用）。

    from icg.user_pool import load_pool, add_ticker, remove_ticker, as_company_tuples
"""

import json
import re
from datetime import datetime
from pathlib import Path

POOL = Path(__file__).resolve().parents[2] / "data" / "user_pool.json"
_RE_TICKER = re.compile(r"^(?:600|601|603|605|688|000|001|002|003|300|301)\d{3}$")


def load_pool() -> list[dict]:
    try:
        return json.loads(POOL.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(pool: list[dict]) -> None:
    POOL.parent.mkdir(parents=True, exist_ok=True)
    POOL.write_text(json.dumps(pool, ensure_ascii=False, indent=1), encoding="utf-8")


def exch_of(ticker: str) -> str:
    """A 股代码前缀判交易所：6 开头沪市，其余深市。"""
    return "SH" if ticker.startswith("6") else "SZ"


def add_ticker(ticker: str, name: str, note: str = "") -> tuple[bool, str]:
    """校验并注册：代码格式 / 去重 / 名称必填。返回 (成功与否, 消息)。"""
    ticker, name = ticker.strip(), name.strip()
    if not _RE_TICKER.match(ticker):
        return False, f"代码 {ticker} 非法（需为沪深 A 股 6 位代码）"
    if not name:
        return False, "名称不能为空"
    pool = load_pool()
    if any(p["ticker"] == ticker for p in pool):
        return False, f"{ticker} 已在池中"
    pool.append({"ticker": ticker, "name": name, "exch": exch_of(ticker),
                 "added": datetime.now().strftime("%Y-%m-%d"), "note": note})
    _save(pool)
    return True, f"{name}（{ticker}）已入池"


def remove_ticker(ticker: str) -> None:
    """移出注册表（历史数据保留在 moneyflow.json / flow_forecast.json，重新添加续用）。"""
    _save([p for p in load_pool() if p["ticker"] != ticker])


def as_company_tuples() -> list[tuple]:
    """转为流水线公司元组：(id, 名称, 代码, 交易所, 环节, 是否上市)。"""
    return [(f"U{p['ticker']}", p["name"], p["ticker"], p["exch"], "自选池", True)
            for p in load_pool()]


def register_into_store(store) -> int:
    """把自选池公司幂等注册进图谱库（建图谱第一步）。返回新注册数。"""
    n = 0
    for cid, name, ticker, exch, sector, listed in as_company_tuples():
        if not store.get(cid):
            store.create("Company", {
                "company_id": cid, "name": name, "ticker": ticker,
                "exchange": exch, "sector": sector, "listed": listed,
            }, created_by="user_pool")
            n += 1
    return n


def onboard(root: Path, ticker: str, name: str = "", num: int = 300) -> dict:
    """新标的一键回填：①资金面 40 天+技术面（update_moneyflow 标准步）
    ②流向深历史 num 天 merge ③腾讯估值快照 merge ④预测台账重放。返回各步计数。"""
    import json as _json

    from icg.fetch_moneyflow import fetch_flow_sina, update_moneyflow
    from icg.fetch_valuation import fetch_quotes
    from icg.flow_forecast import backfill

    root = Path(root)
    out = {"flow_days": 0, "tech": False, "quote": False, "ledger": 0}
    entry = [("U" + ticker, name, ticker, exch_of(ticker), "自选池", True)]
    # ① 标准资金面步（40 天流向 merge + 技术面 MA/RSI/量比）
    try:
        update_moneyflow(root / "data" / "moneyflow.json", entry)
        out["tech"] = True
    except Exception:
        pass
    # ② 流向深历史回填（num 天，按日期 merge）
    flows = fetch_flow_sina(ticker, exch_of(ticker), num=num)
    mf_path = root / "data" / "moneyflow.json"
    mf = _json.loads(mf_path.read_text(encoding="utf-8"))
    ent = mf.setdefault("tickers", {}).setdefault(
        ticker, {"name": name, "flow": [], "tech": {}})
    if name:
        ent["name"] = name
    old = {f["date"]: f for f in ent.get("flow", [])}
    for f in flows:
        old[f["date"]] = f
    ent["flow"] = [old[d] for d in sorted(old)]
    mf_path.write_text(_json.dumps(mf, ensure_ascii=False, indent=1), encoding="utf-8")
    out["flow_days"] = len(old)
    # ③ 估值快照（腾讯行情，单只小批量）
    try:
        quotes = fetch_quotes(entry)
        if ticker in quotes:
            v_path = root / "data" / "valuation.json"
            vd = (_json.loads(v_path.read_text(encoding="utf-8"))
                  if v_path.is_file() else {"_fetched_at": "", "tickers": {}})
            vd.setdefault("tickers", {}).setdefault(ticker, {}).update(quotes[ticker])
            v_path.write_text(_json.dumps(vd, ensure_ascii=False, indent=1), encoding="utf-8")
            out["quote"] = True
    except Exception:
        pass
    # ④ 预测台账重放（无前视）
    if ent["flow"]:
        le = backfill(root / "data" / "flow_forecast.json", ticker, ent["flow"])
        out["ledger"] = len(le["history"])
    return out
