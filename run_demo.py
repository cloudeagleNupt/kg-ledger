"""One-command AML demo.

    python run_demo.py

Runs the full pipeline (LLM extraction -> ontology load -> rule engine ->
audited decisions) and writes:

- demo/index.html   对比页面（纯 LLM vs 本体+规则+证据链）
- outputs/audit.csv 审计日志导出
- outputs/sar.json  可疑交易报告导出

Set AML_LLM_API_KEY (+ optional AML_LLM_BASE_URL / AML_LLM_MODEL) to use a
real OpenAI-compatible LLM for extraction/judgment; otherwise a deterministic
offline mock is used.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.agent import AMLAgent  # noqa: E402
from aml.report import generate_html  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    agent = AMLAgent()
    result = agent.run()

    if result.extraction_errors:
        print("⚠ 抽取告警:", *result.extraction_errors, sep="\n  ")

    print(f"\n=== 规则命中（{len(result.hits)} 条）===")
    for h in result.hits:
        print(f"[{h.rule_id}] {h.summary}")

    print("\n=== 账户判定 ===")
    for acc in sorted(result.llm_judgments):
        v = result.verdicts.get(acc)
        mark = f"可疑（{','.join(v.rule_ids)}，{v.sar_id}）" if v else "正常"
        print(f"  {acc}: {mark}")

    print(f"\n=== 隐藏链接发现（{len(result.hidden_links)} 对）===")
    for hl in result.hidden_links:
        print(f"  {hl.source} ↔ {hl.target}:")
        for text in hl.rendered:
            print(f"    └ {text}")

    print("\n=== NL 查询示例 ===")
    for ex in result.nl_examples:
        state = "OK" if not ex.errors else "拦截"
        print(f"  {ex.question} [{state}] {ex.answer}")

    html_path = generate_html(result, ROOT / "demo" / "index.html")
    result.audit.export_csv(str(ROOT / "outputs" / "audit.csv"))
    export_chain = getattr(result.audit, "export_chain_json", None)
    if export_chain:
        export_chain(str(ROOT / "outputs" / "audit_chain.json"))
        ok, n = result.audit.verify_chain()
        print(f"审计哈希链校验: {'✅ 通过' if ok else '⛔ 断裂'}（{n} 条）→ outputs/audit_chain.json")
    sars = [
        s.properties | {"report_id": s.instance_id}
        for s in result.store.search("SARReport")
    ]
    (ROOT / "outputs").mkdir(exist_ok=True)
    (ROOT / "outputs" / "sar.json").write_text(
        json.dumps(sars, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\nDemo 页面: {html_path}")
    print(f"审计日志: {ROOT / 'outputs' / 'audit.csv'} ({len(result.audit.query())} 条)")
    print(f"SAR 导出: {ROOT / 'outputs' / 'sar.json'} ({len(sars)} 份)")


if __name__ == "__main__":
    main()
