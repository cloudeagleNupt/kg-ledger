"""图谱只读查询服务（I4/I5 契约）：公告/指标/证据三个端点，只读，无写路径。

    python serve_query.py --port 8012 [--db data/anchor_store.db]

端点（对齐 Ref/WB-KG接口契约-v2.md）：
    GET /api/announcements/{event_id}
    GET /api/companies/{object_id}/metrics?period=2026Q3&metrics=revenue,net_profit
    GET /api/evidence/{event_id}
错误约定：404=对象不存在；503=数据缺失（调用方转 WAITING_DATA）。
"""

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PKG_ROOT = Path(__file__).resolve().parent
DB = PKG_ROOT / "data" / "anchor_store.db"


def _get(db, iid, otype):
    row = db.execute("select properties from objects where instance_id=?", (iid,)).fetchone()
    if not row:
        return None
    p = json.loads(row[0])
    if otype and p.get("__otype") is None:
        pass
    return p


class Handler(BaseHTTPRequestHandler):
    db_path = DB

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _db(self):
        return sqlite3.connect(self.db_path)

    def do_GET(self):
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        qs = parse_qs(u.query)
        try:
            if len(parts) == 3 and parts[:2] == ["api", "announcements"]:
                return self._announcement(parts[2])
            if len(parts) == 4 and parts[:3] == ["api", "companies", parts[2]] and parts[3] == "metrics":
                return self._metrics(parts[2], qs)
            if len(parts) == 3 and parts[:2] == ["api", "evidence"]:
                return self._evidence(parts[2])
            self._json(404, {"error": "unknown_endpoint", "path": u.path})
        except Exception as e:
            self._json(503, {"error": "data_unavailable", "detail": str(e)})

    def _announcement(self, event_id: str):
        db = self._db()
        row = db.execute(
            "select properties from objects where object_type_id='Event' and instance_id=?",
            (event_id,)).fetchone()
        if not row:
            return self._json(404, {"error": "not_found", "event_id": event_id})
        p = json.loads(row[0])
        return self._json(200, {
            "event_id": event_id, "title": p.get("title", ""),
            "event_date": p.get("event_date", ""),
            "object_id": [t[0] for t in db.execute(
                "select target_id from link_table where link_type_id='event_mentions' and source_id=?",
                (event_id,))],
            "source_url": p.get("source_url", ""),
            "content_excerpt": p.get("summary", "")[:800],
            "object_version": p.get("object_version", "v1"),
        })

    def _metrics(self, object_id: str, qs: dict):
        period = (qs.get("period") or [""])[0]
        if not period:
            return self._json(400, {"error": "missing_param", "param": "period"})
        db = self._db()
        co = db.execute("select properties from objects where object_type_id='Company' and instance_id=?",
                        (object_id,)).fetchone()
        if not co:
            return self._json(404, {"error": "not_found", "object_id": object_id})
        # 指标来源：该公司期间内事件（业绩类）摘要的确定性抽取（复用 compute_metrics 口径）
        # 期间按财报期匹配：Qn 报告披露于第 (3n+1)–(3n+4) 月（Q3 报告→8–10 月挂网）
        from icg.research import compute_metrics
        year, q = period[:4], period[4:]
        try:
            qn = int(q.replace("Q", ""))
            if not 1 <= qn <= 4:
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "bad_period", "period": period})
        months = set(range(3 * qn + 1, 3 * qn + 5))
        metrics, evidence_id = {}, None
        rows = db.execute(
            "select instance_id, properties, json_extract(properties,'$.event_date') as d"
            " from objects where object_type_id='Event' order by d desc")
        for iid, pj, d in rows:
            if not d or not d.startswith(year):
                continue
            mm = int(d[5:7])
            if mm not in months:
                continue
            if object_id not in [t[0] for t in db.execute(
                    "select target_id from link_table where link_type_id='event_mentions' and source_id=?",
                    (iid,))]:
                continue
            p = json.loads(pj)
            m = compute_metrics({"announcement": {"summary": p.get("summary", "")}})
            if m:
                metrics, evidence_id = m, iid
                break
        if not metrics:
            return self._json(503, {"error": "data_unavailable",
                                    "detail": f"{object_id} 在 {period} 无可计算指标",
                                    "action": "WAITING_DATA"})
        want = (qs.get("metrics") or [""])[0]
        if want:
            keys = [k.strip() for k in want.split(",") if k.strip()]
            metrics = {k: v for k, v in metrics.items() if k in keys}
        return self._json(200, {
            "object_id": object_id, "name": json.loads(co[0]).get("name", ""),
            "period": period, "unit": "CNY(亿元)/%", "source": "cninfo",
            "as_of": evidence_id, "metrics": metrics,
        })

    def _evidence(self, event_id: str):
        db = self._db()
        row = db.execute(
            "select properties from objects where object_type_id='Event' and instance_id=?",
            (event_id,)).fetchone()
        if not row:
            return self._json(404, {"error": "not_found", "event_id": event_id})
        p = json.loads(row[0])
        if not p.get("source_url"):
            return self._json(503, {"error": "data_unavailable",
                                    "detail": "该事件无原文链接", "action": "WAITING_DATA"})
        return self._json(200, {
            "event_id": event_id, "source_url": p["source_url"],
            "excerpt": p.get("summary", "")[:400],
            "locator": "公告摘要（事件正文摘录）",
            "fetched_at": p.get("created_at", ""),
        })

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    import socket

    class _DualStack(HTTPServer):
        address_family = socket.AF_INET6

        def server_bind(self):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
            return super().server_bind()

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8012)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--dual-stack", action="store_true",
                    help="同时监听 IPv4 与 IPv6（解决浏览器 localhost 解析到 ::1 无法访问）")
    args = ap.parse_args()
    Handler.db_path = args.db
    if args.dual_stack:
        server_cls, bind_addr = _DualStack, "::"
        print(f"图谱只读查询服务（双栈）：http://127.0.0.1:{args.port}/api/ 或 http://[::1]:{args.port}/api/")
    else:
        server_cls, bind_addr = HTTPServer, "127.0.0.1"
        print(f"图谱只读查询服务：http://127.0.0.1:{args.port}/api/")
    server = server_cls((bind_addr, args.port), Handler)
    server.serve_forever()
