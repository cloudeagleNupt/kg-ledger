"""Web access for the AML demo — zero dependencies (stdlib http.server).

    python serve.py [--port 8000] [--host 127.0.0.1]

Routes:
    GET /                  完整 demo 报告页（图谱/判定对比/隐藏链接/SAR/NL查询/审计）
    GET /ask?q=...         NL 查询页面（表单 + 结果）
    GET /api/ask?q=...     NL 查询 JSON（spec / 校验 / 结果）
    GET /api/objects/<t>   某对象类型的全部实例 JSON，如 /api/objects/Account
    GET /api/audit         审计日志 JSON

The pipeline runs once at startup; the ontology store is served read-only.
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from aml.agent import AMLAgent, PipelineResult  # noqa: E402
from aml.nl_query import ask as nl_ask  # noqa: E402
from aml.report import generate_html  # noqa: E402


class _RateLimiter:
    """Per-IP sliding-window rate limiter (thread-safe)."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[ip]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return False
            hits.append(now)
            return True


def _authorized(headers, params) -> bool:
    """Token gate — active only when AML_WEB_TOKEN is set (public mode)."""
    token = os.environ.get("AML_WEB_TOKEN", "")
    if not token:
        return True  # 未设令牌：本机/内网模式，不拦截
    if headers.get("Authorization", "") == f"Bearer {token}":
        return True
    return params.get("token", [""])[0] == token

