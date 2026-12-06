"""产业链知识库 · 交互式图谱展示服务（多库 + 标的聚焦；零依赖 stdlib + 本地 vis-network）。

    python serve_kb.py [--port 8010] [--store anchor:data/anchor_store.db --store icg:data/icg_store.db]

页面：/            交互图谱（拖拽/缩放/点击详情/关系筛选/搜索/标的切换/图谱库切换）
      /?store=icg&focus=S600584  指定图谱库与聚焦公司（未覆盖标的显示说明并回落默认焦点）
API ：/api/graph?store=<name>      图谱 JSON（节点+边）
      /api/node/<id>?store=<name>  节点详情（属性 + 关联事件/判断）
      /static/vis-network.min.js  本地可视化库
"""

import argparse
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.ontology_def import build_ontology  # noqa: E402
from foundry_ontology.engine.object_store import ObjectStore  # noqa: E402

_TYPE_STYLE = {
    "Company": {"color": "#4a86e8", "shape": "dot", "label": "公司"},
    "Component": {"color": "#33a02c", "shape": "diamond", "label": "组件"},
    "Event": {"color": "#ff7f0e", "shape": "square", "label": "事件"},
    "Tender": {"color": "#ffbb33", "shape": "square", "label": "招标"},
    "Prediction": {"color": "#9467bd", "shape": "triangle", "label": "判断"},
    "BacktestResult": {"color": "#8c564b", "shape": "triangleDown", "label": "回测"},
}
_STORE_LABEL = {"anchor": "功能材料链（锚点库）", "icg": "AI 算力链库", "pool": "自选池图谱"}
_DEFAULT_FOCUS = {"anchor": "S999806"}  # icg 库默认焦点动态取连接数最多的公司


def _node_label(inst) -> str:
    p = inst.properties
    t = inst.object_type_id
    if t in ("Company", "Component"):
        return p.get("name", inst.instance_id)
    if t == "Event":
        return (p.get("title", inst.instance_id) or "")[:14]
    if t == "Tender":
        return f"招标 {(p.get('amount_yi') or 0):.0f}亿"
    if t == "Prediction":
        return f"{p.get('direction','')}·{p.get('rule_ids','')}"
    return inst.instance_id[:10]


def graph_json(store: ObjectStore, focus_id: str | None = None) -> dict:
    nodes, edges, seen_edges = [], [], set()
    type_rank = {"Company": 3, "Component": 2, "Event": 1, "Tender": 1, "Prediction": 1, "BacktestResult": 1}

    # 判断节点按回测结果着色（命中绿/未中红/待回测紫/中性灰）
    outcome: dict[str, str] = {}
    for bt in (o for o in store.get_all_instances() if o.object_type_id == "BacktestResult"):
        pid = bt.properties.get("prediction_id", "")
        if not pid or bt.properties.get("is_duplicate"):
            continue
        if bt.properties.get("hit"):
            outcome[pid] = "hit"
        elif pid not in outcome:
            outcome.setdefault(pid, "miss")
    # 近 5 日事件加亮环
    from datetime import datetime, timedelta
    recent_cut = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")

    for inst in store.get_all_instances():
        t = inst.object_type_id
        st = _TYPE_STYLE.get(t, {"color": "#999", "shape": "dot", "label": t})
        is_focus = bool(focus_id) and inst.instance_id == focus_id
        node_color = "#d62728" if is_focus else st["color"]
        node = {
            "id": inst.instance_id,
            "label": _node_label(inst),
            "group": t,
            "title": f"{st['label']}：{inst.instance_id}",
            "color": node_color,
            "shape": st["shape"],
            "size": 12 + 4 * type_rank.get(t, 1) + 2 * len(inst.links),
            "font": {"size": 13 if is_focus else 11},
        }
        if t == "Prediction":
            o = outcome.get(inst.instance_id, "pending")
            if inst.properties.get("direction") == "中性":
                o = "neutral"
            node["outcome"] = o
            node["color"] = {"hit": "#1e7e34", "miss": "#b71c1c",
                             "pending": "#9467bd", "neutral": "#9e9e9e"}[o]
            label_map = {"hit": "命中", "miss": "未中", "pending": "待回测", "neutral": "中性观察"}
            node["title"] = node["title"] + f"（结果：{label_map[o]}）"
        if t == "Event" and inst.properties.get("event_date", "") >= recent_cut:
            node["borderWidth"] = 2.5
            node["color"] = {"background": node_color, "border": "#d62728"}
            node["recent"] = True
        nodes.append(node)
        for lt, targets in inst.links.items():
            for tgt in targets:
                key = (inst.instance_id, lt, tgt)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                edges.append({
                    "from": inst.instance_id, "to": tgt, "label": lt,
                    "arrows": "to", "font": {"size": 8, "align": "middle"},
                    "color": {"color": "#bbb", "opacity": 0.8},
                })
    return {"nodes": nodes, "edges": edges}


