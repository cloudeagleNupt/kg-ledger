"""研究任务日常流转器：RECEIVED → CONTEXT_READY → WAITING_REVIEW 批量推进。

    python tools_research_daily.py [--db data/anchor_store.db] [--limit 10]

设计：幂等（任务状态机自带幂等；重复跑只推进未完成的任务）；失败显式化
（WAITING_DATA/FAILED 进状态，不静默）；产物落 research.db（任务/上下文/简报均可追溯）。
"""

import argparse
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from foundry_ontology.engine.object_store import ObjectStore
from icg.ontology_def import build_ontology
from icg.research import ContextBuilder, EarningsWorkflow, ResearchTaskStore


def advance(store, task_store: ResearchTaskStore, llm=None, limit: int | None = None) -> dict:
    """批量推进研究任务。返回推进统计。"""
    from icg.pipeline import _event_tag
    cb = ContextBuilder(store, task_store)
    wf = EarningsWorkflow(store, task_store, cb, llm=llm)
    stats = {"context_built": 0, "waiting_data": 0, "workflowed": 0,
             "failed": 0, "waiting_review": 0, "ignored": 0, "reclassified": 0}

    def _tag_of(task) -> str:
        pred = store.get(task["task_id"][3:]) if task["task_id"].startswith("RT-") else None
        if not pred:
            return ""
        tag = pred.properties.get("event_tag", "")
        if not tag:  # 存量无标签判断（A1 上线前创建）：按规则与叙述补算
            tag = _event_tag(pred.properties.get("rule_ids", ""),
                             pred.properties.get("narrative", ""))
        return tag

    # 存量 FAILED 重分类：非财报任务（含老标签缺失）从 FAILED 改判 IGNORED
    for t in task_store.list_by_status("FAILED"):
        tag = _tag_of(t)
        if tag and tag != "业绩":
            task_store.transition(t["task_id"], "IGNORED", f"非财报事件（{tag}，补判）")
            stats["reclassified"] += 1

    pending = (task_store.list_by_status("RECEIVED")
               + task_store.list_by_status("TASK_CREATED"))
    for t in pending[:limit]:
        # 场景纪律（计划书一期单场景）：非财报事件不进研究流程，转 IGNORED 并注明原因
        tag = _tag_of(t)
        if tag and tag != "业绩":
            task_store.transition(t["task_id"], "IGNORED", f"非财报事件（{tag}）")
            stats["ignored"] += 1
            continue
        bundle = cb.build(t["task_id"])
        if bundle is None:
            stats["waiting_data"] += 1
        else:
            stats["context_built"] += 1
    for t in task_store.list_by_status("CONTEXT_READY")[:limit]:
        brief = wf.run(t["task_id"])
        if brief:
            stats["waiting_review"] += 1
            stats["workflowed"] += 1
        else:
            stats["failed"] += 1
    return stats


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(PKG_ROOT / "data" / "anchor_store.db"))
    ap.add_argument("--research-db", default=str(PKG_ROOT / "data" / "research.db"))
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    store = ObjectStore(build_ontology(), args.db)
    rts = ResearchTaskStore(args.research_db)
    from aml.llm import default_client
    stats = advance(store, rts, llm=default_client(), limit=args.limit)
    print(f"研究流转：上下文构建 {stats['context_built']}（WAITING_DATA {stats['waiting_data']}）"
          f" · 工作流完成 {stats['workflowed']}（FAILED {stats['failed']}）"
          f" · 待审核 {stats['waiting_review']}")
    n = len(rts.list_by_status("WAITING_REVIEW"))
    print(f"当前待审核队列：{n} 条")


if __name__ == "__main__":
    main()
