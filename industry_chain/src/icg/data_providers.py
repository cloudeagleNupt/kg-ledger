"""数据源 fallback 链：主源失败按序回退，逐天/逐标打 source 标签。

口径注记（重要）：新浪资金流向为净流入口径，东财（akshare 通道）为资金重分配口径，
两者数值不可互换——仅同日主力流向符号可对照（见 fetch_moneyflow.fetch_flow_em_check）。
fallback 回填的天记录带 ``flow_source='em'``：方向类消费（台账投票符号）安全；
幅度类统计（r0 绝对值、流入率分位）在混排天上需注意口径差异。
行情快照同理：腾讯主源缺失的标的用东财现货兜底，标 ``_source='em'``。
"""

from icg.fetch_moneyflow import fetch_flow_sina


def _ak_flow_df(ticker: str):
    import akshare as ak
    market = "sh" if ticker.startswith("6") else "sz"
    return ak.stock_individual_fund_flow(stock=ticker, market=market)


def _ak_flow_rows(ticker: str, df=None) -> list[dict]:
    """东财个股资金流（akshare）归一化为新浪行形状。

    EM 口径无全口径净流入/成交额等价字段：net_wan 以主力净额近似、amount_yi=None，
    记录标 flow_source='em' 提示下游口径差异。"""
    df = df if df is not None else _ak_flow_df(ticker)
    out = []
    for _, r in df.iterrows():
        try:
            main_wan = round(float(r["主力净流入-净额"]) / 1e4, 1)
            out.append({
                "date": str(r["日期"]),
                "close": float(r["收盘价"]),
                "pct": round(float(r["涨跌幅"]), 2),
                "turnover_pct": round(float(r["换手率"]), 2),
                "net_wan": main_wan,
                "r0_wan": main_wan,
                "amount_yi": None,
                "flow_source": "em",
            })
        except (KeyError, ValueError, TypeError):
            continue
    out.sort(key=lambda x: x["date"])
    return out


def fetch_flow(ticker: str, exch: str, num: int = 40, ak_df=None) -> tuple[list[dict], str]:
    """资金流向带 fallback：新浪优先，失败或空结果回退东财（akshare）。

    ak_df 供测试注入（伪造 DataFrame）。返回 (rows, source)，source ∈ {'sina','em'}。"""
    try:
        rows = fetch_flow_sina(ticker, exch, num=num)
        if rows:
            return rows, "sina"
    except Exception:
        pass
    return _ak_flow_rows(ticker, df=ak_df), "em"


def _ak_spot_quotes() -> dict:
    import akshare as ak
    df = ak.stock_zh_a_spot_em()
    out = {}
    for _, r in df.iterrows():
        def f(col):
            v = r[col]
            return float(v) if v == v else None
        out[str(r["代码"])] = {
            "price": f("最新价"), "pct": f("涨跌幅"), "high": f("最高"), "low": f("最低"),
            "amount_wan": (f("成交额") or 0) / 1e4 if f("成交额") is not None else None,
            "turnover_pct": f("换手率"), "_source": "em",
        }
    return out


def fetch_quotes_with_fallback(codes: list[tuple], primary, spot=None) -> dict:
    """批量行情带 fallback：primary(codes) 为主源（腾讯），返回 {ticker: quote}；
    缺失或 price 为空的标的用东财现货兜底（标 _source='em'）。

    spot 供测试注入（伪造 {code: quote}，免拉全市场快照）。"""
    got = dict(primary(codes))
    missing = [tk for tk, _ in codes if tk not in got or not got.get(tk, {}).get("price")]
    if missing:
        spot = spot if spot is not None else _ak_spot_quotes()
        for tk in missing:
            q = spot.get(tk)
            if q:
                got[tk] = dict(q)
    return got
