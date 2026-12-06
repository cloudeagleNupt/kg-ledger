"""把 Ref/report/briefs/ 的真实简报转成 wb-mock 夹具（analysis_task.*.json）。

    python tools_wb_fixtures.py

- 输入：../Ref/report/briefs/*.brief.md + 生产/沙盒 research.db（状态与上下文）
- 输出：wb 的 vendor/api_mock/analysis_task.<task_id>.json（66 份）
- wb-mock 装载器按 analysis_task.*.json 通配加载（重复 task_id 以硬编码主线为准）。
"""
import json
import re
import sqlite3
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

BRIEFS = PKG_ROOT.parent / "Ref" / "report" / "briefs"
OUT = (PKG_ROOT.parent / "Ref" / "wb-financial-workbench" / "workbench" /
       "vendor" / "api_mock")

_PROD = sqlite3.connect(PKG_ROOT / "data" / "research.db")
_SAND = sqlite3.connect(PKG_ROOT / "data" / "eval_samples" / "research_eval.db")


def _meta(brief: str) -> dict:
    fm = re.search(r"^---\n(.*?)\n---", brief, re.S)
    out = {}
    if fm:
        for ln in fm.group(1).splitlines():
            k, _, v = ln.partition(":")
            out[k.strip()] = v.strip()
    return out


def _sections(brief: str) -> tuple[list[str], dict, str, str]:
    def seg(a: str, b: str) -> str:
        i = brief.find(a)
        j = brief.find(b) if b else len(brief)  # b 为空串表示"到文末"
        return brief[i + len(a):j] if i >= 0 and j > i else ""
    fact_raw = seg("## 事实（FACT，附证据链接）\n", "\n\n## 计算")
    facts = [ln[2:].strip() for ln in fact_raw.splitlines() if ln.startswith("- ")]
    calc: dict = {}
    for ln in seg("## 计算（CALCULATION，确定性工具产出）\n", "\n\n## 推断").splitlines():
        m = re.match(r"- (\w+) = (.+)", ln.strip())
        if m:
            v = m.group(2)
            try:
                calc[m.group(1)] = float(v) if "." in v else int(v)
            except ValueError:
                calc[m.group(1)] = v == "True"
    inf = seg("## 推断（INFERENCE，模型生成）\n", "\n\n## 校验").strip()
    chk = seg("## 校验结果与待核实问题\n", "").strip().splitlines()
    return facts, calc, inf, (chk[0] if chk else "")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in sorted(BRIEFS.glob("*.brief.md")):
        brief = f.read_text(encoding="utf-8")
        meta = _meta(brief)
        tid = meta["task_id"]
        row = _PROD.execute(
            "select status from research_tasks where task_id=?", (tid,)).fetchone() \
            or _SAND.execute(
            "select status from research_tasks where task_id=?", (tid,)).fetchone()
        status = row[0] if row else "WAITING_REVIEW"
        # 状态以工作流真实结果为准（生产库中可能存在跑批前的旧状态如 WAITING_DATA）：
        # 校验行含"未通过" → FAILED；否则 → WAITING_REVIEW（与 wf.run() 的转移一致）
        facts, calc, inf, chk = _sections(brief)
        status = "FAILED" if "未通过" in chk else "WAITING_REVIEW"
        facts, calc, inf, chk = _sections(brief)
        title = re.search(r"# (.+?) 2026Q4", brief)
        obj_name = title.group(1) if title else ""
        failed = status == "FAILED"
        detail = {
            "task_id": tid,
            "trace_id": meta.get("trace_id", tid.replace("RT-", "")),
            "object_id": meta.get("object_id", ""),
            "object_name": obj_name,
            "period": meta.get("period", "2026Q4"),
            "status": status,
            "workflow_version": meta.get("workflow_version", "wf-earnings-v1.0"),
            "data_cutoff": meta.get("data_cutoff", ""),
            "source_version": meta.get("source_version", ""),
            "created_at": meta.get("created_at", ""),
            "updated_at": meta.get("created_at", ""),
            "sections": {"fact": facts, "calculation": calc, "inference": inf,
                         "check": chk},
            "history": [
                {"at": meta.get("created_at", ""), "from": None, "to": "RECEIVED",
                 "note": "任务创建"},
                {"at": meta.get("data_cutoff", ""), "from": "RECEIVED",
                 "to": "CONTEXT_READY", "note": "上下文固化"},
                {"at": meta.get("created_at", ""), "from": "CONTEXT_READY",
                 "to": "RUNNING", "note": "工作流执行"},
                {"at": meta.get("created_at", ""), "from": "RUNNING",
                 "to": status, "note": chk},
            ],
            "brief_version": 1,
            "fail_reason": chk if failed else None,
        }
        (OUT / f"analysis_task.{tid}.json").write_text(
            json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")
        n += 1
    print(f"夹具生成：{n} 份 → {OUT}")


if __name__ == "__main__":
    main()