def node_detail(store: ObjectStore, nid: str) -> dict:
    inst = store.get(nid)
    if not inst:
        return {"error": "not found"}
    out = {"instance_id": nid, "object_type": inst.object_type_id,
           "properties": inst.properties, "links": {}}
    for lt, targets in inst.links.items():
        out["links"][lt] = []
        for t in targets:
            tgt = store.get(t)
            out["links"][lt].append({
                "id": t, "name": tgt.properties.get("name", t) if tgt else t,
                "type": tgt.object_type_id if tgt else "?",
            })
    # 反向关系
    incoming: dict[str, list] = {}
    for other in store.get_all_instances():
        if other.instance_id == nid:
            continue
        for lt, targets in other.links.items():
            if nid in targets:
                incoming.setdefault(lt, []).append({
                    "id": other.instance_id,
                    "name": other.properties.get("name", other.instance_id),
                    "type": other.object_type_id,
                })
    out["incoming"] = incoming
    return out


def companies_of(store: ObjectStore) -> list[tuple[str, str]]:
    """图谱库中的公司列表：[(company_id, 名称)] 按名称排序（标的切换器数据源）。"""
    comps = [(o.instance_id, o.properties.get("name", o.instance_id))
             for o in store.get_all_instances() if o.object_type_id == "Company"]
    return sorted(comps, key=lambda x: x[1])


def resolve_focus(store: ObjectStore, store_name: str, focus: str) -> tuple[str, bool]:
    """聚焦解析：命中返回 (focus_id, True)；未覆盖返回该库默认焦点 + False（页面显示说明）。"""
    if focus and store.get(focus):
        return focus, True
    if store_name in _DEFAULT_FOCUS and store.get(_DEFAULT_FOCUS[store_name]):
        return _DEFAULT_FOCUS[store_name], False
    comps = [(o.instance_id, len(o.links))
             for o in store.get_all_instances() if o.object_type_id == "Company"]
    comps.sort(key=lambda x: -x[1])
    return (comps[0][0] if comps else ""), False


