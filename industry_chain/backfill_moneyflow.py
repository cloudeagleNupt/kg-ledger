"""资金流向历史深回填：新浪 MoneyFlow 接口 num 参数最大可取约 300 个交易日。

    python backfill_moneyflow.py [num]     # 默认 300

每日流水线 update_moneyflow 只取近 40 天（增量更新够新即可）；
本脚本用于一次性/补录式深挖历史（新标的入库、重建数据集）。
合并语义与 update_moneyflow 一致：按日期 merge，已有记录保留、缺失补入。
执行前自动备份 data/moneyflow.json 到 data/backups/。
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.data_providers import fetch_flow  # noqa: E402
from icg.news_sentiment import enrich_flows  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    num = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    path = PKG_ROOT / "data" / "moneyflow.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    bak = PKG_ROOT / "data" / "backups" / f"moneyflow_before_backfill_{datetime.now():%Y%m%d_%H%M%S}.json"
    bak.parent.mkdir(parents=True, exist_ok=True)
    bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"已备份 → {bak.name}")
    tickers = data["tickers"]
    sentiment_path = PKG_ROOT / "data" / "news_sentiment.json"
    sentiment_all = (json.loads(sentiment_path.read_text(encoding="utf-8"))
                     if sentiment_path.is_file() else {})
    for tk in sorted(tickers):
        exch = "SH" if tk.startswith("6") else "SZ"
        try:
            flows, source = fetch_flow(tk, exch, num=num)
            if flows:
                old = {f["date"]: f for f in tickers[tk].get("flow", [])}
                n0 = len(old)
                for f in flows:
                    if f["date"] in old:  # 已入库的 sina 天不被 fallback 覆盖（口径优先）
                        continue
                    old[f["date"]] = f
                merged = [old[d] for d in sorted(old)]
                enriched = enrich_flows(merged, sentiment_all.get(tk, {}))
                tickers[tk]["flow"] = merged
                tag = f"（fallback={source}）" if source != "sina" else ""
                print(f"  {tk}: {n0} → {len(old)} 天（最早 {min(old)}）{tag}"
                      f"{f' · 舆情{enriched}天' if enriched else ''}")
            time.sleep(0.3)
        except Exception as e:
            print(f"  {tk}: 失败 {e}")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("moneyflow.json 已更新")


if __name__ == "__main__":
    main()
