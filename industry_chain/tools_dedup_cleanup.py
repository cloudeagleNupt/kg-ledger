"""历史重复事件清洗（一次性）：同公司+同归一化标题+日期间隔≤3天 → 标记 is_duplicate。

只标记不删除（审计台账完整、可逆）；被标记的判断/回测在统计口径中排除。
用法：python tools_dedup_cleanup.py [--apply]   # 不带 --apply 为演练
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.pipeline import DailyPipeline  # noqa: E402

STORES = [PKG_ROOT / "data" / "icg_store.db", PKG_ROOT / "data" / "anchor_store.db"]


def flag(conn, iid: str, apply: bool) -> None:
    row = conn.execute("select properties from objects where instance_id=?", (iid,)).fetchone()
    if not row:
        return
    p = json.loads(row[0])
    if p.get("is_duplicate"):
        return
    p["is_duplicate"] = True
    if apply:
        conn.execute("update objects set properties=? where instance_id=?",
                     (json.dumps(p, ensure_ascii=False), iid))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    apply = "--apply" in sys.argv
    print("模式：", "实改" if apply else "演练（不改库）")
    for db in STORES:
        if not db.is_file():
            continue
        print(f"\n== {db.name} ==")
        c = sqlite3.connect(db)
        names = {json.loads(p).get("name", "")
                 for _, p in c.execute("select instance_id, properties from objects where object_type_id='Company'")}
        names.discard("")
        groups: dict[tuple, list] = {}
        for iid, pj, ca in c.execute(
                "select instance_id, properties, created_at from objects where object_type_id='Event'"):
            p = json.loads(pj)
            comps = frozenset(r[0] for r in c.execute(
                "select target_id from link_table where link_type_id='event_mentions' and source_id=?", (iid,)))
            key = (DailyPipeline._norm_title(p.get("title", ""), names), comps)
            groups.setdefault(key, []).append((p.get("event_date", ""), iid, ca))
        n_ev = n_pred = n_bt = 0
        for (nt, comps), items in groups.items():
            if len(items) < 2 or not nt:
                continue
            items.sort(key=lambda x: x[2])  # 按入库时间，保留最早
            keep_date = items[0][0]
            for d, iid, ca in items[1:]:
                try:
                    gap = abs((datetime.strptime(d, "%Y-%m-%d")
                               - datetime.strptime(keep_date, "%Y-%m-%d")).days)
                except ValueError:
                    gap = 99
                if gap > 3:
                    continue  # 相隔太久视为月度更新类新事件
                print(f"  标记重复：{iid}（{d}，与 {items[0][1]} 间隔 {gap} 天）")
                flag(c, iid, apply)
                n_ev += 1
                for pid, pj in c.execute(
                        "select instance_id, properties from objects where object_type_id='Prediction'"):
                    pp = json.loads(pj)
                    if pp.get("event_id") == iid:
                        flag(c, pid, apply)
                        n_pred += 1
                        for bid, bj in c.execute(
                                "select instance_id, properties from objects where object_type_id='BacktestResult'"):
                            bp = json.loads(bj)
                            if bp.get("prediction_id") == pid:
                                flag(c, bid, apply)
                                n_bt += 1
        c.commit()
        print(f"  小计：事件 {n_ev} · 判断 {n_pred} · 回测 {n_bt}")
    print("\n完成。" if apply else "\n演练完成，加 --apply 实改。")


if __name__ == "__main__":
    main()