_PAGE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>%TITLE% · 交互视图</title>
<script src="/static/vis-network.min.js"></script>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: "Microsoft YaHei","PingFang SC",sans-serif; display: flex; height: 100vh; }
#left { width: 280px; border-right: 1px solid #ddd; padding: 12px; overflow-y: auto; background: #fafafa; }
#graph { flex: 1; }
#right { width: 340px; border-left: 1px solid #ddd; padding: 12px; overflow-y: auto; }
h3 { color: #154f8b; margin-bottom: 10px; } h4 { color: #154f8b; margin: 12px 0 6px; }
.legend div { margin: 4px 0; font-size: 12px; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
.filters label { display: block; font-size: 12px; margin: 3px 0; cursor: pointer; }
#search { width: 100%; padding: 6px; margin: 8px 0; }
select { width: 100%; padding: 5px; margin: 4px 0 8px; font-size: 12px; }
.note { background: #fff8e6; border: 1px solid #f0dfa8; color: #8a6d00; font-size: 11px; padding: 6px 8px; border-radius: 6px; margin: 6px 0; }
.card { border: 1px solid #ddd; border-radius: 6px; padding: 8px; margin: 6px 0; font-size: 12px; background: #fff; }
.muted { color: #888; font-size: 11px; }
.badge { display:inline-block; background:#eaf1f8; color:#154f8b; border-radius:3px; padding:0 6px; font-size:11px; margin-right:4px; }
</style></head><body>
<div id="left">
  <h3>%TITLE%</h3>
  <label class="muted">图谱库</label>
  <select onchange="location.href='?store='+this.value">%STORE_OPTIONS%</select>
  <label class="muted">聚焦标的</label>
  <select onchange="location.href='?store=%STORE_NAME%&focus='+encodeURIComponent(this.value)">%FOCUS_OPTIONS%</select>
  %NOTE%
  <input id="search" placeholder="搜索节点（名称/ID）" oninput="onSearch(this.value)">
  <div class="legend">
    <div><span class="dot" style="background:#d62728"></span>聚焦标的（红）</div>
    <div><span class="dot" style="background:#4a86e8"></span>公司</div>
    <div><span class="dot" style="background:#33a02c"></span>组件/产品</div>
    <div><span class="dot" style="background:#ff7f0e"></span>事件（红框=近5日）</div>
    <div><span class="dot" style="background:#1e7e34"></span>判断·命中</div>
    <div><span class="dot" style="background:#b71c1c"></span>判断·未中</div>
    <div><span class="dot" style="background:#9467bd"></span>判断·待回测</div>
    <div><span class="dot" style="background:#9e9e9e"></span>判断·中性观察</div>
  </div>
  <h4>关系筛选</h4>
  <div class="filters" id="filters"></div>
  <h4>结果筛选（判断节点）</h4>
  <div class="filters" id="ofilters">
    <label><input type="checkbox" checked value="hit" onchange="onOutcomeFilter()"> 命中</label>
    <label><input type="checkbox" checked value="miss" onchange="onOutcomeFilter()"> 未中</label>
    <label><input type="checkbox" checked value="pending" onchange="onOutcomeFilter()"> 待回测</label>
    <label><input type="checkbox" checked value="neutral" onchange="onOutcomeFilter()"> 中性观察</label>
  </div>
  <h4>统计</h4>
  <div class="muted" id="stats"></div>
  <div class="muted" id="ostats" style="margin-top:6px"></div>
</div>
<div id="graph"></div>
<div id="right"><h3>节点详情</h3><div id="detail" class="muted">点击图中节点查看详情（属性、关系、关联事件与判断）</div></div>
<script>
let network, allNodes, allEdges, nodeMap = {};
const EDGE_TYPES = %EDGE_TYPES%;
const FOCUS_ID = %FOCUS_ID%;
const STORE_NAME = %STORE_NAME_JS%;

fetch('/api/graph?store=' + STORE_NAME + '&focus=' + FOCUS_ID).then(r => r.json()).then(g => {
  window._edgesAll = g.edges;
  window._nodesAll = g.nodes;
  allNodes = new vis.DataSet(g.nodes);
  allEdges = new vis.DataSet(g.edges);
  g.nodes.forEach(n => nodeMap[n.id] = n);
  network = new vis.Network(document.getElementById('graph'),
    {nodes: allNodes, edges: allEdges},
    {physics: {solver: 'forceAtlas2Based', forceAtlas2Based: {springLength: 120, gravitationalConstant: -60}},
     interaction: {hover: true, zoomView: true, dragView: true, dragNodes: true}});
  if (g.nodes.length) { try { network.fit(); } catch (e) {} }  // 数据落图后立即取景，避免物理稳定前白屏
  document.getElementById('stats').textContent =
    `节点 ${g.nodes.length} · 边 ${g.edges.length} · 公司 ${g.nodes.filter(n=>n.group==='Company').length} · 事件 ${g.nodes.filter(n=>n.group==='Event').length} · 判断 ${g.nodes.filter(n=>n.group==='Prediction').length}`;
  const oc = g.nodes.filter(n => n.outcome);
  const ocCount = o => oc.filter(n => n.outcome === o).length;
  const ocHit = ocCount('hit'), ocAll = ocCount('hit') + ocCount('miss');
  document.getElementById('ostats').textContent =
    `结果：命中 ${ocHit} · 未中 ${ocCount('miss')} · 待回测 ${ocCount('pending')} · 中性 ${ocCount('neutral')}` +
    (ocAll ? `（命中率 ${(ocHit/ocAll*100).toFixed(0)}%）` : '');
  buildFilters();
  network.on('click', p => { if (p.nodes.length) showDetail(p.nodes[0]); });
  if (FOCUS_ID && nodeMap[FOCUS_ID]) {
    network.once('stabilized', () => {
      network.focus(FOCUS_ID, {scale: 1.1, animation: {duration: 800, easingFunction: 'easeInOutQuad'}});
      network.selectNodes([FOCUS_ID]);
    });
    showDetail(FOCUS_ID);
  }
});

function buildFilters() {
  const box = document.getElementById('filters');
  EDGE_TYPES.forEach(t => {
    const lb = document.createElement('label');
    lb.innerHTML = `<input type="checkbox" checked onchange="onFilter()"> ${t}`;
    box.appendChild(lb);
  });
}
function onFilter() {
  const checked = [...document.querySelectorAll('#filters input')].map(i => i.checked);
  const keep = EDGE_TYPES.filter((t, i) => checked[i]);
  allEdges.clear();
  allEdges.add(window._edgesAll.filter(e => keep.includes(e.label)));
}
function onOutcomeFilter() {
  const keep = [...document.querySelectorAll('#ofilters input')].filter(i => i.checked).map(i => i.value);
  allNodes.clear();
  allNodes.add(window._nodesAll.filter(n => n.group !== 'Prediction' || keep.includes(n.outcome || 'pending')));
  const ids = new Set(allNodes.getIds());
  allEdges.clear();
  allEdges.add(window._edgesAll.filter(e => ids.has(e.from) && ids.has(e.to)));
}
function onSearch(q) {
  if (!q) { network.unselectAll(); return; }
  const hit = Object.values(nodeMap).find(n => (n.label||'').includes(q) || n.id.includes(q));
  if (hit) { network.selectNodes([hit.id]); network.focus(hit.id, {scale: 1.2, animation: true}); showDetail(hit.id); }
}
function esc(s) { return String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function linkRows(links, arrow) {
  return Object.entries(links||{}).map(([lt, arr]) =>
    arr.map(x => `<div class="card"><span class="badge">${esc(lt)}</span> ${arrow} <b>${esc(x.name)}</b> <span class="muted">${esc(x.type)}</span></div>`).join('')
  ).join('');
}
function showDetail(id) {
  fetch('/api/node/' + encodeURIComponent(id) + '?store=' + STORE_NAME).then(r => r.json()).then(d => {
    if (d.error) return;
    const props = Object.entries(d.properties||{}).map(([k,v]) =>
      `<tr><td class="muted">${esc(k)}</td><td>${esc(v)}</td></tr>`).join('');
    document.getElementById('detail').innerHTML =
      `<div class="card"><b>${esc(d.object_type)}</b> <code>${esc(d.instance_id)}</code></div>` +
      `<table style="width:100%;font-size:12px">${props}</table>` +
      `<h4>出边关系</h4>${linkRows(d.links, '→') || '<div class="muted">无</div>'}` +
      `<h4>入边关系</h4>${linkRows(d.incoming, '←') || '<div class="muted">无</div>'}`;
  });
}
</script></body></html>"""


def render_page(store: ObjectStore, store_name: str, focus: str,
                store_names: list[str]) -> str:
    """渲染图谱页：标的切换器 + 图谱库切换器 + 未覆盖说明 + 聚焦标红居中。"""
    focus_id, covered = resolve_focus(store, store_name, focus)
    comps = companies_of(store)
    focus_options = "".join(
        f"<option value='{cid}'{' selected' if cid == focus_id else ''}>{name}</option>"
        for cid, name in comps)
    store_options = "".join(
        f"<option value='{n}'{' selected' if n == store_name else ''}>{_STORE_LABEL.get(n, n)}</option>"
        for n in store_names)
    note = ""
    if focus and not covered:
        note = (f"<div class='note'>标的 {focus} 在本图谱库无节点——"
                f"自选池标的 Phase 1 仅覆盖资金面/估值/流向预测，事件图谱需单独配置。"
                f"已回落到默认焦点。</div>")
    focus_name = next((n for cid, n in comps if cid == focus_id), focus_id or "（空库）")
    title = f"{focus_name} · 产业链图谱 · {_STORE_LABEL.get(store_name, store_name)}"
    edge_types = sorted({lt for inst in store.get_all_instances() for lt in inst.links})
    return (_PAGE
            .replace("%TITLE%", title)
            .replace("%STORE_OPTIONS%", store_options)
            .replace("%FOCUS_OPTIONS%", focus_options)
            .replace("%NOTE%", note)
            .replace("%STORE_NAME%", store_name)
            .replace("%STORE_NAME_JS%", json.dumps(store_name))
            .replace("%FOCUS_ID%", json.dumps(focus_id))
            .replace("%EDGE_TYPES%", json.dumps(edge_types, ensure_ascii=False)))


def make_handler(stores: dict[str, ObjectStore]):
    class _StoreCache:
        """按 store 文件 mtime 自动重载——图谱数据每日晨跑更新，
        此前需重启服务才可见（2026-11-30 C-MED 事件踩坑实证）。"""
        def __init__(self, initial: dict[str, ObjectStore], paths: dict[str, Path]):
            self.stores = dict(initial)
            self.paths = paths
            self.mtimes = {n: (p.stat().st_mtime if p.is_file() else 0.0)
                           for n, p in paths.items()}

        def get(self, name: str) -> ObjectStore:
            p = self.paths.get(name)
            if p and p.is_file():
                mt = p.stat().st_mtime
                if mt != self.mtimes.get(name):
                    self.stores[name] = ObjectStore(build_ontology(), db_path=str(p))
                    self.mtimes[name] = mt
            return self.stores[name]

    cache = _StoreCache(stores, getattr(make_handler, "_paths", {}))
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: str | bytes, ctype="text/html; charset=utf-8", status=200):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, status=200):
            self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", status)

        def _auth_ok(self) -> bool:
            token = os.environ.get("AML_WEB_TOKEN", "")
            if not token:
                return True
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self.headers.get("Authorization") == f"Bearer {token}" or q.get("token", [""])[0] == token

        def do_GET(self):
            if not self._auth_ok():
                self._send("<h3>401 Unauthorized</h3>", status=401)
                return
            u = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(u.query)
            path = u.path.rstrip("/") or "/"
            store_name = qs.get("store", ["anchor"])[0]
            store = cache.get(store_name) if store_name in cache.stores else next(iter(cache.stores.values()))
            if path == "/":
                focus = qs.get("focus", [""])[0]
                self._send(render_page(store, store_name, focus, sorted(stores)))
            elif path == "/api/graph":
                focus_id, covered = resolve_focus(store, store_name, qs.get("focus", [""])[0])
                self._json(graph_json(store, focus_id=focus_id if covered else None))
            elif path.startswith("/api/node/"):
                self._json(node_detail(store, urllib.parse.unquote(path.split("/api/node/")[-1])))
            elif path == "/static/vis-network.min.js":
                f = PKG_ROOT / "static" / "vis-network.min.js"
                if f.is_file():
                    self._send(f.read_bytes(), "application/javascript; charset=utf-8")
                else:
                    self._send("not found", status=404)
            else:
                self._send("<h3>404</h3>", status=404)

        def log_message(self, fmt, *args):
            pass

    return Handler


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--store", action="append", default=None,
                    help="name:dbpath，可重复；默认 anchor+icg 双库")
    ap.add_argument("--dual-stack", action="store_true",
                    help="同时监听 IPv4 与 IPv6（解决浏览器 localhost 解析到 ::1 无法访问）")
    args = ap.parse_args()
    specs = args.store or [f"anchor:{PKG_ROOT / 'data' / 'anchor_store.db'}",
                           f"icg:{PKG_ROOT / 'data' / 'icg_store.db'}",
                           f"pool:{PKG_ROOT / 'data' / 'pool_store.db'}"]
    stores = {}
    paths = {}
    for spec in specs:
        name, _, p = spec.partition(":")
        db = Path(p)
        if not db.is_absolute():
            db = PKG_ROOT / db
        stores[name] = ObjectStore(build_ontology(), db_path=str(db))
        paths[name] = db
        g = graph_json(stores[name])
        print(f"图谱库 {name}：节点 {len(g['nodes'])} · 边 {len(g['edges'])}（{db.name}）")
    make_handler._paths = paths  # 供 _StoreCache 按 mtime 自动重载
    handler = make_handler(stores)
    if args.dual_stack:
        server_cls = _dual_stack_server_class()
        server = server_cls(("::", args.port), handler)
        print(f"交互图谱（双栈）：http://127.0.0.1:{args.port}/ 或 http://[::1]:{args.port}/")
    else:
        server = ThreadingHTTPServer((args.host, args.port), handler)
        print(f"交互图谱：http://{args.host}:{args.port}/ （标的切换/图谱库切换/聚焦）")
    if os.environ.get("AML_WEB_TOKEN"):
        print("令牌模式已启用（?token=... 或 Bearer）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


def _dual_stack_server_class():
    import socket

    class DualStack(ThreadingHTTPServer):
        address_family = socket.AF_INET6

        def server_bind(self):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
            return super().server_bind()

    return DualStack


if __name__ == "__main__":
    main()
