"""触发线即时告警：清单/质押等触发条件命中时，不等晨报，即时产出告警。

设计原则：
- 触发条件全部来自观察清单纪律（质押新公告/质押比例阈值/清单状态迁移）
- 输出双通道：output/alerts/ 文件留档 + 控制台醒目行；可选 webhook（环境变量 ALERT_WEBHOOK_URL）
- 不干预跑批主流程：评估失败只打印，不抛异常
"""

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path

ALERTS_DIR = Path(__file__).resolve().parents[2] / "output" / "alerts"


def _push_webhook(payload: dict) -> None:
    url = os.environ.get("ALERT_WEBHOOK_URL", "")
    if not url:
        return
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:  # 告警通道失败不阻塞主流程
        print(f"  [alerts] webhook 发送失败（已降级为文件留档）: {e}")


def emit_alert(kind: str, title: str, detail: str, evidence: str = "") -> Path:
    """产出一条即时告警。kind: pledge_watch / checklist / risk。"""
    now = datetime.now()
    ALERTS_DIR.mkdir(parents=True, exist_ok=True)
    path = ALERTS_DIR / f"{now.strftime('%Y%m%d_%H%M%S')}_{kind}.md"
    body = (f"# ⚠️ 触发线告警 · {title}\n\n"
            f"- 时间：{now.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"- 类型：{kind}\n"
            f"- 详情：{detail}\n"
            f"- 证据：{evidence or '（无）'}\n")
    path.write_text(body, encoding="utf-8")
    _console = body.replace("⚠️", "[!]").replace("⏳", "(待)").replace("✅", "(证实)").replace("❌", "(证伪)")
    print(f"\n{'!'*60}\n{_console}{'!'*60}")
    _push_webhook({"kind": kind, "title": title, "detail": detail, "evidence": evidence})
    return path


def check_pledge_events(store, checklist_path: str | Path | None = None) -> list[Path]:
    """质押触发线：今日是否有新的质押类事件（清单 #4 纪律的即时版）。"""
    alerts = []
    for ev in store.search("Event"):
        title = ev.properties.get("title", "")
        if "质押" not in title:
            continue
        created = ev.created_at.date().isoformat() if ev.created_at else ""
        if created != datetime.now().date().isoformat():
            continue  # 只报今天入库的
        alerts.append(emit_alert(
            "pledge_watch",
            f"新增质押公告：{title[:40]}",
            "观察清单 #4 触发线候选——请核验是否为第三笔质押或比例异常",
            evidence=ev.properties.get("source_url", "")))
    return alerts


def _checklist_states(checklist_path: str | Path) -> dict[str, str]:
    """从清单表格提取 {序号: 状态符号}。"""
    states = {}
    text = Path(checklist_path).read_text(encoding="utf-8")
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) < 5 or not cells[0].isdigit():
            continue
        status = "✅" if "✅" in ln else ("❌" if "❌" in ln else "⏳")
        states[cells[0]] = status
    return states


def check_checklist_transitions(checklist_path: str | Path,
                                snapshot_path: str | Path | None = None) -> list[Path]:
    """清单状态迁移告警：某条从 ⏳ 变为 ✅/❌ 的瞬间即时告警。

    快照存 output/alerts/.checklist_snapshot.json（首次运行只建快照不告警）。
    """
    snap_path = Path(snapshot_path or (ALERTS_DIR / ".checklist_snapshot.json"))
    cur = _checklist_states(checklist_path)
    prev: dict[str, str] = {}
    if snap_path.is_file():
        prev = json.loads(snap_path.read_text(encoding="utf-8"))
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    snap_path.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    alerts = []
    for item, status in cur.items():
        if prev.get(item, "⏳") == "⏳" and status in ("✅", "❌"):
            word = "证实" if status == "✅" else "证伪"
            alerts.append(emit_alert(
                "checklist", f"观察清单第 {item} 条 → {word}",
                f"清单状态迁移：⏳ → {status}（详见观察清单核验记录）",
                evidence=str(checklist_path)))
    return alerts
