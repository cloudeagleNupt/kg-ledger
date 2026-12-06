"""盘中轻量流水线（② 公告小时频）：抓公告 → 入库 → 规则传导 → 回测，不做行情/估值/预测台账。

    python run_intraday.py

由看门狗按整点触发（整点幂等：判重防重复入库）；也可手动执行。
LLM 不可用时自动降级规则抽取（与主流水线同策略，事件不丢）。
"""

import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.anchor_data import ANCHOR_COMPANIES
from icg.fetch_real import fetch_by_companies
from icg.pipeline import DailyPipeline

STORE = PKG_ROOT / "data" / "anchor_store.db"
EVENTS = PKG_ROOT / "data" / "events_anchor"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        files = fetch_by_companies(EVENTS, days=1, companies=ANCHOR_COMPANIES)
    except Exception as e:
        print(f"  [fetch] 盘中公告抓取失败: {e}")
        files = []
    pipe = DailyPipeline(store_path=STORE, anchor=True, kb_dir=PKG_ROOT / "kb_anchor")
    created = pipe.ingest_events(EVENTS)
    hits, preds = pipe.assess()
    backtests = pipe.backtest(PKG_ROOT / "data" / "prices_anchor.csv")
    ok, n = pipe.audit.verify_chain()
    print(f"盘中轮：抓 {len(files)} · 入库 {len(created)} · 命中 {len(hits)} · "
          f"判断 {len(preds)} · 回测 {len(backtests)} · 审计链{'通过' if ok else f'断裂@{n}'}")


if __name__ == "__main__":
    main()