_ASK_PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>AML 本体查询</title>
<style>
body {{ font-family: "Microsoft YaHei", "PingFang SC", sans-serif; margin: 2em; }}
input[type=text] {{ width: 30em; padding: 6px; font-size: 1em; }}
button {{ padding: 6px 16px; font-size: 1em; }}
pre {{ background: #f4f4f4; padding: 10px; border-radius: 6px; overflow-x: auto; }}
.err {{ color: #b71c1c; }} .muted {{ color: #888; }}
</style></head><body>
<h2>AML 本体自然语言查询 <span class="muted">（<a href="/">← 返回报告页</a>）</span></h2>
<form method="get" action="/ask">
<input type="text" name="q" value="{q}" placeholder="例如：哪些账户被标记为可疑？" autofocus>
<button type="submit">查询</button>
</form>
{result}
<p class="muted">管线：LLM 生成查询规格 → Schema 校验（防幻觉拦截）→ 图谱执行。
JSON 输出见 <code>/api/ask?q=...</code></p>
</body></html>"""


def _render_ask(result, ontology, store, llm, question: str) -> str:
    import html as _html
    q = _html.escape(question, quote=True)
    if not question:
        return _ASK_PAGE.format(q="", result="")
    r = nl_ask(ontology, store, llm, question)
    parts = [f"<p><b>{_html.escape(r.answer)}</b></p>"]
    if r.spec:
        parts.append("<p>生成的查询规格：</p><pre>" + _html.escape(json.dumps(r.spec, ensure_ascii=False, indent=2)) + "</pre>")
    if r.errors:
        parts.append('<p class="err">Schema 校验拦截：' + _html.escape("；".join(r.errors)) + "</p>")
    if r.result_ids:
        parts.append("<p>命中对象：<code>" + "</code>、<code>".join(_html.escape(i) for i in r.result_ids) + "</code></p>")
    return _ASK_PAGE.format(q=q, result="".join(parts))


def _result_to_dict(r) -> dict:
    return {
        "question": r.question, "spec": r.spec, "errors": r.errors,
        "result_ids": r.result_ids, "answer": r.answer,
    }


def make_handler(result: PipelineResult, ontology, store, llm, rate_limit: int = 10):
    limiter = _RateLimiter(rate_limit)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str | bytes, content_type: str = "text/html; charset=utf-8", status: int = 200):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, status: int = 200):
            self._send(json.dumps(obj, ensure_ascii=False, indent=2),
                       "application/json; charset=utf-8", status)

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(url.query)
            path = url.path.rstrip("/") or "/"
            # 公网模式：/ask 与 /api/* 需要令牌；查询类接口额外限流（防 LLM 额度被刷）
            if path != "/" and not _authorized(self.headers, params):
                self._send("<h3>401 Unauthorized</h3><p>需要访问令牌：?token=... 或 Authorization: Bearer ...</p>",
                           status=401)
                return
            if path in ("/ask", "/api/ask") and not limiter.allow(self.client_address[0]):
                self._send("<h3>429 Too Many Requests</h3><p>查询限流：每分钟最多 "
                           f"{limiter.max_requests} 次。</p>", status=429)
                return
            if path == "/":
                page = generate_html(result, ROOT / "demo" / "index.html")
                self._send(page.read_bytes())
            elif path == "/ask":
                self._send(_render_ask(result, ontology, store, llm, params.get("q", [""])[0].strip()))
            elif path == "/api/ask":
                q = params.get("q", [""])[0].strip()
                if not q:
                    self._json({"error": "missing query parameter q"}, 400)
                else:
                    self._json(_result_to_dict(nl_ask(ontology, store, llm, q)))
            elif path.startswith("/api/objects/"):
                type_id = urllib.parse.unquote(path.split("/")[-1])
                if type_id not in ontology.object_types:
                    self._json({"error": f"unknown object type: {type_id}",
                                "allowed": sorted(ontology.object_types)}, 404)
                else:
                    self._json([
                        {"instance_id": i.instance_id, **i.properties}
                        for i in sorted(store.search(type_id), key=lambda x: x.instance_id)
                    ])
            elif path == "/api/audit":
                chain_of = getattr(result.audit, "chain_of", None)
                records = []
                for e in sorted(result.audit.query(), key=lambda x: x.timestamp):
                    rec = {
                        "entry_id": e.entry_id, "timestamp": e.timestamp.isoformat(),
                        "action_type_id": e.action_type_id, "executed_by": e.executed_by,
                        "parameters": e.parameters, "success": e.success,
                        "error_message": e.error_message,
                    }
                    if chain_of:
                        seq, prev, chk = chain_of(e.entry_id)
                        rec.update({"seq": seq, "prev_checksum": prev, "checksum": chk})
                    records.append(rec)
                self._json(records)
            elif path == "/api/audit/verify":
                verify_fn = getattr(result.audit, "verify_chain", None)
                if not verify_fn:
                    self._json({"error": "audit log has no chain verification"}, 501)
                else:
                    ok, n = verify_fn()
                    self._json({"ok": ok, "entries": n,
                                "message": "链校验通过" if ok else f"链在序号 {n} 处断裂"})
            else:
                self._send("<h3>404</h3><p>可用路由：/ /ask /api/ask /api/objects/&lt;类型&gt; /api/audit</p>",
                           status=404)

        def log_message(self, fmt, *args):  # quieter console
            sys.stderr.write("  %s\n" % (fmt % args))

    return Handler


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="AML demo web server")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    print("正在运行 AML 流水线（抽取 → 装载 → 规则 → 审计动作）...")
    agent = AMLAgent()
    result = agent.run()
    print(f"就绪：{len(result.hits)} 条规则命中，{len(result.verdicts)} 个可疑账户，"
          f"{len(result.audit.query())} 条审计日志")

    server = ThreadingHTTPServer((args.host, args.port), make_handler(result, agent.ontology, agent.store, agent.llm))
    print(f"\nWeb 访问地址：  http://{args.host}:{args.port}/")
    print(f"  报告页        http://{args.host}:{args.port}/")
    print(f"  NL 查询       http://{args.host}:{args.port}/ask")
    print(f"  JSON API      http://{args.host}:{args.port}/api/ask?q=...  /api/objects/Account  /api/audit")
    if os.environ.get("AML_WEB_TOKEN"):
        print("  安全模式      令牌认证已启用（/ask 与 /api/*），查询限流 10 次/分钟/IP")
    else:
        print("  安全模式      内网模式（无令牌；对外暴露前请设 AML_WEB_TOKEN）")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    main()
