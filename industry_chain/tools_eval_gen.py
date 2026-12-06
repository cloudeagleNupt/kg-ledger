"""评估样本批量生成：真实工作流（EarningsWorkflow）对全部业绩类生产任务跑批。

用法：python tools_eval_gen.py [--with-llm]
- 在生产 research.db 的副本上运行，不污染生产队列；
- 覆盖：生产库中所有"事件含业绩关键词、有原文链接、尚无简报"的任务（llm=None 显式留空模式）；
- 产出：data/eval_samples/briefs/*.md + bundles/*.json + 汇总打印。
"""
import argparse
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.research import ResearchTaskStore, ContextBuilder, EarningsWorkflow  # noqa: E402

KWS = ('营业收入', '归母净利润', '净利润', '季度报告', '年度报告', '半年度报告', '业绩预告', '业绩快报')


def eligible(store_db: Path) -> set[str]:
    out = set()
    c = sqlite3.connect(store_db)
    for (props,) in c.execute("select properties from objects where object_type_id='Event'"):
        p = json.loads(props)
        t = (p.get('title', '') or '') + (p.get('summary', '') or '')
        if any(k in t for k in KWS) and p.get('source_url'):
            out.add(p.get('event_id') or '')
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser()
    ap.add_argument('--with-llm', action='store_true')
    args = ap.parse_args()

    work = PKG_ROOT / 'data' / 'eval_samples'
    work.mkdir(exist_ok=True)
    eval_db = work / 'research_eval.db'
    shutil.copy(PKG_ROOT / 'data' / 'research.db', eval_db)  # 副本上跑，不碰生产

    llm = None
    if args.with_llm:
        from aml.llm import default_client
        llm = default_client()
        print(f'LLM 模式：{llm.name}')
    else:
        print('无 LLM 模式（推断节显式留空——系统的"失败显式化"行为）')

    produced, skipped_have, failed_input = 0, 0, 0
    out_briefs = work / 'briefs'
    out_bundles = work / 'bundles'
    out_briefs.mkdir(exist_ok=True)
    out_bundles.mkdir(exist_ok=True)

    for db_name, store_db in (('anchor', PKG_ROOT / 'data' / 'anchor_store.db'),
                              ('icg', PKG_ROOT / 'data' / 'icg_store.db')):
        elig = eligible(store_db)
        from icg.ontology_def import build_ontology
        from foundry_ontology.engine.object_store import ObjectStore
        store = ObjectStore(build_ontology(), db_path=str(store_db))
        tasks = ResearchTaskStore(eval_db)
        builder = ContextBuilder(store, tasks)
        wf = EarningsWorkflow(store, tasks, builder, llm=llm)
        for (tid, event_id, status) in tasks.conn.execute(
                "select task_id, event_id, status from research_tasks"):
            if event_id not in elig:
                continue
            if tasks.conn.execute(
                    "select 1 from artifacts where task_id=? and kind='brief'", (tid,)).fetchone():
                skipped_have += 1
                continue
            brief = wf.run(tid)
            if brief:
                produced += 1
                (out_briefs / f'{tid}.brief.md').write_text(brief, encoding='utf-8')
                bundle = builder.get_bundle(tid)
                (out_bundles / f'{tid}.bundle.json').write_text(
                    json.dumps(bundle, ensure_ascii=False, indent=1), encoding='utf-8')
            else:
                failed_input += 1
    print(f'产出简报 {produced} · 已有简报跳过 {skipped_have} · 输入不足 {failed_input}')


if __name__ == '__main__':
    main()
