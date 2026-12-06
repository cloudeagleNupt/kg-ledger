"""Natural-language query CLI over the AML ontology.

    python ask.py "哪些账户被标记为可疑？"
    python ask.py          # 交互模式

Pipeline: LLM reads the ontology schema → generates a structured query spec
(JSON DSL) → spec is validated against the ontology (hallucinated types /
properties / links are rejected) → executed on the graph. Set AML_LLM_API_KEY
to use a real LLM; otherwise the offline mock handles canonical questions.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.agent import AMLAgent  # noqa: E402
from aml.nl_query import ask, describe_schema  # noqa: E402


def _build() -> AMLAgent:
    agent = AMLAgent()
    agent.extract_registry()
    agent.load_core()
    hits = agent.run_rules()
    agent.decide(hits)
    return agent


def _print(r) -> None:
    if r.spec:
        print("查询规格:", json.dumps(r.spec, ensure_ascii=False))
    if r.errors:
        print("Schema 校验拦截:", "；".join(r.errors))
    print(r.answer)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    agent = _build()
    if len(sys.argv) > 1:
        _print(ask(agent.ontology, agent.store, agent.llm, sys.argv[1]))
        return
    print("AML 本体 NL 查询（输入 exit 退出）。Schema 已加载：")
    print(describe_schema(agent.ontology))
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("exit", "quit", ""):
            break
        _print(ask(agent.ontology, agent.store, agent.llm, q))


if __name__ == "__main__":
    main()
