"""真实公开数据对比：纯 LLM vs LLM+本体（OpenSanctions 制裁名单穿透）。

    python run_sanctions_eval.py

数据：UN 安理会 + EU FSF 制裁名单（每日更新的公开数据，见 data/sanctions/）。
地面真值由图谱确定性推导，无需人工标注。完整结果 -> outputs/sanctions_eval.json

离线时双臂均由确定性模拟驱动（纯 LLM 侧 = RAG 检索式字面回答）；
设 AML_LLM_API_KEY 后同一评测器对真实模型输出打分。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.sanctions import run_sanctions_eval  # noqa: E402

_TYPE_NAMES = {
    "T1": "T1 名单归属(单记录)",
    "T2": "T2 共用地址(实体消解)",
    "T3": "T3 关联路径(多跳)",
    "T4": "T4 地址计数(聚合)",
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = run_sanctions_eval()
    s = r["data_stats"]
    print("真实数据：UN 安理会 + EU FSF 制裁名单（OpenSanctions，每日更新）")
    print(f"图谱规模：Person×{s['Person']} Company×{s['Company']} Address×{s['Address']} 地址链接×{s['links']}")
    print(f"问题集：{r['questions']} 道（地面真值由图谱推导） · LLM 后端：{r['llm_backend']}\n")

    print(f"{'题型':<26}{'纯 LLM(RAG式)':>14}{'LLM+本体':>10}")
    for t, acc in r["accuracy_by_type"].items():
        print(f"{_TYPE_NAMES.get(t, t):<26}{acc['plain']:>13.0%}{acc['ontology']:>10.0%}  (n={acc['n']})")
    o = r["accuracy_overall"]
    print(f"{'总体准确率':<26}{o['plain']:>13.0%}{o['ontology']:>10.0%}")

    c = r["cost"]
    print("\n成本（提示词字符数/题，token≈字符/4）：")
    print(f"  纯 LLM：{c['plain_chars_per_question']:,} 字符/题（仅检索命中的记录入场）")
    print(f"  LLM+本体：{c['ontology_chars_per_question']:,} 字符/题（工具说明+问题+一次工具调用）")
    if c.get("real_prompt_tokens"):
        t = c["real_prompt_tokens"]
        print(f"  真实计费 token（API usage）：纯 LLM {t['plain']:,} · LLM+本体 {t['ontology']:,}"
              f"（{t['plain'] / max(t['ontology'], 1):.1f} 倍）")
    print(f"  纯 LLM 若要看全相关记录需全量数据入场：{c['full_context_chars']:,} 字符/题"
          f"（≈{c['full_context_chars'] // 4000:,}k tokens，不可行）")
    print(f"\n完整结果: {ROOT / 'outputs' / 'sanctions_eval.json'}")


if __name__ == "__main__":
    main()
