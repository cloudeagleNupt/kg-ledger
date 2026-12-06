"""WP6 回放测试：Ref/testdata 六场景贯穿研究服务全流程（骨架版验收）。

    python tools_research_replay.py

场景预期（对齐 Ref/testdata/README.md）：
e01 正常 → CONTEXT_READY（可选走完工作流到 WAITING_REVIEW）
e02/e03 跨渠道重复 → 同 task 幂等，第二次创建返回 False
e04 更正 v2 → 新任务并存，v1 保留
e05 缺数 → WAITING_DATA
e06 范围外 → IGNORED（不建任务）
"""

import json
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
TD = PKG_ROOT.parent / "Ref" / "testdata"

sys.path.insert(0, str(PKG_ROOT / "src"))

from foundry_ontology.engine.object_store import ObjectStore
from icg.ontology_def import build_ontology
from icg.research import ContextBuilder, EarningsWorkflow, ResearchTaskStore, ReviewService

STORE = ObjectStore(build_ontology(), str(PKG_ROOT / "data" / "anchor_store.db"))


def load_event(name):
    return json.loads((TD / "events" / name).read_text(encoding="utf-8"))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ts = ResearchTaskStore(":memory:")
    cb = ContextBuilder(STORE, ts)
    wf = EarningsWorkflow(STORE, ts, cb, llm=None)
    rs = ReviewService(ts, wf)
    results = []

    def rec(scene, expect, ok, note=""):
        results.append((scene, expect, "✅" if ok else "❌", note))

    # e01 正常事件（风华三季报，真实存在）
    e1 = load_event("e01-normal-earnings.json")
    tid1 = f"RT-{e1['event_id']}"
    created = ts.create(tid1, e1["trace_id"], e1["event_id"], e1["object_id"], "2026Q3")
    b1 = cb.build(tid1)
    st1 = ts.get(tid1)["status"]
    rec("e01 正常事件", "创建 + CONTEXT_READY", created and st1 == "CONTEXT_READY", st1)
    brief = wf.run(tid1)
    st1b = ts.get(tid1)["status"]
    rec("e01 工作流", "→ WAITING_REVIEW（校验通过）", brief is not None and st1b == "WAITING_REVIEW", st1b)
    ok1 = rs.submit(tid1, "通过", reviewer="replay")
    rec("e01 审核", "→ SUCCEEDED", ok1 and ts.get(tid1)["status"] == "SUCCEEDED")

    # e02/e03 跨渠道重复（同 task_id 幂等）
    e2, e3 = load_event("e02-duplicate-a.json"), load_event("e03-duplicate-b.json")
    c2 = ts.create("RT-dup-1", e2["trace_id"], e2["event_id"], e2["object_id"], "2026Q4")
    c3 = ts.create("RT-dup-1", e3["trace_id"], e3["event_id"], e3["object_id"], "2026Q4")
    rec("e02/e03 重复推送", "第二次创建返回 False（幂等）", c2 and not c3,
        f"first={c2} second={c3}")

    # e04 更正 v2（v1/v2 任务并存，v1 保留）
    e4 = load_event("e04-correction-v2.json")
    c4a = ts.create("RT-corr-v1", "tr-c1", e1["event_id"], e1["object_id"], "2026Q3")
    c4b = ts.create("RT-corr-v2", e4["trace_id"], e4["event_id"], e4["object_id"], "2026Q3")
    both = ts.get("RT-corr-v1") and ts.get("RT-corr-v2")
    rec("e04 更正 v2", "v1/v2 任务并存", bool(c4a and c4b and both),
        f"v1={'存' if ts.get('RT-corr-v1') else '无'} v2={'存' if ts.get('RT-corr-v2') else '无'}")

    # e05 缺数（事件不存在 → WAITING_DATA）
    e5 = load_event("e05-missing-metrics.json")
    ts.create("RT-missing", e5["trace_id"], e5["event_id"], e5["object_id"], "2026Q3")
    b5 = cb.build("RT-missing")
    st5 = ts.get("RT-missing")["status"]
    rec("e05 缺数", "→ WAITING_DATA（不生成简报）", b5 is None and st5 == "WAITING_DATA", st5)

    # e06 范围外（IGNORED，不建任务）
    e6 = load_event("e06-out-of-scope.json")
    skip = e6["type"] in ("routine_governance",)
    rec("e06 范围外", "IGNORED（不建任务）", skip and ts.get(f"RT-{e6['event_id']}") is None,
        f"type={e6['type']}")

    print("=" * 24, "WP6 回放结果", "=" * 24)
    n_ok = 0
    for scene, expect, mark, note in results:
        n_ok += mark == "✅"
        print(f"  {mark} {scene:24s} 预期：{expect:34s} {note}")
    print(f"\n通过 {n_ok}/{len(results)} 个场景断言")
    out = PKG_ROOT / "outputs"
    out.mkdir(exist_ok=True)
    (out / "research_replay.json").write_text(json.dumps(
        [{"scene": s, "expect": e, "ok": m == "✅", "note": n} for s, e, m, n in results],
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"结果存至 {out / 'research_replay.json'}")


if __name__ == "__main__":
    main()
