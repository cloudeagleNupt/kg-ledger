"""真实行情拉取（akshare）→ prices.csv（供 T+1 回测）。

A 股用 ak.stock_zh_a_hist（前复权日线，含涨跌幅列）；
英伟达等美股用 ak.stock_us_daily 计算涨跌。akshare 未安装时优雅降级。
"""

import csv
import time
from datetime import datetime, timedelta
from pathlib import Path

from icg.seed_data import COMPANIES


def _with_retry(fn, retries: int = 2, base_sleep: float = 1.5):
    """指数退避重试（akshare 接口限流频发）。"""
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as e:
            if attempt == retries:
                raise
            time.sleep(base_sleep * (2 ** attempt))


def fetch_prices(out_csv: str | Path, days: int = 15, companies: list[tuple] | None = None) -> int:
    """拉取上市标的近 N 天日线涨跌幅，写 prices.csv（companies 缺省为 AI 算力链种子库）。"""
    try:
        import akshare as ak
    except ImportError:
        print("akshare 未安装（.venv/Scripts/pip install akshare），跳过行情拉取")
        return 0

    start = (datetime.now() - timedelta(days=days)).strftime("%Y%m%d")
    end = datetime.now().strftime("%Y%m%d")
    rows = []
    pool = COMPANIES if companies is None else companies
    for cid, name, ticker, exch, sector, listed in pool:
        if not listed or not ticker:
            continue
        try:
            if exch in ("SH", "SZ"):
                # 新浪通道（东财接口在本机网络被封）：symbol 带交易所前缀，涨跌幅用收盘价算
                sym = ("sh" if exch == "SH" else "sz") + ticker
                df = _with_retry(lambda: ak.stock_zh_a_daily(
                    symbol=sym, start_date=start, end_date=end, adjust="qfq"))
                closes = df["close"].tolist()
                dates = df["date"].astype(str).tolist()
                for i in range(1, len(closes)):
                    pct = round((closes[i] / closes[i - 1] - 1) * 100, 2)
                    rows.append({"date": dates[i][:10], "ticker": ticker, "pct_change": pct})
            elif exch == "NASDAQ":
                df = _with_retry(lambda: ak.stock_us_daily(symbol=ticker, adjust="qfq"))
                df = df.tail(days)
                closes = df["close"].tolist()
                dates = df["date"].astype(str).tolist()
                for i in range(1, len(closes)):
                    pct = round((closes[i] / closes[i - 1] - 1) * 100, 2)
                    rows.append({"date": dates[i][:10], "ticker": ticker, "pct_change": pct})
        except Exception as e:
            print(f"  {name}({ticker}) 行情失败: {e}")
        time.sleep(0.3)  # 礼貌限速，避免限流
    out_csv = Path(out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    # A3：沪深300 基准指数（同新浪通道），供回测统计做大盘剥离
    try:
        df = _with_retry(lambda: ak.stock_zh_index_daily(symbol="sh000300"))
        df = df[df["date"].astype(str) >= f"{start[:4]}-{start[4:6]}-{start[6:]}"]
        closes = df["close"].tolist()
        dates = df["date"].astype(str).tolist()
        for i in range(1, len(closes)):
            pct = round((closes[i] / closes[i - 1] - 1) * 100, 2)
            rows.append({"date": dates[i][:10], "ticker": "SH000300", "pct_change": pct})
    except Exception as e:
        print(f"  沪深300 基准指数行情失败: {e}")
    # 合并而非覆盖：历史行情是回测与"公告前位置"特征的基础资产，每日只增量更新
    # （教训：2026-10 前覆盖式写法导致历史行情逐日丢失，位置特征无法计算）
    merged: dict[tuple[str, str], float] = {}
    if out_csv.is_file():
        for r in csv.DictReader(open(out_csv, encoding="utf-8")):
            merged[(r["date"], r["ticker"])] = float(r["pct_change"])
    for r in rows:
        merged[(r["date"], r["ticker"])] = float(r["pct_change"])
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "ticker", "pct_change"])
        for (d, t), p in sorted(merged.items()):
            w.writerow([d, t, p])
    return len(rows)