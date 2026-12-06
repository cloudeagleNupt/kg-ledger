"""自选池管线（Phase 2）：任意股票建图谱——公告抓取→事件入库→传导判断→回测。

    python run_pool.py [--days 30] [--price-days 60]

数据流：池注册（user_pool.json）→ 巨潮按公司名抓公告（data/events_pool/）
→ DailyPipeline(seed=False) 入 data/pool_store.db → R1–R6 传导判断
→ 行情回测（data/prices_pool.csv，含沪深300基准）。
图谱经 serve_kb（pool 库）与门户 /pool 页展示；每日由 run_anchor 末尾自动续跑。
"""

import argparse
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.fetch_prices import fetch_prices  # noqa: E402
from icg.fetch_real import fetch_by_companies  # noqa: E402
from icg.pipeline import DailyPipeline  # noqa: E402
from icg.user_pool import as_company_tuples, register_into_store  # noqa: E402

STORE = PKG_ROOT / "data" / "pool_store.db"
EVENTS = PKG_ROOT / "data" / "events_pool"
PRICES = PKG_ROOT / "data" / "prices_pool.csv"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="公告回溯天数（默认 30）")
    ap.add_argument("--price-days", type=int, default=60, help="行情回溯天数（默认 60）")
    ap.add_argument("--skip-fetch", action="store_true", help="跳过公告抓取（只跑入库/判断/回测）")
    ap.add_argument("--skip-prices", action="store_true", help="跳过行情拉取")
    ap.add_argument("--mock", action="store_true",
                    help="离线规则抽取（MockLLM，不调真实 LLM——演示/排障/省配额用）")
    args = ap.parse_args()

    companies = as_company_tuples()
    if not companies:
        print("自选池为空（data/user_pool.json）——先在门户 /pool 页添加标的。")
        return
    print(f"自选池：{'、'.join(f'{n}（{t}）' for _, n, t, *_ in companies)}")

    if not args.skip_prices:
        try:
            n = fetch_prices(PRICES, days=args.price_days, companies=companies)
            print(f"行情：{n} 条（prices_pool.csv）")
        except Exception as e:
            print(f"  [prices] 行情拉取失败（不阻塞）: {e}")

    if not args.skip_fetch:
        try:
            files = fetch_by_companies(EVENTS, days=args.days, companies=companies)
            print(f"公告：新抓 {len(files)} 条（近 {args.days} 天）")
        except Exception as e:
            print(f"  [fetch] 公告抓取失败（不阻塞）: {e}")

    llm = None
    if args.mock:
        from aml.llm import MockLLM
        llm = MockLLM()
        print("离线规则抽取模式（--mock，不调 LLM）")
    pipe = DailyPipeline(store_path=STORE, anchor=False, kb_dir=None, seed=False, llm=llm)
    n_reg = register_into_store(pipe.store)
    if n_reg:
        print(f"池注册：新注册公司 {n_reg} 家")
    result = pipe.run(EVENTS, PRICES)
    print(f"事件：新入库 {len(result.events)} 条")
    print(f"判断：新产生 {len(result.predictions)} 条")
    print(f"回测：新评估 {len(result.backtests)} 条")
    for note in result.notes:
        print(note)


if __name__ == "__main__":
    main()
