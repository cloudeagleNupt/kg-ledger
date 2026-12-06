"""企业视角基准评测：三种反洗钱方案在同一批带标签账户上的运营对比。

    python run_benchmark.py

三方对照：
  传统方案  —— 仅以央行大额报告标准（R1）告警（多数机构现状）
  纯 LLM    —— LLM 看账户档案自由判断（黑盒，监管不可审计）
  本系统    —— 本体+规则判定，LLM 仅辅助（证据链+审计）

输出企业关心的运营指标：告警量、误报复核工时、漏报敞口、证据完整度。
离线时"纯 LLM"列为朴素阈值直觉模拟；设 AML_LLM_API_KEY 后评真实模型。
完整结果 -> outputs/benchmark.json
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.benchmark import run_benchmark  # noqa: E402

_NAMES = {"traditional": "传统大额规则", "llm": "纯 LLM 判定", "ours": "本系统(本体+规则)"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = run_benchmark()
    print(f"评测集：{r['accounts']} 个账户（{r['illicit']} 个洗钱 / {r['accounts'] - r['illicit']} 个正常）"
          f" · LLM 后端：{r['llm_backend']}\n")

    print(f"{'方案':<20}{'告警量':>6}{'误报':>5}{'漏报':>5}{'误报复核工时':>10}{'证据完整度':>9}   精确率/召回率")
    for key in ("traditional", "llm", "ours"):
        k, m, ec = r["kpi"][key], r["kpi"][key]["confusion"], r["evidence_completeness"][key]
        print(f"{_NAMES[key]:<20}{k['alerts']:>6}{m['fp']:>5}{m['fn']:>5}"
              f"{k['fp_review_hours']:>9.1f}h{ec:>9.0%}   {m['precision']:.0%} / {m['recall']:.0%}")

    print(f"\n传统方案告警对象: {', '.join(r['traditional_flagged']) or '无'}")
    print(f"本系统漏报: {', '.join(r['missed_by_rules']) or '无'}")
    if r["unparsed_llm_verdicts"]:
        print(f"LLM 输出无法解析（按未检出计）: {', '.join(r['unparsed_llm_verdicts'])}")
    print(f"\n完整结果: {ROOT / 'outputs' / 'benchmark.json'}")


if __name__ == "__main__":
    main()
