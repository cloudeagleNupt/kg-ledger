"""产业链传导监测 · 每日运行入口。

    python run_daily.py                 # 处理 data/events/pending/ 下的事件
    python run_daily.py --prices data/prices.csv   # 附带 T+1 回测

事件文本放 data/events/pending/*.md，运行后移入 done/。
接真实 LLM：设 AML_LLM_API_KEY（OpenAI 兼容端点，见 aml.llm）。
"""

import argparse
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.pipeline import DailyPipeline  # noqa: E402
from icg.report import generate_daily  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", default=str(PKG_ROOT / "data" / "events"))
    ap.add_argument("--prices", default=str(PKG_ROOT / "data" / "prices.csv"))
    args = ap.parse_args()

    pipe = DailyPipeline()
    result = pipe.run(args.events, args.prices if Path(args.prices).is_file() else None)

    print(f"入库事件：{len(result.events)} 条")
    print(f"规则命中：{len(result.hits)} 条")
    for h in result.hits:
        print(f"  {h.summary}")
    print(f"\n影响判断：{len(result.predictions)} 条（均已引用命中规则并进审计链）")
    print(f"回测：{len(result.backtests)} 条")
    for note in result.notes:
        print(note)
    out = generate_daily(result, PKG_ROOT / "output" / "daily_report.html")
    print(f"\n日报：{out}")


if __name__ == "__main__":
    main()
