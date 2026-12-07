"""总门户（index）：系统全部页面与运行状态的统一入口 + 股价分析工作台。

    python serve_portal.py --port 8009            # 动态服务（含 /output/ 文件路由、/stock 分析页）
    python serve_portal.py --dump ../index.html   # 生成静态主页快照后退出

展示：今日运行状态卡片（AI链/研究服务/告警）+ 全部服务链接 + 最新产物 + /stock 股价分析 + /models 模型配置。
/stock 三维框架（资金面>技术面>基本面，对齐 Ref/DailyReports 日报口径）：
  资金面（最高优先级）：新浪逐日主力/全口径净流入 + 流向规律（streak/背离/流入率/次日统计）
  + 同日图谱事件归因；技术面：MA/乖离/量比/RSI6/支撑压力；基本面：估值推理+图谱事件。
数据底座 moneyflow.json / valuation.json 由每日流水线刷新，本页只读，渲染不联网。
"""

import argparse
import html
import json
import re
import sqlite3
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

PKG_ROOT = Path(__file__).resolve().parent
if str(PKG_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PKG_ROOT / "src"))  # 供 icg.fetch_moneyflow / icg.fetch_valuation

_CSS = """
*{box-sizing:border-box}
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;margin:0;background:#eef1f6;color:#222}
.topbar{background:linear-gradient(135deg,#154f8b,#0e3a68);color:#fff;padding:20px 0 16px}
.topbar h1{margin:0;font-size:20px;letter-spacing:1px}
.topbar .sub{color:#b9cee4;font-size:12px;margin-top:5px}
.topbar .date{color:#dce8f5;font-size:12px;text-align:right}
.notice{background:#fff8e6;border:1px solid #f0dfa8;color:#8a6d00;font-size:12px;
padding:8px 14px;border-radius:8px;margin:16px 0 0}
.wrap{max-width:1080px;margin:0 auto;padding:0 20px}
.row{display:flex;justify-content:space-between;align-items:flex-end}
.section{margin:24px 0 12px;color:#154f8b;font-size:15px;font-weight:bold;
border-left:4px solid #154f8b;padding-left:8px;letter-spacing:1px}
.section.flow{color:#b71c1c;border-left-color:#b71c1c}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px}
.card.wide{grid-column:span 2}
.card{background:#fff;border:1px solid #e3e8ef;border-radius:10px;padding:16px;
box-shadow:0 1px 3px rgba(20,40,80,.06)}
.card h3{margin:0 0 10px;font-size:13px;color:#666;font-weight:normal}
.big{font-size:28px;font-weight:700;color:#154f8b;line-height:1.1}
.big small{font-size:13px;color:#999;font-weight:normal}
a.btn{display:inline-block;margin:6px 6px 0 0;padding:5px 12px;border:1px solid #154f8b;border-radius:6px;
color:#154f8b;text-decoration:none;font-size:12px}
a.btn:hover{background:#154f8b;color:#fff}
a.btn.solid{background:#154f8b;color:#fff}
a.btn.solid:hover{background:#0e3a68}
.muted{color:#888;font-size:12px}
.inp{width:100px;padding:3px 6px;border:1px solid #cfd8e3;border-radius:4px;font-size:12px;font-family:inherit}
.inp.wide{width:100%}
button.btn{cursor:pointer;background:#154f8b;color:#fff;border:1px solid #154f8b;border-radius:6px;padding:5px 12px;font-size:12px;margin:8px 6px 0 0}
button.btn.ghost{background:#fff;color:#666;border-color:#ccc}
button.btn:hover{background:#0e3a68}
button.btn.ghost:hover{background:#f0f2f6;color:#333}
.mod{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;background:#fff3e0;color:#e65100;margin-left:6px}
.alerts{max-height:96px;overflow-y:auto}
.prod{display:flex;align-items:center;gap:10px;padding:9px 2px;border-bottom:1px solid #f0f2f6}
.prod:last-child{border-bottom:none}
.ptag{flex:none;display:inline-block;min-width:36px;text-align:center;padding:2px 0;
border-radius:10px;color:#fff;font-size:11px}
.prod a{color:#154f8b;text-decoration:none;font-size:13px;font-weight:bold}
.prod a:hover{text-decoration:underline}
.prod .fname{margin-left:auto;color:#aaa;font-size:11px;font-family:Consolas,monospace;white-space:nowrap}
.foot{margin:28px 0 18px;color:#aaa;font-size:11px;text-align:center}
table.tbl{border-collapse:collapse;width:100%;margin-top:8px}
table.tbl td,table.tbl th{border:1px solid #e3e8ef;padding:4px 8px;font-size:12px;text-align:left}
table.tbl th{background:#f0f4f9;color:#555;font-weight:normal}
.up{color:#d32f2f;font-weight:bold}.down{color:#1e7e34;font-weight:bold}
.chip{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin:2px 4px 2px 0}
.flowhero{display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
.flowhero .num{font-size:30px;font-weight:700}
.sel{margin:14px 0 2px;font-size:12px}
.sel a{color:#154f8b;text-decoration:none;margin-right:10px}
.sel a.cur{font-weight:bold;border-bottom:2px solid #154f8b;padding-bottom:2px}
ul.lines{margin:8px 0 0;padding-left:18px}ul.lines li{font-size:13px;margin:4px 0;line-height:1.5}
"""

LINKS = [
    ("研究审核台", "http://127.0.0.1:8013/", "待审核简报队列 · 四象限排序 · 一键通过/驳回"),
    ("图谱查询服务", "http://127.0.0.1:8012/api/announcements/EV-20261029-1225636931", "I4/I5 只读接口（公告/指标/证据）"),
]

_STOCK_DESC = "全部监测 + 自选标的 · 资金面 / 技术面 / 基本面 · 资金流向为最高优先级"
_KB_DESC = "标的自我中心网络 · 判断结果着色 · 图谱库/聚焦标的可切换"
_MODELS_DESC = "估值推理 / 资金流规律 / 四象限分级 / 数字护栏 · 阈值集中配置 · 保存即时生效"
_POOL_DESC = "添加沪深 A 股标的 · 自动回填 300 天数据 · 次日晨跑接管每日跟踪"

_MIME = {".html": "text/html; charset=utf-8", ".pdf": "application/pdf",
         ".md": "text/markdown; charset=utf-8", ".json": "application/json"}

# 产物区清单：（显示名, 徽章, glob, 颜色）
_PRODUCTS = [
    ("示例新材每日可发布文案", "文案", "article_anchor_*.html", "#b71c1c"),
    ("示例新材自媒体简报（脱敏）", "简报", "media_anchor_*.md", "#e65100"),
    ("示例新材锚点日报", "日报", "anchor_report_*.html", "#154f8b"),
    ("AI 算力链日报", "日报", "daily_report_*.html", "#2e6da4"),
    ("周度复盘", "周报", "weekly_review_*.md", "#1e7e34"),
]


def _store_stats(db_path: Path) -> dict:
    c = sqlite3.connect(db_path)
    out = {}
    for t in ("Event", "Prediction", "BacktestResult"):
        out[t] = c.execute("select count(*) from objects where object_type_id=?", (t,)).fetchone()[0]
    today = datetime.now().strftime("%Y-%m-%d")
    out["new_events"] = c.execute(
        "select count(*) from objects where object_type_id='Event' and created_at >= ?", (today,)).fetchone()[0]
    return out


def _research_stats() -> dict:
    db = PKG_ROOT / "data" / "research.db"
    if not db.is_file():
        return {}
    c = sqlite3.connect(db)
    return dict(c.execute("select status, count(*) from research_tasks group by status").fetchall())


def _alerts_today() -> list[str]:
    """今日告警文件名列表（output/alerts/YYYYMMDD_*.md），新的在前。"""
    d = PKG_ROOT / "output" / "alerts"
    today = datetime.now().strftime("%Y%m%d")
    return sorted((f.name for f in d.glob(f"{today}_*.md")), reverse=True) if d.is_dir() else []


def _alert_label(name: str) -> str:
    """20261101_122921_pledge_watch.md → '12:29 pledge_watch'。"""
    try:
        _, hhmmss, kind = name[:-3].split("_", 2)
        return f"{hhmmss[:2]}:{hhmmss[2:4]} {kind}"
    except (ValueError, IndexError):
        return name


def _latest_one(pattern: str) -> str | None:
    fs = sorted((PKG_ROOT / "output").glob(pattern),
                key=lambda f: f.stat().st_mtime, reverse=True)
    return fs[0].name if fs else None


def _product_rows(out_base: str) -> str:
    rows = []
    for label, tag, pat, color in _PRODUCTS:
        name = _latest_one(pat)
        if not name:
            continue
        mt = datetime.fromtimestamp(
            (PKG_ROOT / "output" / name).stat().st_mtime).strftime("%m-%d %H:%M")
        rows.append(
            f"<div class='prod'><span class='ptag' style='background:{color}'>{tag}</span>"
            f"<a href='{out_base}{name}' target='_blank'>{label}</a>"
            f"<span class='fname'>{name} · {mt}</span></div>")
    return "".join(rows)


def _event_url(p: dict) -> str:
    """事件出处链接：优先 source_url（巨潮 PDF 直链）；
    缺失时按事件 ID 规则回推（EV-<YYYYMMDD>-<公告ID> → static.cninfo finalpage）。"""
    u = p.get("source_url", "")
    if u:
        return u
    m = re.fullmatch(r"EV-(\d{4})(\d{2})(\d{2})-(\d+)", p.get("event_id", ""))
    if m:
        return (f"http://static.cninfo.com.cn/finalpage/"
                f"{m.group(1)}-{m.group(2)}-{m.group(3)}/{m.group(4)}.PDF")
    return ""


def _events_by_company(name: str, dates: list[str] | None = None, limit: int = 3) -> dict[str, list[tuple[str, str]]]:
    """图谱事件按公司名匹配（标题前缀），{date: [(title, 出处url), ...]} 按日期降序截 limit 天。
    dates 给定时只取这些日期（资金流归因）；否则取最近 limit 天（基本面近况）。"""
    db = PKG_ROOT / "data" / "anchor_store.db"
    if not db.is_file() or not name:
        return {}
    c = sqlite3.connect(db)
    hits: dict[str, list[tuple[str, str]]] = {}
    for (props,) in c.execute("select properties from objects where object_type_id='Event'"):
        try:
            p = json.loads(props)
        except json.JSONDecodeError:
            continue
        t, d = p.get("title", ""), p.get("event_date", "")
        if name in t and (dates is None or d in dates):
            hits.setdefault(d, []).append((t, _event_url(p)))
    return dict(sorted(hits.items(), reverse=True)[:limit])


def _holder_actions(name: str, days: int = 90) -> list[tuple[str, str, str, str, str]]:
    """大股东资金行为台账（图谱真实事件）：[(date, 类型, 方向, 标题, 出处url)] 按日期降序。

    类型与方向由 icg.fetch_valuation.classify_holder_action 判定：
    质押/减持/解禁=偏空（资金需求或筹码供给），增持/回购/解押=偏多，激励=中性。
    """
    from datetime import timedelta

    from icg.fetch_valuation import classify_holder_action

    db = PKG_ROOT / "data" / "anchor_store.db"
    if not db.is_file() or not name:
        return []
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    c = sqlite3.connect(db)
    out = []
    for (props,) in c.execute("select properties from objects where object_type_id='Event'"):
        try:
            p = json.loads(props)
        except json.JSONDecodeError:
            continue
        t, d = p.get("title", ""), p.get("event_date", "")
        if name not in t or d < cutoff:
            continue
        ca = classify_holder_action(t)
        if ca:
            out.append((d, ca[0], ca[1], t, _event_url(p)))
    out.sort(reverse=True)
    return out


def _graph_coverage(root: Path | None = None) -> dict:
    """ticker → (图谱库, company_id, 公司名)：读两个图谱库的 Company 节点（图谱页联动数据）。
    root 供测试注入，默认项目根。"""
    root = root or PKG_ROOT
    out = {}
    for store_name, db in (("anchor", root / "data" / "anchor_store.db"),
                           ("icg", root / "data" / "icg_store.db"),
                           ("pool", root / "data" / "pool_store.db")):
        if not db.is_file():
            continue
        c = sqlite3.connect(db)
        try:
            rows = c.execute(
                "select properties from objects where object_type_id='Company'").fetchall()
        finally:
            c.close()
        for (props,) in rows:
            try:
                p = json.loads(props)
            except json.JSONDecodeError:
                continue
            tk = p.get("ticker", "")
            if tk and tk not in out:
                out[tk] = (store_name, p.get("company_id", ""), p.get("name", ""))
    return out


def _context_bar() -> str:
    """首页"当前标的"上下文条：选择后「股价分析」「产业链图谱」两张卡联动。
    未建图谱的标的（自选池 Phase 1）图谱卡隐藏、如实标注。"""
    from icg.fetch_moneyflow import load_moneyflow
    mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
    cov = _graph_coverage()
    kb_base = "http://127.0.0.1:8010/"
    tickers = sorted(mf, key=lambda x: (x != "999806", x))
    options = "".join(
        f"<option value='{t}'{' selected' if t == '999806' else ''}>"
        f"{mf[t].get('name', t)}（{t}）</option>" for t in tickers)
    gmap = {t: [s, cid] for t, (s, cid, _) in cov.items()}
    return f"""
<div class="card" style="margin-bottom:14px"><h3>当前标的</h3>
<select id="stockSel" onchange="onStock()" style="padding:6px;font-size:13px;min-width:240px">{options}</select>
<span class="muted" style="margin-left:10px">「股价分析」与「产业链图谱」随选择联动；未建图谱的标的仅提供股价分析</span></div>
<script>
var GMAP = {json.dumps(gmap, ensure_ascii=False)};
var KB_BASE = {json.dumps(kb_base)};
function onStock() {{
  var t = document.getElementById('stockSel').value;
  try {{ localStorage.setItem('kg_stock', t); }} catch (e) {{}}
  document.getElementById('stockGo').href = '/stock?ticker=' + t;
  var kb = document.getElementById('kbGo');
  var none = document.getElementById('kbNone');
  var g = GMAP[t];
  if (g) {{
    kb.style.display = ''; none.style.display = 'none';
    kb.href = KB_BASE + '?store=' + g[0] + '&focus=' + encodeURIComponent(g[1]);
  }} else {{
    kb.style.display = 'none'; none.style.display = '';
  }}
}}
window.addEventListener('load', function() {{
  try {{
    var saved = localStorage.getItem('kg_stock');
    if (saved && document.querySelector('#stockSel option[value="' + saved + '"]')) {{
      document.getElementById('stockSel').value = saved;
    }}
  }} catch (e) {{}}
  onStock();
}});
</script>"""


def build_page(out_base: str, stock_href: str = "/stock",
               models_href: str = "/models", pool_href: str = "/pool",
               rules_href: str = "/rules", patterns_href: str = "/patterns",
               comp_href: str = "/comp") -> str:
    """渲染主页 HTML。out_base 是产物链接前缀：
    动态服务时传 "/output/"（走文件路由），静态快照传 "industry_chain/output/"（file:// 相对路径）。"""
    today = datetime.now().strftime("%Y-%m-%d %A")
    i = _store_stats(PKG_ROOT / "data" / "icg_store.db")
    rs = _research_stats()
    waiting = rs.get("WAITING_REVIEW", 0)
    alerts = _alerts_today()
    alert_links = (" ".join(f"<a class='btn' href='{out_base}alerts/{n}' target='_blank'>{_alert_label(n)}</a>"
                            for n in alerts[:8]) or "<span class='muted'>今日暂无</span>")

    link_cards = "".join(
        f"<div class='card'><h3>{t}</h3><p class='muted' style='min-height:32px;margin:6px 0'>{d}</p>"
        f"<a class='btn solid' href='{u}' target='_blank'>打开</a></div>" for t, u, d in LINKS)
    notice = ""
    kb_base = "http://127.0.0.1:8010/"
    # 股价分析/图谱/模型配置/自选池是本门户自带或反代页面，置顶；股价与图谱随"当前标的"联动
    stock_card = (f"<div class='card'><h3>股价分析</h3>"
                  f"<p class='muted' style='min-height:32px;margin:6px 0'>{_STOCK_DESC}</p>"
                  f"<a class='btn solid' id='stockGo' href='{stock_href}' target='_blank'>打开</a>"
                  f"<a class='btn' href='/desk' target='_blank'>工作台</a>"
                  f"<a class='btn' href='/dashboard' target='_blank'>仪表盘</a></div>")
    kb_card = (f"<div class='card'><h3>产业链图谱</h3>"
               f"<p class='muted' style='min-height:32px;margin:6px 0'>{_KB_DESC}</p>"
               f"<a class='btn solid' id='kbGo' href='{kb_base}?store=anchor&focus=S999806' "
               f"target='_blank'>打开</a>"
               f"<a class='btn' href='{comp_href}' target='_blank'>对照表</a>"
               f"<span id='kbNone' class='muted' style='display:none'>图谱未覆盖（Phase 1 仅股价分析）</span></div>")
    models_card = (f"<div class='card'><h3>模型配置</h3>"
                   f"<p class='muted' style='min-height:32px;margin:6px 0'>{_MODELS_DESC}</p>"
                   f"<a class='btn solid' href='{models_href}' target='_blank'>打开</a>"
                   f"<a class='btn' href='{rules_href}' target='_blank'>规则全景</a>"
                   f"<a class='btn' href='{patterns_href}' target='_blank'>已验证规律</a></div>")
    pool_card = (f"<div class='card'><h3>自选股票池</h3>"
                 f"<p class='muted' style='min-height:32px;margin:6px 0'>{_POOL_DESC}</p>"
                 f"<a class='btn solid' href='{pool_href}' target='_blank'>打开</a></div>")
    link_cards = stock_card + kb_card + models_card + pool_card + link_cards

    # 状态卡只承载统计数字（导航统一在工作台，文件统一在产物清单，避免冗余入口）
    stat_cards = f"""
    <div class="card"><h3>AI 算力链</h3>
      <div class="big">{i['Event']}<small> 事件</small></div>
      <div class="muted">判断 {i['Prediction']} · 回测 {i['BacktestResult']} · 今日新事件 {i['new_events']}</div></div>
    <div class="card"><h3>研究服务</h3>
      <div class="big">{waiting}<small> 待审核</small></div>
      <div class="muted">{" · ".join(f"{k} {v}" for k, v in sorted(rs.items())) or "（research.db 未建）"}</div></div>
    <div class="card"><h3>系统自检</h3>
      <div class="big" style="font-size:22px">自检</div>
      <div class="muted">跑批健康 · 数据新鲜度 · 服务存活</div>
      <a class="btn solid" href="/health" target="_blank">打开</a></div>
    <div class="card wide"><h3>触发线告警</h3>
      <div class="big">{len(alerts)}<small> 今日</small></div>
      <div class="muted">质押触发线 + 清单迁移即时告警</div>
      <div class="alerts">{alert_links}</div></div>"""

    prod_rows = _product_rows(out_base)
    out_card = f"<div class='card'><h3>产物清单</h3>{prod_rows}</div>" if prod_rows else ""
    context_bar = _context_bar()

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>KG-Ledger · 总门户</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>KG-Ledger · 总门户</h1><div class="sub">产业图谱 / 研究服务 / 审核闭环 统一入口</div></div>
  <div class="date">{today}</div>
</div></div>
<div class="wrap">{notice}
<div class="section">工作台</div>
{context_bar}
<div class="grid">{link_cards}</div>
<div class="section">运行状态</div>
<div class="grid">{stat_cards}</div>
<div class="section">最新产物</div>
{out_card}
<div class="foot">KG-Ledger · serve_portal · 静态快照由每日流水线自动刷新（serve_portal.py --dump）</div>
</div></body></html>"""


def _flow_span(wan: float) -> str:
    cls = "up" if wan > 0 else ("down" if wan < 0 else "")
    return f"<span class='{cls}'>{wan:+,.0f}</span>"


def _pct_span(pct: float) -> str:
    cls = "up" if pct > 0 else ("down" if pct < 0 else "")
    return f"<span class='{cls}'>{pct:+.2f}%</span>"


# --- 内联 SVG 图表（零外部依赖，隧道/file:// 皆可渲染；红=流入/涨，绿=流出/跌） ----

def _svg_open(w: int, h: int) -> str:
    return (f"<svg viewBox='0 0 {w} {h}' style='width:100%;height:auto;background:#fafbfc;"
            f"border:1px solid #e9edf2;border-radius:6px'>")


def _svg_axes_notes(rows, W: int, H: int, pad: int, caption: str) -> str:
    return (f"<text x='{pad}' y='{pad - 8}' font-size='10' fill='#999'>{caption}</text>"
            f"<text x='{pad}' y='{H - 6}' font-size='10' fill='#999'>{rows[0]['date'][5:]}</text>"
            f"<text x='{W - pad}' y='{H - 6}' font-size='10' fill='#999' text-anchor='end'>"
            f"{rows[-1]['date'][5:]}</text>")


def _svg_flow(flows: list[dict], n: int = 20) -> str:
    """主力净流入逐日柱状图（近 N 日，零线居中，悬停出数值）。"""
    rows = flows[-n:]
    if not rows:
        return ""
    vals = [f["r0_wan"] for f in rows]
    W, H, pad = 720, 150, 30
    vmax = max(max(vals), -min(vals), 1)
    mid = H / 2
    step = (W - 2 * pad) / len(vals)
    bw = step * 0.62
    parts = [_svg_open(W, H),
             f"<line x1='{pad}' y1='{mid}' x2='{W - pad}' y2='{mid}' stroke='#bbb'/>"]
    for i, v in enumerate(vals):
        x = pad + i * step + (step - bw) / 2
        bh = abs(v) / vmax * (mid - pad - 6)
        y = mid - bh if v >= 0 else mid
        color = "#d32f2f" if v >= 0 else "#1e7e34"
        parts.append(f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{max(bh, 0.5):.1f}' "
                     f"fill='{color}'><title>{rows[i]['date']} 主力净流入 {v:+,.0f} 万</title></rect>")
    parts.append(_svg_axes_notes(rows, W, H, pad, f"主力净流入（万）· 红流入/绿流出 · 极值 ±{vmax:,.0f}"))
    parts.append("</svg>")
    return "".join(parts)


def _svg_amount(flows: list[dict], n: int = 20) -> str:
    """成交额柱状图 + 5 日均额线（量能分析主图）。"""
    rows = [f for f in flows[-n:] if f.get("amount_yi")]
    if not rows:
        return ""
    vals = [f["amount_yi"] for f in rows]
    W, H, pad = 720, 150, 30
    vmax = max(vals) * 1.12
    step = (W - 2 * pad) / len(vals)
    bw = step * 0.62

    def y(v):
        return H - pad - v / vmax * (H - 2 * pad - 8)

    parts = [_svg_open(W, H)]
    for i, v in enumerate(vals):
        x = pad + i * step + (step - bw) / 2
        parts.append(f"<rect x='{x:.1f}' y='{y(v):.1f}' width='{bw:.1f}' height='{H - pad - y(v):.1f}' "
                     f"fill='#90a4ae'><title>{rows[i]['date']} 成交额 {v} 亿 · 换手 "
                     f"{rows[i].get('turnover_pct')}%</title></rect>")
    pts = []
    for i in range(4, len(vals)):
        m5 = sum(vals[i - 4:i + 1]) / 5
        pts.append(f"{pad + i * step + step / 2:.1f},{y(m5):.1f}")
    if pts:
        parts.append(f"<polyline points='{' '.join(pts)}' fill='none' stroke='#e65100' stroke-width='2'/>")
    parts.append(_svg_axes_notes(rows, W, H, pad,
                                 f"成交额（亿，灰柱）+ 5 日均额（橙线）· 区间峰值 {max(vals)} 亿"))
    parts.append("</svg>")
    return "".join(parts)


def _svg_price(flows: list[dict], n: int = 30) -> str:
    """收盘价 + MA5/MA10/MA20 折线图（近 N 日）。"""
    rows = [f for f in flows[-n:] if f.get("close")]
    closes = [f["close"] for f in rows]
    if len(closes) < 6:
        return ""

    def ma(k: int) -> list[float | None]:
        return [sum(closes[i - k + 1:i + 1]) / k if i >= k - 1 else None
                for i in range(len(closes))]

    series = [(closes, "#154f8b", 2.2, "收盘"), (ma(5), "#e65100", 1.4, "MA5"),
              (ma(10), "#7b1fa2", 1.4, "MA10"), (ma(20), "#888", 1.4, "MA20")]
    allv = [v for vals, _, _, _ in series for v in vals if v is not None]
    lo, hi = min(allv) * 0.985, max(allv) * 1.015
    W, H, pad = 720, 170, 34
    step = (W - 2 * pad) / (len(closes) - 1)

    def y(v):
        return pad + (hi - v) / (hi - lo) * (H - 2 * pad)

    parts = [_svg_open(W, H)]
    for vals, color, wd, _ in series:
        pts = " ".join(f"{pad + i * step:.1f},{y(v):.1f}" for i, v in enumerate(vals) if v is not None)
        parts.append(f"<polyline points='{pts}' fill='none' stroke='{color}' stroke-width='{wd}'/>")
    lx = pad
    for _, color, _, name in series:
        parts.append(f"<text x='{lx}' y='{pad - 8}' font-size='10' fill='{color}'>{name}</text>")
        lx += 52
    parts.append(f"<text x='{W - pad}' y='{pad - 8}' font-size='10' fill='#999' text-anchor='end'>"
                 f"区间 {lo:.2f}–{hi:.2f}</text>")
    parts.append(_svg_axes_notes(rows, W, H, pad, ""))
    parts.append(f"<text x='{pad}' y='{y(hi) + 4}' font-size='10' fill='#999'>{hi:.2f}</text>")
    parts.append(f"<text x='{pad}' y='{y(lo)}' font-size='10' fill='#999'>{lo:.2f}</text>")
    parts.append("</svg>")
    return "".join(parts)


def _svg_bigprob_conds(conds: list, base: float) -> str:
    """条件对比图：各条件历史大额发生率横条（红=当日激活，灰=未激活）vs 基准率虚线
    ——回答"明天 61% 这个数是怎么来的"。"""
    rows = [c for c in conds if c.get("n")]
    if not rows:
        return ""
    W, row_h, pad_l, pad_r = 720, 24, 230, 60
    top = 22
    H = top + len(rows) * row_h + 8
    span = W - pad_l - pad_r

    def x(p):
        return pad_l + p / 100 * span

    parts = [_svg_open(W, H)]
    parts.append(f"<line x1='{x(base * 100):.1f}' y1='{top - 6}' x2='{x(base * 100):.1f}' "
                 f"y2='{H - 6}' stroke='#e65100' stroke-dasharray='4 3'/>"
                 f"<text x='{x(base * 100):.1f}' y='{top - 8}' font-size='10' fill='#e65100' "
                 f"text-anchor='middle'>基准 {base * 100:.0f}%</text>")
    for i, c in enumerate(rows):
        y0 = top + i * row_h
        freq = c.get("freq", 0)
        color = "#d32f2f" if c.get("active") else "#c9d3de"
        parts.append(f"<text x='{pad_l - 8}' y='{y0 + 13}' font-size='10' fill='#555' "
                     f"text-anchor='end'>{html.escape(c['label'][:14])}</text>"
                     f"<rect x='{pad_l}' y='{y0 + 3}' width='{max(freq / 100 * span, 1):.1f}' "
                     f"height='{row_h - 8}' fill='{color}'>"
                     f"<title>{html.escape(c['label'])}：历史 {c['freq']}%（{c['n']} 天）"
                     f"{'· 当日激活' if c.get('active') else ''}</title></rect>"
                     f"<text x='{pad_l + freq / 100 * span + 5:.1f}' y='{y0 + 13}' font-size='10' "
                     f"fill='#555'>{c['freq']}%/{c['n']}天</text>")
    parts.append("</svg>")
    return "".join(parts)


def _svg_bigprob_track(history: list, n: int = 40) -> str:
    """逐日轨迹对照：预测概率折线（蓝）+ 实际发生背景列（红=发生，灰=未发生）
    ——概率线高企时红列是否密集，一眼看区分度。"""
    rows = [h for h in history if h.get("big") and h.get("big_actual") is not None][-n:]
    if len(rows) < 5:
        return ""
    W, H, pad = 720, 150, 34
    step = (W - 2 * pad) / len(rows)

    def y(p):
        return H - pad - p / 100 * (H - 2 * pad)

    parts = [_svg_open(W, H)]
    parts.append(f"<line x1='{pad}' y1='{y(50):.1f}' x2='{W - pad}' y2='{y(50):.1f}' "
                 f"stroke='#ddd' stroke-dasharray='4 3'/>")
    bw = step * 0.55
    for i, h in enumerate(rows):
        x = pad + i * step + (step - bw) / 2
        occurred = h["big_actual"]
        color = "#d32f2f" if occurred else "#c9d3de"
        parts.append(f"<rect x='{x:.1f}' y='{y(100):.1f}' width='{bw:.1f}' "
                     f"height='{(y(0) - y(100)):.1f}' fill='{color}' opacity='0.3'>"
                     f"<title>{h.get('target_date', '')} {'发生' if occurred else '未发生'}"
                     f"（预测 {h['big']['prob'] * 100:.0f}%）</title></rect>")
    pts = " ".join(f"{pad + i * step + step / 2:.1f},{y(h['big']['prob'] * 100):.1f}"
                   for i, h in enumerate(rows))
    parts.append(f"<polyline points='{pts}' fill='none' stroke='#154f8b' stroke-width='2'/>")
    parts.append(f"<text x='{pad}' y='{pad - 8}' font-size='10' fill='#999'>逐日预测概率（蓝线）"
                 f"vs 实际大额发生（红列=发生/灰列=未发生）· 近 {len(rows)} 天</text>"
                 f"<text x='{4}' y='{y(100) + 4}' font-size='10' fill='#999'>100%</text>"
                 f"<text x='{4}' y='{y(0)}' font-size='10' fill='#999'>0</text>")
    parts.append("</svg>")
    return "".join(parts)


def _svg_bigprob_calibration(buckets: dict) -> str:
    """校准图：各预测桶（平均预测概率, 实际发生率）散点 vs y=x 理想线，点大小∝样本天数
    ——点贴线说明概率可信，系统偏离一目了然。"""
    pts = [(v["avg_p"], v["occ_pct"], v["n"], b) for b, v in buckets.items()]
    if len(pts) < 2:
        return ""
    W, H, pad = 340, 190, 36

    def x(p):
        return pad + p / 100 * (W - 2 * pad)

    def y(p):
        return H - pad - p / 100 * (H - 2 * pad)

    parts = [_svg_open(W, H)]
    parts.append(f"<line x1='{x(0)}' y1='{y(0)}' x2='{x(100)}' y2='{y(100)}' "
                 f"stroke='#bbb' stroke-dasharray='4 3'/>"
                 f"<text x='{x(96)}' y='{y(96) - 5}' font-size='10' fill='#999' "
                 f"text-anchor='end'>理想校准线</text>")
    for px, py, n, b in pts:
        r = max(4.0, min(11.0, n / 3.0))
        parts.append(f"<circle cx='{x(px):.1f}' cy='{y(py):.1f}' r='{r:.0f}' "
                     f"fill='#154f8b' opacity='0.75'>"
                     f"<title>桶 {b}：平均预测 {px}% vs 实际 {py}%（{n} 天）</title></circle>"
                     f"<text x='{x(px):.1f}' y='{y(py) - r - 3:.1f}' font-size='10' "
                     f"fill='#154f8b' text-anchor='middle'>{n}天</text>")
    parts.append(f"<text x='{pad}' y='{pad - 10}' font-size='10' fill='#999'>校准图（横轴预测 / 纵轴实际）</text>"
                 f"<text x='{pad}' y='{H - 6}' font-size='10' fill='#999'>0</text>"
                 f"<text x='{W - pad}' y='{H - 6}' font-size='10' fill='#999' text-anchor='end'>100%</text>"
                 f"<text x='{4}' y='{y(100)}' font-size='10' fill='#999'>100%</text>"
                 f"<text x='{4}' y='{y(0)}' font-size='10' fill='#999'>0</text>")
    parts.append("</svg>")
    return "".join(parts)


def _svg_minute(pts: list, prev_close) -> str:
    """分时价格折线（盘中实时层）：价线 + 昨收参考虚线，红涨绿跌。"""
    if not pts or len(pts) < 2:
        return ""
    prices = [p[1] for p in pts]
    base = [prev_close] if prev_close else []
    lo, hi = min(prices + base) * 0.998, max(prices + base) * 1.002
    if hi <= lo:
        hi = lo + 0.01
    W, H, pad = 720, 140, 34
    step = (W - 2 * pad) / (len(prices) - 1)

    def y(v):
        return pad + (hi - v) / (hi - lo) * (H - 2 * pad)

    parts = [_svg_open(W, H)]
    if prev_close:
        parts.append(f"<line x1='{pad}' y1='{y(prev_close):.1f}' x2='{W - pad}' y2='{y(prev_close):.1f}' "
                     f"stroke='#bbb' stroke-dasharray='4 3'/>"
                     f"<text x='{W - pad}' y='{y(prev_close) - 4:.1f}' font-size='10' fill='#999' "
                     f"text-anchor='end'>昨收 {prev_close}</text>")
    poly = " ".join(f"{pad + i * step:.1f},{y(v):.1f}" for i, v in enumerate(prices))
    color = "#d32f2f" if (prev_close and prices[-1] >= prev_close) or not prev_close else "#1e7e34"
    parts.append(f"<polyline points='{poly}' fill='none' stroke='{color}' stroke-width='2'/>")

    def hm(t):
        return f"{t[:2]}:{t[2:]}" if len(t) == 4 else t

    parts.append(f"<text x='{pad}' y='{pad - 8}' font-size='10' fill='#999'>分时 "
                 f"{hm(pts[0][0])}–{hm(pts[-1][0])}</text>"
                 f"<text x='{pad}' y='{y(hi) + 4}' font-size='10' fill='#999'>{hi:.2f}</text>"
                 f"<text x='{pad}' y='{y(lo)}' font-size='10' fill='#999'>{lo:.2f}</text>")
    parts.append("</svg>")
    return "".join(parts)


def _ki_block(model: str, result) -> str:
    """资金流关键指标·单模型结果块（表格+口径说明）；多模型混搭时并排复用。"""
    if model == "spearman":
        rows = "".join(
            f"<tr><td>{k['label']}</td><td>{k['rho']:+.2f}</td><td>{k['n']}</td></tr>"
            for k in (result or []))
        if not rows:
            return ""
        return ("<table class='tbl'><tr><th>关键指标（与次日涨跌幅的秩相关）</th>"
                "<th>Spearman ρ</th><th>样本</th></tr>" + rows + "</table>"
                "<div class='muted' style='margin-top:4px'>ρ ∈ [-1,1]：指标值与次日涨跌幅的"
                "单调关系强度（秩相关法），|ρ| 越大关系越强；&lt;0.1 视为弱信号。</div>")
    if model == "ols":
        reg = result
        if not reg:
            return "<div class='muted'>回归模型样本不足（需 ≥15 对有效观测），未出具。</div>"
        fr = "".join(
            f"<tr><td>{f['label']}</td><td>{f['beta']:+.3f}</td><td>{f['beta_star']:+.2f}</td>"
            f"<td>{('%.2f' % f['t']) if f['t'] is not None else '—'}"
            f"{' <b>显著</b>' if f['t'] is not None and abs(f['t']) >= 2 else ''}</td></tr>"
            for f in reg["features"])
        oos = f"{reg['oos_r2']:.2f}" if reg["oos_r2"] is not None else "样本不足"
        oos_note = ("具备样本外解释力" if (reg["oos_r2"] or 0) > 0.05
                    else ("样本外解释力微弱" if (reg["oos_r2"] or 0) > 0
                          else "无样本外解释力——方程仅在样本内成立，不可外推"))
        return ("<table class='tbl'><tr><th>自变量（对次日涨跌幅 pp 的边际贡献）</th>"
                "<th>系数 β</th><th>标准化 β*</th><th>t 值</th></tr>" + fr + "</table>"
                f"<div class='muted' style='margin-top:4px'>OLS 线性回归（前 2/3 段训练 n={reg['n_train']}）："
                f"截距 {reg['intercept']:+.3f}，样本内 R²={reg['r2']:.2f}；"
                f"后 1/3 段（n={reg['n_test']}）样本外 R²={oos}（{oos_note}）。"
                f"β* 剔除量纲后比较因子相对重要性；|t|≥2 记显著。</div>")
    # lift（信息差法，默认）
    rows = "".join(
        f"<tr><td>{k['label']}</td><td>{k['hit_pos']:.0f}%（{k['pos_n']} 天）</td>"
        f"<td>{k['hit_neg']:.0f}%</td><td>{k['lift']:+.1f}pp</td><td>{k['n']}</td></tr>"
        for k in (result or []))
    if not rows:
        return ""
    return ("<table class='tbl'><tr><th>关键指标（与次日涨跌）</th><th>顺势组上涨率</th>"
            "<th>逆势组上涨率</th><th>信息差</th><th>样本</th></tr>" + rows + "</table>"
            "<div class='muted' style='margin-top:4px'>信息差 = 顺势组与逆势组次日上涨率之差，"
            "差值越大说明该指标越有规律可循；&lt;5pp 视为弱信号（信息差法）。</div>")


_FLOW_MODEL_CN = {"lift": "信息差法", "spearman": "秩相关法", "ols": "线性回归法（OLS）"}


def _patterns_page() -> str:
    """已验证规律库：系统从台账/回测学到的规律，状态随数据每日刷新（live 项实时复算）。"""
    from icg.experience import _SIGNAL_FNS, validate_price
    from icg.fetch_moneyflow import load_moneyflow
    from icg.flow_forecast import _regime, load_ledger, track_stats
    from icg.market_ctx import gate_state_at, load_market_ctx

    try:
        patterns = json.loads((PKG_ROOT / "data" / "patterns.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        patterns = []
    live: dict[str, str] = {}
    try:
        flows = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")["999806"]["flow"]
        st = track_stats(load_ledger(PKG_ROOT / "data" / "flow_forecast.json")["999806"]["history"])
        live["ledger"] = (f"台账当前：出具 {st['issued']} · 弃权 {st['abstained']} · "
                          f"命中率 {st['hit_pct']}%")
        rg, rate = _regime(flows)
        rgc = {"trend": "趋势态", "revert": "回归态", "mixed": "混沌态"}[rg]
        live["regime"] = (f"当前状态：{rgc}（延续率 {rate:.0%}）" if isinstance(rate, (int, float))
                          else "当前状态：数据积累中")
        fn = _SIGNAL_FNS["turnover_dip"]
        vp = validate_price(flows, fn)
        mctx = load_market_ctx(PKG_ROOT / "data" / "market_ctx.json")
        vg = validate_price(flows, fn,
                            gate_fn=lambda d: (g := gate_state_at(mctx, d, "basket_anchor")) is not None and not g)
        if vp.get("n") and vg.get("n"):
            live["e4"] = (f"实时复核：全样本 {vp['hit_pct']}%/{vp['n']} 次（加权 {vp['avg_fwd_pct']:+.2f}%）· "
                          f"逆风启用 {vg['hit_pct']}%/{vg['n']} 次（加权 {vg['avg_fwd_pct']:+.2f}%）")
        tot = hit = ro_t = ro_h = 0
        for db in ("anchor_store.db", "icg_store.db"):
            f = PKG_ROOT / "data" / db
            if not f.is_file():
                continue
            c = sqlite3.connect(f)
            for (props,) in c.execute(
                    "select properties from objects where object_type_id='BacktestResult'"):
                p = json.loads(props)
                if p.get("is_duplicate"):
                    continue
                tot += 1
                hit += 1 if p.get("hit") else 0
                if p.get("risk_off_day"):
                    ro_t += 1
                    ro_h += 1 if p.get("hit") else 0
            c.close()
        if tot:
            live["backtest"] = (f"实时回测：{hit}/{tot} = {hit / tot * 100:.0f}% · "
                                f"普跌日 {ro_h}/{ro_t} · 非普跌日 {hit - ro_h}/{tot - ro_t}")
    except Exception:
        pass

    cat_meta = [("validated", "已证实", "#1e7e34"), ("structure", "结构性发现", "#154f8b"),
                ("shadow", "影子验证中", "#8a6d00"), ("disproven", "已证伪", "#999")]
    cards = []
    for cat, label, color in cat_meta:
        rows = [p for p in patterns if p.get("category") == cat]
        if not rows:
            continue
        body = ""
        for p in rows:
            live_txt = f"<div class='muted' style='color:{color}'>{live[p['live']]}</div>" \
                if p.get("live") and p["live"] in live else ""
            body += (f"<div class='prod' style='align-items:flex-start'>"
                     f"<div><b>{p['id']} · {html.escape(p['name'])}</b>"
                     f"<div style='font-size:13px;margin:4px 0'>{html.escape(p['statement'])}</div>"
                     f"<div class='muted'>证据：{html.escape(p['evidence'])}"
                     f"（{html.escape(p['source'])} · {p.get('added', '')}）</div>"
                     f"{live_txt}</div></div>")
        cards.append(f"<div class='card'><h3><span class='chip' style='background:{color};color:#fff'>"
                     f"{label}</span>（{len(rows)} 条）</h3>{body}</div>")
    body = (f"<div class='card'><h3>说明</h3><ul class='lines'>"
            f"<li>本页是系统学到的规律的<b>活档案</b>：规律随台账/回测每日复核，"
            f"证实也可能再失效、证伪也可能复活（状态如实呈现）。</li>"
            f"<li>分类口径：已证实（回测/台账达标）· 结构性发现（机制层面的元规律）· "
            f"影子验证中（样本未达标）· 已证伪（验证未达标，留档防复用）。</li>"
            f"<li>编辑方式：data/patterns.json 手动登记；带 live 标记的条目数值实时复算。</li>"
            f"</ul></div>" + "".join(cards))
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>已验证规律库 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>已验证规律库</h1><div class="sub">系统从台账与回测中学到的规律 · 状态随数据每日刷新</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · patterns.json · live 项实时复算</div>
</div></body></html>"""


def _comp_page(anchor_ticker: str) -> str:
    """产业链对照表（COMP）：锚点上下游/同业并排对照——现价/涨跌/PE/换手/主力流向/台账命中率/最新事件。
    角色从 kb 图谱 relations 派生（supplies_to/competes_with/produces 同品类）。"""
    from icg.fetch_moneyflow import load_moneyflow
    from icg.fetch_valuation import load_valuation
    from icg.flow_forecast import load_ledger, track_stats

    kb_dir = PKG_ROOT / "kb_anchor"
    rel_f = kb_dir / "graph" / "relations.json"
    if not rel_f.is_file():
        return _stock_doc("产业链对照表", "", "<div class='card'>无 kb 图谱（无 relations.json）</div>")
    rels = json.loads(rel_f.read_text(encoding="utf-8"))

    # 角色派生：以锚点为中心读四种关系
    anchor_cid = "S" + anchor_ticker
    roles: dict[str, set[str]] = {}
    def _put(cid, role):
        roles.setdefault(cid, set()).add(role)
    for a, b in rels.get("supplies_to", []):
        if b == anchor_cid:
            _put(a, "上游供应商")
        if a == anchor_cid:
            _put(b, "下游客户")
    for a, b in rels.get("competes_with", []):
        if a == anchor_cid:
            _put(b, "竞争对手")
        if b == anchor_cid:
            _put(a, "竞争对手")
    # 同品类（与锚点 produces 同一组件的公司，非显式竞争边）
    anchor_prods = {c for a, c in rels.get("produces", []) if a == anchor_cid}
    for a, c in rels.get("produces", []):
        if a != anchor_cid and c in anchor_prods:
            _put(a, "同品类")
    roles.pop(anchor_cid, None)

    # 公司名表
    comps_f = kb_dir / "graph" / "companies.json"
    comps = {c["company_id"]: c for c in json.loads(comps_f.read_text(encoding="utf-8"))}
    cids = sorted(roles)
    mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
    val = load_valuation(PKG_ROOT / "data" / "valuation.json")
    ledger = load_ledger(PKG_ROOT / "data" / "flow_forecast.json")

    def _row(cid: str, is_anchor: bool) -> str:
        c = comps.get(cid, {})
        name, tk = c.get("name", cid), c.get("ticker", "")
        ent = mf.get(tk, {})
        fl = ent.get("flow", [])
        today = fl[-1] if fl else {}
        sum5 = sum(x["r0_wan"] for x in fl[-5:]) if fl else 0
        pe = val.get(tk, {}).get("pe_ttm")
        st = track_stats(ledger.get(tk, {}).get("history", []))
        hit = f"{st['hit_pct']}%" if st.get("hit_pct") is not None else "—"
        role = "锚点" if is_anchor else "、".join(sorted(roles.get(cid, ["—"])))
        style = " style='background:#eaf1f8'" if is_anchor else ""
        ev = _events_by_company(name, limit=1)
        ev_txt = ""
        if ev:
            d0, ts = next(iter(ev.items()))
            t0, u0 = ts[0]
            ev_txt = (f"{d0[5:]}《{html.escape(t0.split('：', 1)[-1][:20])}》"
                      + (f" <a href='{html.escape(u0)}' target='_blank'>[源]</a>" if u0 else ""))
        return (f"<tr{style}><td><b>{html.escape(name)}</b> <span class='muted'>{tk}</span></td>"
                f"<td>{role}</td>"
                f"<td>{today.get('close', '—')}</td><td>{_pct_span(today.get('pct', 0.0))}</td>"
                f"<td>{f'{pe:.0f}' if isinstance(pe, (int, float)) and pe else '—'}</td>"
                f"<td>{today.get('turnover_pct', '—')}%</td>"
                f"<td>{_flow_span(today.get('r0_wan', 0.0))}</td>"
                f"<td>{_flow_span(sum5)}</td><td>{hit}</td>"
                f"<td style='font-size:12px'>{ev_txt or '—'}</td></tr>")

    rows = _row(anchor_cid, True) + "".join(_row(c, False) for c in cids)
    a_name = comps.get(anchor_cid, {}).get("name", anchor_ticker)
    body = f"""
<div class="card"><h3>说明</h3>
<ul class="lines"><li>以 <b>{html.escape(a_name)}</b> 为锚点的产业链对照（COMP 式）：
上游供应商 / 下游客户 / 竞争对手 / 同品类，角色派生自 kb 图谱 relations 边。</li>
<li>主力净流入口径为新浪日频（万元）；台账命中率为该标的流向预测台账口径；最新事件来自图谱，附巨潮出处。</li></ul></div>
<div class="card"><table class="tbl"><tr><th>公司</th><th>角色</th><th>现价</th><th>涨跌</th>
<th>PE(TTM)</th><th>换手</th><th>主力今日（万）</th><th>主力 5 日（万）</th><th>台账命中率</th><th>最新图谱事件</th></tr>
{rows}</table></div>"""
    return _stock_doc(f"{a_name} · 产业链对照表", a_name, body)


def _health_page() -> str:
    """系统自检页：昨晨跑批健康度（LLM 降级/抓取失败/判重）+ 回测/台账 + 服务存活 + 数据新鲜度。"""
    import re as _re

    def _tail(p: Path, n: int = 250) -> str:
        """读日志最后 n 行（最近一轮跑批窗口）。"""
        if not p.is_file():
            return ""
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])

    logs = {name: _tail(PKG_ROOT / "output" / "logs" / f"{name}.log") for name in ("morning", "anchor")}
    def _cnt(pat: str) -> int:
        return sum(len(_re.findall(pat, t)) for t in logs.values())
    llm_deg = _cnt(r"LLM 抽取失败，降级")
    fetch_fail = _cnt(r"失败（不阻塞）")
    dedupe = _cnt(r"去重：同事件已有记录")
    new_ev = _cnt(r"新入库")
    # 数据新鲜度
    fresh_rows = ""
    stale_badge = '<b style="color:#b71c1c">超 24h 未更新</b>'
    ok_badge = "新鲜"
    alive_badge = '<b style="color:#1e7e34">存活</b>'
    dead_badge = '<b style="color:#b71c1c">离线</b>'
    for label, f in (("资金流向 moneyflow.json", "moneyflow.json"),
                     ("估值 valuation.json", "valuation.json"),
                     ("市场上下文 market_ctx.json", "market_ctx.json"),
                     ("预测台账 flow_forecast.json", "flow_forecast.json")):
        p = PKG_ROOT / "data" / f
        if p.is_file():
            from datetime import datetime as _dt
            mt = _dt.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
            stale = (datetime.now() - _dt.fromtimestamp(p.stat().st_mtime)).days > 1
            fresh_rows += (f"<tr><td>{label}</td><td>{mt}</td>"
                           f"<td>{stale_badge if stale else ok_badge}</td></tr>")
    # 服务存活
    import socket
    svc_rows = ""
    for label, port in (("门户", 8009), ("图谱", 8010), ("查询", 8012), ("审核台", 8013), ("WB-mock", 8020)):
        s = socket.socket()
        s.settimeout(1)
        alive = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        svc_rows += (f"<tr><td>{label} :{port}</td>"
                     f"<td>{alive_badge if alive else dead_badge}</td></tr>")
    # 回测与台账
    bt_rows = ""
    for label, db in (("锚点库", "anchor_store.db"), ("AI 链库", "icg_store.db"), ("自选池库", "pool_store.db")):
        f = PKG_ROOT / "data" / db
        if not f.is_file():
            continue
        c = sqlite3.connect(f)
        rows = c.execute("select json_extract(properties,'$.hit'), count(*) from objects"
                         " where object_type_id='BacktestResult'"
                         " and json_extract(properties,'$.is_duplicate') is null"
                         " group by json_extract(properties,'$.hit')").fetchall()
        c.close()
        h = dict(rows)
        tot = h.get(1, 0) + h.get(0, 0)
        if tot:
            bt_rows += f"<tr><td>{label}</td><td>{h.get(1, 0)}/{tot} = {h.get(1, 0) / tot * 100:.0f}%</td></tr>"
    from icg.flow_forecast import load_ledger, track_stats
    st = track_stats(load_ledger(PKG_ROOT / "data" / "flow_forecast.json").get("999806", {}).get("history", []))
    ledger_line = (f"台账 {st['n']} 条 · 出具 {st['issued']} · 弃权 {st['abstained']} · "
                   f"命中率 {st['hit_pct']}%" if st.get("hit_pct") is not None else "台账尚无已验证记录")
    body = f"""
<div class="card"><h3>昨晨跑批健康（日志口径）</h3>
<table class="tbl">
<tr><th>LLM 抽取降级</th><td>{llm_deg} 次</td><td class="muted">429/超时时走规则抽取兜底，事件不丢</td></tr>
<tr><th>抓取/步骤失败（不阻塞）</th><td>{fetch_fail} 次</td><td class="muted">各步骤带（不阻塞）的失败计数</td></tr>
<tr><th>判重跳过</th><td>{dedupe} 条</td><td class="muted">同事件多渠道重复公告被拦</td></tr>
<tr><th>新事件入库标记</th><td>{new_ev} 处</td><td class="muted">流水线日志口径</td></tr>
</table></div>
<div class="card"><h3>数据新鲜度</h3><table class="tbl"><tr><th>数据</th><th>更新于</th><th>状态</th></tr>{fresh_rows}</table></div>
<div class="card"><h3>服务存活</h3><table class="tbl"><tr><th>服务</th><th>状态</th></tr>{svc_rows}</table></div>
<div class="card"><h3>回测与台账</h3><table class="tbl"><tr><th>库</th><th>累计命中</th></tr>{bt_rows}</table>
<p class="muted" style="margin-top:8px">{ledger_line}</p></div>"""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>系统自检 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>系统自检</h1><div class="sub">跑批健康 · 数据新鲜度 · 服务存活 · 回测台账</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · 每次打开实时计算（读日志尾部与各数据文件 mtime）</div>
</div></body></html>"""


def _desk_page(ticker: str) -> str:
    """单屏工作台（彭博终端形态）：左池列表 / 中个股三维 / 右事件告警，一屏不翻页。"""
    from icg.fetch_moneyflow import flow_indicators, load_moneyflow
    from icg.flow_forecast import load_ledger, track_stats
    from icg.intraday import get_intraday

    mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
    if ticker not in mf:
        ticker = "999806" if "999806" in mf else (sorted(mf)[0] if mf else "")
    entry = mf.get(ticker, {})
    name = entry.get("name", ticker)
    flows = entry.get("flow", [])
    ind = flow_indicators(flows)
    today = ind.get("today", {})
    tech = entry.get("tech", {})

    # 左栏：标的列表（当前高亮，涨跌着色）
    left_rows = ""
    for t in sorted(mf, key=lambda x: (x != "999806", x)):
        e = mf[t]
        fl = e.get("flow", [])
        pct = fl[-1]["pct"] if fl else 0.0
        cls = "up" if pct > 0 else ("down" if pct < 0 else "")
        cur = " style='background:#154f8b;color:#fff'" if t == ticker else ""
        left_rows += (f"<a href='/desk?ticker={t}'><div class='drow'{cur}>"
                      f"<b>{e.get('name', t)}</b> <span class='muted'>{t}</span>"
                      f"<span class='{cls}' style='float:right'>{pct:+.2f}%</span></div></a>")

    # 中栏：实时 + 分时 + 资金 hero + 台账预测 + 近 7 日表
    rt_html = ""
    try:
        codes = [(t, ("sh" if t.startswith("6") else "sz") + t) for t in mf]
        rt = get_intraday(PKG_ROOT, codes, minute_for=ticker).get(ticker, {})
        q = rt.get("quote")
        if q and q.get("price"):
            ts = q.get("time", "")
            ts_fmt = f"{ts[8:10]}:{ts[10:12]}" if len(ts) == 14 else ts
            amt_yi = (q.get("amount_wan") or 0) / 10000
            rt_html = (f"<div class='dcard'><span class='dp'>{q['price']}</span> "
                       f"{_pct_span(q.get('pct') or 0.0)} <span class='muted'>高 {q.get('high')} "
                       f"低 {q.get('low')} · 额 {amt_yi:.1f} 亿 · {ts_fmt} 更新</span></div>"
                       f"{_svg_minute((rt.get('minute') or {}).get('points'), q.get('prev_close'))}")
    except Exception:
        pass
    le = load_ledger(PKG_ROOT / "data" / "flow_forecast.json").get(ticker, {})
    st = track_stats(le.get("history", []))
    pend = le.get("pending") or {}
    rg = pend.get("regime")
    rg_txt = {"trend": "趋势态", "revert": "回归态", "mixed": "混沌态"}.get(rg, "—")
    pend_dir = {1: "偏流入", -1: "偏流出", 0: "弃权"}.get(pend.get("direction"), "—")
    pend_txt = (f"{pend_dir}（得分 {pend.get('score', 0):+.2f} · 大额概率 "
                f"{(pend.get('big') or {}).get('prob', 0) * 100:.0f}%）" if pend else "—")
    hit_txt = (f"{st['hit_pct']}%（出具 {st['issued']} · 弃权 {st['abstained']}）"
               if st.get("hit_pct") is not None else "暂无已验证记录")
    rows7 = "".join(
        f"<tr><td>{f['date'][5:]}</td><td>{_pct_span(f['pct'])}</td>"
        f"<td>{_flow_span(f['r0_wan'])}</td><td>{f.get('turnover_pct', '—')}%</td></tr>"
        for f in flows[-7:])
    mid = f"""
{rt_html}
<div class="dcard"><h4>资金面（日频）</h4>
<div class="flowhero"><span class="num">{_flow_span(today.get('r0_wan', 0.0))}<small style="font-size:12px;color:#999"> 万主力（{today.get('date', '—')[5:]}）</small></span>
<span class="muted">5 日 {ind.get('sum5_wan', 0):+,.0f} 万 · 状态 {rg_txt}</span></div>
<div class="muted" style="margin-top:4px">次日流向预测：{pend_txt} · 台账命中率 {hit_txt}</div></div>
<div class="dcard"><h4>关键指标</h4><div class="muted">
MA5 {tech.get('ma5', '—')} / MA20 {tech.get('ma20', '—')} · 乖离 {tech.get('bias5_pct', '—')}% ·
RSI6 {tech.get('rsi6', '—')} · 量比 {tech.get('vol_ratio', '—')}</div></div>
<div class="dcard"><h4>近 7 日</h4><table class="tbl"><tr><th>日期</th><th>涨跌</th><th>主力（万）</th><th>换手</th></tr>{rows7}</table></div>"""

    # 右栏：告警 + 审核队列 + 事件流
    alerts = _alerts_today()
    al_html = " ".join(f"<a class='btn' href='/output/alerts/{n}' target='_blank'>{_alert_label(n)}</a>"
                       for n in alerts[:6]) or "<span class='muted'>今日无</span>"
    rs = _research_stats()
    waiting = rs.get("WAITING_REVIEW", 0)
    ev_rows = ""
    for d, ts in _events_by_company(name, limit=6).items():
        for t0, u0 in ts:
            ev_rows += (f"<div class='drow'><span class='muted'>{d[5:]}</span> "
                        f"{html.escape(t0.split('：', 1)[-1][:22])}"
                        + (f" <a href='{html.escape(u0)}' target='_blank'>[源]</a>" if u0 else "")
                        + "</div>")
    right = f"""
<div class="dcard"><h4>今日告警</h4>{al_html}</div>
<div class="dcard"><h4>研究审核台</h4><div class="big" style="font-size:22px">{waiting}<small style="font-size:12px;color:#999"> 待审</small></div>
<a class="btn" href="http://127.0.0.1:8013/" target="_blank">打开审核台</a></div>
<div class="dcard"><h4>事件流（{html.escape(name)}）</h4>{ev_rows or '<span class="muted">近期无图谱事件</span>'}</div>"""

    desk_css = """
.deskwrap{display:flex;gap:10px;padding:10px 14px;height:calc(100vh - 86px)}
.dcol{overflow-y:auto}
#dleft{width:190px;flex:none}#dmid{flex:1.5}#dright{width:280px;flex:none}
.drow{padding:6px 8px;border-bottom:1px solid #eef1f6;font-size:12px;color:#222}
.drow:hover{background:#f0f4f9}
#dleft a{text-decoration:none}
.dcard{background:#fff;border:1px solid #e3e8ef;border-radius:8px;padding:10px 12px;margin-bottom:10px}
.dcard h4{margin:0 0 6px;font-size:12px;color:#154f8b}
.dp{font-size:24px;font-weight:700}
"""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(name)} · 工作台 · KG-Ledger</title><style>{_CSS}{desk_css}</style></head><body>
<div class="topbar" style="padding:10px 0 8px"><div class="wrap row">
  <div><h1 style="font-size:15px">{html.escape(name)}（{ticker}）· 单屏工作台</h1></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 门户</a> · <a href="/stock?ticker={ticker}" style="color:#dce8f5">完整分析页</a></div>
</div></div>
<div class="deskwrap"><div class="dcol" id="dleft">{left_rows}</div>
<div class="dcol" id="dmid">{mid}</div>
<div class="dcol" id="dright">{right}</div></div></body></html>"""


def _pool_page(msg: str = "") -> str:
    """自选股票池管理页：列表（含数据状态）+ 添加表单 + 删除。添加即自动回填。"""
    from icg.fetch_moneyflow import load_moneyflow
    from icg.flow_forecast import load_ledger, track_stats
    from icg.user_pool import load_pool

    mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
    ledger = load_ledger(PKG_ROOT / "data" / "flow_forecast.json")
    cov = _graph_coverage()
    rows = []
    for p in load_pool():
        tk = p["ticker"]
        days = len(mf.get(tk, {}).get("flow", []))
        st = track_stats(ledger.get(tk, {}).get("history", []))
        hit = f"{st['hit_pct']}%（出具 {st['issued']}）" if st["hit_pct"] is not None else "尚无已验证记录"
        g = cov.get(tk)
        graph_cell = (f"<a href='http://127.0.0.1:8010/?store={g[0]}&focus={g[1]}' target='_blank'>已建图谱</a>"
                      if g else "未建（点上方「建图谱」）")
        rows.append(
            f"<tr><td><b>{html.escape(p['name'])}</b> <span class='muted'>{tk}</span></td>"
            f"<td>{p.get('exch', '')}</td><td>{p.get('added', '')}</td>"
            f"<td>{days} 天</td><td>{hit}</td><td>{graph_cell}</td>"
            f"<td><a class='btn' href='/stock?ticker={tk}' target='_blank'>分析页</a></td>"
            f"<td><form method='post' action='/pool/remove' style='margin:0'>"
            f"<input type='hidden' name='ticker' value='{tk}'>"
            f"<button class='btn ghost' type='submit' "
            f"onclick=\"return confirm('移出 {html.escape(p['name'])}？历史数据保留')\">移出</button>"
            f"</form></td></tr>")
    table = ("<table class='tbl'><tr><th>标的</th><th>交易所</th><th>入池日</th>"
             "<th>流向数据</th><th>预测台账命中率</th><th>事件图谱</th><th></th><th></th></tr>"
             + "".join(rows) + "</table>") if rows else \
        "<p class='muted'>池为空——添加第一只自选标的试试。</p>"
    msg_html = f"<div class='notice'>{html.escape(msg)}</div>" if msg else ""
    # 自定义告警线管理块
    from icg.alert_rules import load_rules as _load_alerts, metric_label as _mlabel
    arules = _load_alerts()
    arows = "".join(
        f"<tr><td>{r['id']}</td><td>{r['ticker']}</td><td>{_mlabel(r['metric'])}</td>"
        f"<td>{'≥' if r['op'] == '>=' else '≤'} {r['value']}</td>"
        f"<td class='muted'>{html.escape(r.get('note', ''))}</td><td>{r.get('added', '')}</td>"
        f"<td><form method='post' action='/pool/alert_remove' style='margin:0'>"
        f"<input type='hidden' name='id' value='{r['id']}'>"
        f"<button class='btn ghost' type='submit'>删除</button></form></td></tr>"
        for r in arules)
    alert_block = f"""
<div class="card"><h3>自定义告警线（{len(arules)} 条）· 晨跑按最新快照判定，命中入告警区</h3>
{('<table class="tbl"><tr><th>ID</th><th>代码</th><th>指标</th><th>阈值</th><th>备注</th><th>添加</th><th></th></tr>' + arows + '</table>') if arules else '<p class="muted">暂无——加第一条试试。</p>'}
<form method="post" action="/pool/alert_add" style="margin-top:8px">
<input class="inp" name="ticker" placeholder="代码 如 999806" maxlength="6" required>
<select name="metric" class="inp" style="width:150px">
<option value="r0_wan">主力净流入（万）</option><option value="close">现价</option>
<option value="pct">涨跌幅%</option><option value="turnover_pct">换手率%</option>
<option value="amount_yi">成交额（亿）</option></select>
<select name="op" class="inp" style="width:56px"><option value=">=">≥</option><option value="<=">≤</option></select>
<input class="inp" name="value" placeholder="阈值" required style="width:90px">
<input class="inp wide" name="note" placeholder="备注（可选）" style="margin-top:6px">
<br><button class="btn" type="submit">添加告警线</button></form></div>"""
    body = f"""
{msg_html}
<div class="card"><h3>添加自选标的（沪深 A 股）</h3>
<form method="post" action="/pool/add">
<input class="inp" name="ticker" placeholder="代码，如 000725" maxlength="6" required>
<input class="inp" name="name" placeholder="名称，如 京东方A" style="width:140px" required>
<input class="inp wide" name="note" placeholder="备注（可选）" style="margin-top:6px">
<br><button class="btn" type="submit">添加并回填数据</button>
</form>
<div class="muted" style="margin-top:6px">添加后系统自动执行：新浪流向 300 天回填 + 腾讯估值快照 +
预测台账前推重放（约 5–10 秒）；技术面指标与每日跟踪自次日晨跑接管。
<b>事件图谱（Phase 2）</b>：公告抓取 → 事件入库 → 传导判断 → 回测，
晨跑自动增量续跑；也可点下方按钮立即后台建库。</div></div>
{alert_block}
<div class="card"><h3>池中标的（{len(rows)}）
<form method="post" action="/pool/build" style="display:inline;margin-left:10px">
<button class="btn" type="submit">立即建图谱（后台运行）</button></form></h3>{table}</div>"""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>自选股票池 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>自选股票池</h1><div class="sub">添加标的 · 自动回填 · 每日晨跑接管</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · user_pool · 注册表 industry_chain/data/user_pool.json</div>
</div></body></html>"""


def _rules_page() -> str:
    """规则全景页：全系统生效规则一页可查（只读索引，各归其源）。"""
    from icg.rule_registry import collect_rules

    total = 0
    sections = []
    for cat, rules in collect_rules():
        total += len(rules)
        rows = "".join(
            f"<tr><td style='white-space:nowrap'><b>{html.escape(r['id'])}</b></td>"
            f"<td>{html.escape(r['name'])}</td>"
            f"<td><span class='chip' style='background:#eaf1f8;color:#154f8b'>"
            f"{html.escape(r['status'])}</span></td>"
            f"<td class='muted' style='white-space:nowrap'>{html.escape(r['source'])}</td>"
            f"<td class='muted'>{html.escape(r['note'])}</td></tr>"
            for r in rules)
        sections.append(
            f"<div class='card'><h3>{html.escape(cat)}（{len(rules)} 条）</h3>"
            f"<table class='tbl'><tr><th>ID</th><th>规则</th><th>状态</th><th>源</th><th>说明</th></tr>"
            f"{rows}</table></div>")
    body = (f"<div class='card'><h3>说明</h3><ul class='lines'>"
            f"<li>本页为只读索引：全系统六类共 {total} 条生效/在册规则，各归其源——"
            f"修改规则请改对应源文件（页内「源」列）。</li>"
            f"<li>数据化规则（kb_anchor/rules.json、experience_rules.json、model_config.json）"
            f"可评审、可 diff；代码内规则（rules.py、alerts.py、flow_forecast.py）走代码评审。</li>"
            f"<li>状态机说明：经验规则的「影子验证中/已晋升/已淘汰」由台账命中率驱动，"
            f"晋升与淘汰标准见 /stock 页「经验规则库」区。</li></ul></div>"
            + "".join(sections))
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>规则全景 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>规则全景</h1><div class="sub">全系统生效规则 · 一页可查 · 各归其源</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · rule_registry · 每次请求实时聚合，无需重启</div>
</div></body></html>"""


def _stock_page(ticker: str) -> str:
    """股价分析工作台：资金面（最高优先级）> 技术面 > 基本面。

    只读 moneyflow.json / valuation.json / anchor_store.db，渲染不联网；
    资金流向为新浪交易所口径，技术指标为简单移动平均口径，不构成投资建议。
    """
    from icg.fetch_moneyflow import (flow_indicators, flow_patterns, flow_regime_change,
                                     load_moneyflow, regime_verdicts)
    from icg.fetch_valuation import load_valuation, valuation_reasoning

    mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
    if ticker not in mf:
        ticker = "999806" if "999806" in mf else (sorted(mf)[0] if mf else "")
    if not ticker:
        body = ("<div class='card'><h3>数据未就绪</h3><p class='muted'>"
                "moneyflow.json 尚未生成——每日晨跑自动刷新，或手动执行 run_anchor.py。</p></div>")
        return _stock_doc("股价分析", "", body)

    entry = mf[ticker]
    name = entry.get("name", ticker)
    flows = entry.get("flow", [])
    tech = entry.get("tech", {})
    ind = flow_indicators(flows)
    today = ind.get("today", {})
    v = load_valuation(PKG_ROOT / "data" / "valuation.json").get(ticker, {})
    covered = ticker in _graph_coverage()  # 是否已建事件图谱（决定归因/大股东/基本面事件的可用性）

    # 选择器（锚点池全部标的）
    sel = "".join(
        f"<a href='/stock?ticker={t}' class='{'cur' if t == ticker else ''}'>{mf[t].get('name', t)}</a>"
        for t in sorted(mf, key=lambda x: (x != "999806", x)))
    selector = f"<div class='sel'>标的：{sel}<span class='muted'>（数据 {ind.get('n_days', 0)} 个交易日）</span></div>"

    # ── 资金面（最高优先级）─────────────────────────────
    r0 = today.get("r0_wan", 0.0)
    flow_lines = []
    streak = ind.get("streak")
    if streak and abs(streak) >= 2:
        flow_lines.append(f"连续 {abs(streak)} 日主力净{'流入' if streak > 0 else '流出'}")
    if ind.get("sum3_wan") is not None:
        flow_lines.append(f"主力净流入：3 日累计 {ind['sum3_wan']:+,.0f} 万 · 5 日累计 {ind['sum5_wan']:+,.0f} 万")
    if ind.get("r0_ratio5_pct") is not None:
        r5 = ind["r0_ratio5_pct"]
        band = "强势流入带（>2%）" if r5 > 2 else ("持续派发带（<-2%）" if r5 < -2 else "均衡带（±2% 内）")
        flow_lines.append(f"近 5 日主力流入率 {r5}%（占成交额），处{band}")
    if ind.get("divergence"):
        flow_lines.append(ind["divergence"])
    flow_ul = "<ul class='lines'>" + "".join(f"<li>{x}</li>" for x in flow_lines) + "</ul>"

    # 归因：近 10 日 |主力净流入| 最大的一天 ↔ 图谱同日及前后一日事件
    # （定期报告常在前一晚披露、次日才入交易日口径，±1 天窗口才接得上因果）
    attribute = ""
    if flows:
        big = max(flows[-10:], key=lambda f: abs(f["r0_wan"]))
        from datetime import datetime as _dt
        from datetime import timedelta as _td
        bd = _dt.strptime(big["date"], "%Y-%m-%d")
        win = [(bd + _td(days=k)).strftime("%Y-%m-%d") for k in (-1, 0, 1)]
        same = _events_by_company(name, dates=win, limit=3) if covered else {}
        if same:
            ev = "；".join(
                f"{d[5:]}《{html.escape(ts[0][0].split('：', 1)[-1][:24])}》"
                + (f"<a href='{html.escape(ts[0][1])}' target='_blank'>[出处]</a>" if ts[0][1] else "")
                for d, ts in same.items())
            attribute = (f"<li>归因：{big['date']} 主力净流入 {big['r0_wan']:+,.0f} 万（区间最大），"
                         f"当日及前后一日图谱事件：{ev}</li>")
        elif covered:
            attribute = (f"<li>归因：{big['date']} 主力净流入 {big['r0_wan']:+,.0f} 万（区间最大），"
                         f"当日图谱无重大公告记录（或为板块/情绪驱动）</li>")
        else:
            attribute = (f"<li>归因：{big['date']} 主力净流入 {big['r0_wan']:+,.0f} 万（区间最大）；"
                         f"该标的未建事件图谱（自选池 Phase 1），事件归因不可用</li>")
        flow_ul = flow_ul.replace("</ul>", attribute + "</ul>")

    # ── 历史资金规律（统计口径，随每日积累增长） ──────────────
    pat = flow_patterns(flows)
    pat_lines = []
    if pat.get("n", 0) >= 5:
        pat_lines.append(
            f"历史画像（{pat['n']} 日）：主力净流入均值 {pat['mean_wan']:+,.0f} 万 / 中位 {pat['median_wan']:+,.0f} 万，"
            f"净流入日占 {pat['inflow_day_pct']}%，单日 |主力净流入|≥2000 万共 {pat['big_days']} 天")
        pct_note = ("（罕见放量流入）" if pat["today_pctile"] >= 80
                    else ("（罕见流出）" if pat["today_pctile"] <= 20 else ""))
        pat_lines.append(f"今日位置：主力净流入超过历史 {pat['today_pctile']:.0f}% 的交易日{pct_note}")
        pat_lines.append(f"连续纪录：最长连续流入 {pat['max_in']} 天 / 最长连续流出 {pat['max_out']} 天")
        if pat.get("delta5_wan") is not None:
            d5 = pat["delta5_wan"]
            pat_lines.append(f"边际变化：近 5 日主力日均净流入较前 5 日{'改善' if d5 > 0 else '恶化'} "
                             f"{abs(d5):+,.0f} 万/日")
    ki_model = pat.get("key_indicators_model", "lift")
    reg = pat.get("regression") if ki_model == "ols" else None
    ki_table = _ki_block(ki_model, reg if ki_model == "ols" else pat.get("key_indicators", []))
    for m, res in (pat.get("extra_models") or {}).items():  # 混搭：对照模型并排
        block = _ki_block(m, res)
        if block:
            ki_table += (f"<h3 style='margin:10px 0 6px;font-size:13px;color:#666'>"
                         f"对照模型 · {_FLOW_MODEL_CN.get(m, m)}</h3>" + block)
    if ki_table:
        ki_table += ("<div class='muted' style='margin-top:4px'>评估模型可在 /models 页"
                     "多选混搭，主模型为选项中排位最前者。统计口径，非预测依据。<br>"
                     "复核声明（300 天横截面复核，2026-11-30）：主力单日流向与后续 1–10 日涨跌"
                     "无统计相关（|r|≤0.03，33 只标的同口径验证）——请勿按当日流向解读后续涨跌；"
                     "有弱显著关系的是换手率（高换手日 T+5 显著跑输低换手日，t=-2.3，影子验证中）。</div>")
    pattern_block = ("<h3 style='margin-top:14px'>历史资金规律（统计口径）</h3>"
                     "<ul class='lines'>" + "".join(f"<li>{x}</li>" for x in pat_lines)
                     + "</ul>" + ki_table) if pat_lines else ""

    # ── 图表区（内联 SVG，零外部依赖）：主力净流入柱 + 成交额柱/均额线 ──
    charts_block = (f"<div class='grid' style='margin:12px 0 0'>"
                    f"<div>{_svg_flow(flows)}</div><div>{_svg_amount(flows)}</div></div>")

    # ── 规律变化（前后半段对照 + 判读结论） ──
    rc = flow_regime_change(flows)
    regime_block = ""
    if "first" in rc:
        f_, s_ = rc["first"], rc["second"]

        def _fmt_hits(h):
            if h.get("hit_pos") is None:
                return "—"
            neg = f"{h['hit_neg']:.0f}%（{h['n_neg']}）" if h.get("hit_neg") is not None else "—"
            return f"{h['hit_pos']:.0f}%（{h['n_pos']}） / {neg}"

        verdicts = regime_verdicts(rc)
        ki = pat.get("key_indicators", [])
        if ki_model == "ols":
            if reg and reg["features"]:
                top = reg["features"][0]
                verdicts.append(f"回归结论：{top['label']} 标准化系数最大（β*={top['beta_star']:+.2f}，"
                                f"t={top['t']}）；样本内 R²={reg['r2']:.2f}"
                                + (f" / 样本外 R²={reg['oos_r2']:.2f}" if reg["oos_r2"] is not None else ""))
        elif ki:
            top = ki[0]
            if ki_model == "spearman":
                verdicts.append(f"关键指标结论：{top['label']} 相关性最强（Spearman ρ={top['rho']:+.2f}，"
                                f"样本 {top['n']}）；量能类（成交额/换手率）规律稳定，优先于流向符号")
            else:
                verdicts.append(f"关键指标结论：{top['label']} 信息差最强（{top['lift']:+.1f}pp，"
                                f"样本 {top['n']}）；量能类（成交额/换手率）规律稳定，优先于流向符号")
        regime_block = (
            "<h3 style='margin-top:14px'>主力资金规律变化（前后半段对照）</h3>"
            "<table class='tbl'><tr><th>窗口</th><th>净流入日占比</th><th>日均主力净流入</th>"
            "<th>日均成交额</th><th>流入日/流出日 次日上涨率</th></tr>"
            f"<tr><td>前半段（{f_['days']} 天）</td><td>{f_['inflow_pct']:.0f}%</td>"
            f"<td>{f_['mean_wan']:+,.0f} 万</td><td>{f_.get('mean_amount_yi') or '—'} 亿</td>"
            f"<td>{_fmt_hits(f_)}</td></tr>"
            f"<tr><td>后半段（{s_['days']} 天）</td><td>{s_['inflow_pct']:.0f}%</td>"
            f"<td>{s_['mean_wan']:+,.0f} 万</td><td>{s_.get('mean_amount_yi') or '—'} 亿</td>"
            f"<td>{_fmt_hits(s_)}</td></tr></table>"
            "<ul class='lines'>" + "".join(f"<li>{x}</li>" for x in verdicts) + "</ul>")

    # ── 资金流向预测（自学习跟踪：每日出具次日流向方向 → 次日收盘验证 → 胜率台账） ──
    from icg.flow_forecast import _all_signals, load_ledger, track_stats
    fc_ent = load_ledger(PKG_ROOT / "data" / "flow_forecast.json").get(ticker, {})
    fc_block = ""
    if fc_ent:
        pend, hist_fc = fc_ent.get("pending"), fc_ent.get("history", [])
        st = track_stats(hist_fc)
        if pend:
            dtxt = ("偏流入" if pend["direction"] > 0 else
                    ("偏流出" if pend["direction"] < 0 else "弃权（得分不足弃权线，不出具）"))
            _rg = {"trend": "趋势态", "revert": "回归态", "mixed": "混沌态"}.get(
                pend.get("regime"), "混沌态")
            _rate = pend.get("regime_rate")
            regime_txt = (f" · 当前状态：<b>{_rg}</b>（延续率 {_rate:.0%}）"
                          if isinstance(_rate, (int, float)) else "")
            vote_rows = "".join(
                f"<tr><td>{lb}</td><td>{'流入' if pend['votes'].get(k) == 1 else ('流出' if pend['votes'].get(k) == -1 else '弃权')}</td>"
                f"<td>{pend['weights'].get(k, 0):.2f}</td></tr>"
                for k, lb, _ in _all_signals())  # 含经验库已晋升信号
            pend_html = (f"<div class='flowhero'><span class='num'>{dtxt}</span>"
                         f"<span class='muted'>综合得分 {pend['score']:+.2f} · 出具于 {pend['date']}，"
                         f"次日收盘验证{regime_txt}</span></div>"
                         "<table class='tbl'><tr><th>信号</th><th>投票</th><th>当前权重</th></tr>"
                         + vote_rows + "</table>")
            big = pend.get("big") or {}
            if big.get("prob") is not None:
                act = [c for c in big.get("conds", []) if c.get("active") and c.get("n")]
                cond_txt = "；".join(f"{c['label']}（历史 {c['freq']}%/{c['n']} 天）"
                                    for c in act) or "无激活条件，取基准频率"
                pend_html += (f"<div style='margin-top:8px'>次日大资金净流入（≥{big['big_wan']:.0f} 万）概率："
                              f"<b style='font-size:20px;color:#b71c1c'>{big['prob'] * 100:.0f}%</b>"
                              f" <span class='muted'>基准 {big['base'] * 100:.0f}% · 样本 {big['n']} 天 · "
                              f"{cond_txt}</span></div>"
                              f"<div style='margin-top:6px'>"
                              f"{_svg_bigprob_conds(big.get('conds', []), big['base'])}</div>")
        else:
            pend_html = "<div class='muted'>今日预测待晨跑出具。</div>"
        stat_line = (f"台账 {st['n']} 条：出具 {st['issued']} · 弃权 {st['abstained']}"
                     + (f" · 已验证命中率 <b>{st['hit_pct']}%</b>" if st["hit_pct"] is not None
                        else " · 尚无已验证记录"))
        big_st = st.get("big")
        big_table = ""
        if big_st:
            stat_line += (f"；大额净流入（≥阈值）实际发生率 {big_st['occ_pct']}%，"
                          f"概率校准 Brier {big_st['brier']}（0 为完美，0.25 为瞎猜）")
            bucket_rows = "".join(
                f"<tr><td>{b}</td><td>{v['avg_p']}%</td><td>{v['occ_pct']}%</td><td>{v['n']}</td></tr>"
                for b, v in big_st["buckets"].items())
            big_table = ("<table class='tbl'><tr><th>大额概率预测桶</th><th>平均预测概率</th>"
                         "<th>实际发生率</th><th>天数</th></tr>" + bucket_rows + "</table>")
        sig_rows = "".join(
            f"<tr><td>{v['label']}</td><td>{v['hit_pct']:.0f}%</td><td>{v['n']}</td></tr>"
            for v in st["signals"].values())
        sig_table = ("<table class='tbl'><tr><th>信号</th><th>历史命中率</th><th>投票次数</th></tr>"
                     + sig_rows + "</table>") if sig_rows else ""
        def _hit_mark(h):
            return "✓" if h.get("hit") is True else ("✗" if h.get("hit") is False else "—")
        rec_rows = "".join(
            f"<tr><td>{h['date']}</td>"
            f"<td>{'流入' if h['direction'] > 0 else ('流出' if h['direction'] < 0 else '弃权')}</td>"
            f"<td>{(str(round(h['big']['prob'] * 100)) + '%') if h.get('big') and h['big'].get('prob') is not None else '—'}</td>"
            f"<td>{h.get('target_date', '')}</td><td>{h['actual']:+,.0f}</td>"
            f"<td>{'是' if h.get('big_actual') else ('否' if h.get('big_actual') is False else '—')}</td>"
            f"<td>{_hit_mark(h)}</td></tr>"
            for h in reversed(hist_fc[-10:]))
        rec_table = ("<table class='tbl'><tr><th>出具日</th><th>预测</th><th>大额概率</th><th>验证日</th>"
                     "<th>实际净流入（万）</th><th>大额</th><th>命中</th></tr>" + rec_rows + "</table>") if rec_rows else ""
        fc_charts = ""
        _c1 = _svg_bigprob_track(hist_fc)
        _c2 = _svg_bigprob_calibration(big_st["buckets"]) if big_st else ""
        if _c1 or _c2:
            fc_charts = f"<div class='grid' style='margin:10px 0 0'><div>{_c1}</div><div>{_c2}</div></div>"
        rules_block = ""
        if st.get("rules"):
            badge = {"shadow": ("影子验证中", "#8a6d00"), "active": ("已晋升主投票池", "#1e7e34"),
                     "retired": ("已淘汰", "#999")}
            from icg.experience import validate_price as _vp, _SIGNAL_FNS as _SF
            rows = ""
            for r in st["rules"]:
                # 价格口径规则（target=price5）：不进流向台账，用价格前推验证实时计算
                if r.get("target") == "price5":
                    fn = _SF.get(r["signal"])
                    vp = _vp(flows, fn) if fn else {}
                    hp = f"{vp['hit_pct']}%（{vp['n']} 次·方向加权 {vp['avg_fwd_pct']:+.2f}%）" \
                        if vp.get("n") else "样本不足"
                    gated_txt = ""
                    if r.get("gate") == "headwind_only" and fn:
                        # 冷市规则：仅大盘/行业非顺风日启用；展示加门后的独立验证
                        from icg.anchor_data import ANCHOR_COMPANIES as _AC
                        from icg.market_ctx import load_market_ctx as _lmc, gate_state_at as _gsa
                        _ctx = _lmc(PKG_ROOT / "data" / "market_ctx.json")
                        _bk = ("basket_anchor" if ticker in
                               {t for _, _, t, _, _, l in _AC if l} else "basket_icg")
                        vg = _vp(flows, fn,
                                 gate_fn=lambda d: (g := _gsa(_ctx, d, _bk)) is not None and not g)
                        gated_txt = (f" → 逆风日启用 {vg['hit_pct']}%（{vg['n']} 次·"
                                     f"{vg['avg_fwd_pct']:+.2f}%）") if vg.get("n") else " → 逆风样本不足"
                    rows += (
                        f"<tr><td>{r['id']} {html.escape(r['name'])}"
                        + (f" <a href='{html.escape(r['url'])}' target='_blank'>[来源]</a>" if r["url"] else "")
                        + f"</td><td class='muted'>{html.escape(r['hypothesis'][:38])}</td>"
                        f"<td><span class='chip' style='background:{badge.get(r['status'], ('?', '#999'))[1]};"
                        f"color:#fff'>{badge.get(r['status'], (r['status'],))[0]}</span></td>"
                        f"<td>{hp}{gated_txt} <span class='muted'>（价格 T+5 口径）</span></td><td>—</td></tr>")
                    continue
                rows += (
                    f"<tr><td>{r['id']} {html.escape(r['name'])}"
                    + (f" <a href='{html.escape(r['url'])}' target='_blank'>[来源]</a>" if r["url"] else "")
                    + f"</td><td class='muted'>{html.escape(r['hypothesis'][:38])}</td>"
                    f"<td><span class='chip' style='background:{badge.get(r['status'], ('?', '#999'))[1]};"
                    f"color:#fff'>{badge.get(r['status'], (r['status'],))[0]}</span>"
                    + (" <b style='color:#1e7e34'>达标可晋升</b>" if r["promotable"] else "")
                    + f"</td><td>{(str(r['hit_pct']) + '%') if r['hit_pct'] is not None else '—'}"
                    f"</td><td>{r['n']}</td></tr>")
            rules_block = ("<h3 style='margin-top:14px'>经验规则库（来源可溯 · 影子验证，不影响主预测）</h3>"
                           "<table class='tbl'><tr><th>规则</th><th>假设</th><th>状态</th>"
                           "<th>影子命中率</th><th>样本</th></tr>" + rows + "</table>"
                           "<div class='muted' style='margin-top:4px'>晋升标准：样本≥10 且影子命中率≥55%——"
                           "达标后把 data/experience_rules.json 中该规则 status 改为 active 即并入主投票池；"
                           "持续低于 50% 改 retired 淘汰留档。</div>")

        fc_block = ("<h3 style='margin-top:14px'>资金流向预测（自学习跟踪 · 预测流向本身，非股价）</h3>"
                    + pend_html + f"<ul class='lines'><li>{stat_line}</li></ul>"
                    + fc_charts + big_table + sig_table + rules_block + rec_table)

    # ── 大股东资金动向（图谱真实事件台账 + 持股结构 + 联动分析） ──
    from icg.fetch_valuation import holder_flow_summary
    actions = _holder_actions(name) if covered else []
    dir_color = {"偏多": "#d32f2f", "偏空": "#1e7e34", "中性": "#888"}
    struct = ""
    if v.get("top_name"):
        parts = [f"控股股东 {html.escape(str(v['top_name']))} 持股 {v.get('top_pct')}%"]
        if v.get("top_pledge_pct") is not None:
            parts.append(f"其中已质押 {v['top_pledge_pct']}%")
        if v.get("hkcc_pct") is not None:
            parts.append(f"北向（香港中央结算）持股 {v['hkcc_pct']}%")
        struct = f"<li>持股结构：{'，'.join(parts)}（{v.get('top_holder_date', '')} 定期报告）</li>"
    act_rows = "".join(
        f"<li>{d} <span class='chip' style='background:{dir_color[di]};color:#fff'>{cat}·{di}</span>"
        f"《{html.escape(t.split('：', 1)[-1][:26])}》"
        + (f" <a href='{html.escape(url)}' target='_blank'>[出处]</a>" if url else "")
        + "</li>"
        for d, cat, di, t, url in actions[:6])
    sum_lines = (holder_flow_summary([(d, c, di) for d, c, di, _, _ in actions],
                                     ind.get("r0_ratio5_pct"))
                 if covered else
                 ["该标的未建事件图谱（自选池 Phase 1 仅资金面/估值/流向预测），大股东动向暂不可用"])
    holder_block = (f"<h3 style='margin-top:14px'>大股东资金动向（近 90 天）</h3>"
                    f"<ul class='lines'>{struct}{act_rows}</ul>"
                    f"<ul class='lines'>" + "".join(f"<li>{x}</li>" for x in sum_lines) + "</ul>")

    # ── 盘中实时（唯一渲染时联网的例外层：腾讯行情 TTL 缓存，失败回退旧缓存） ──
    rt_block = ""
    try:
        from icg.intraday import get_intraday
        codes = [(t, ("sh" if t.startswith("6") else "sz") + t) for t in mf]  # A 股前缀判交易所
        rt = get_intraday(PKG_ROOT, codes, minute_for=ticker).get(ticker, {})
        q, stale = rt.get("quote"), rt.get("stale")
        if q and q.get("price"):
            ts = q.get("time", "")
            ts_fmt = f"{ts[8:10]}:{ts[10:12]}:{ts[12:14]}" if len(ts) == 14 else ts
            amt_yi = (q.get("amount_wan") or 0) / 10000
            stale_note = " · <b style='color:#b71c1c'>缓存回退（接口暂不可达）</b>" if stale else ""
            rt_block = (
                f"<div style='border:1px solid #e3e8ef;border-radius:8px;padding:10px 12px;"
                f"margin-bottom:10px;background:#fbfcfe'>"
                f"<b>盘中实时</b><span class='muted'>（腾讯行情 {ts_fmt} 更新 · 约 1 分钟缓存{stale_note}）</span>："
                f"现价 <b style='font-size:18px'>{q['price']}</b> {_pct_span(q.get('pct') or 0.0)} · "
                f"高 {q.get('high')} / 低 {q.get('low')} · 成交额约 {amt_yi:.1f} 亿 · 换手 {q.get('turnover_pct')}%"
                f"<div style='margin-top:6px'>{_svg_minute((rt.get('minute') or {}).get('points'), q.get('prev_close'))}</div>"
                f"<div class='muted'>主力资金流为日频数据（新浪晚间更新，次日晨跑入库）——"
                f"盘中主力动向以分时量价近似观察，本层不提供盘中主力拆分口径。</div></div>")
    except Exception:
        rt_block = ""  # 实时层失败不拖垮页面（以下日频快照照常）

    rows7 = "".join(
        f"<tr><td>{f['date']}</td><td>{_pct_span(f['pct'])}</td><td>{f['turnover_pct']}%</td>"
        f"<td>{_flow_span(f['r0_wan'])}</td><td>{_flow_span(f['net_wan'])}</td>"
        f"<td>{f['amount_yi'] if f['amount_yi'] is not None else '—'}</td></tr>"
        for f in flows[-7:])
    flow_card = f"""
<div class="section flow">资金面 · 最高优先级（新浪逐日资金流向）</div>
<div class="card">
  {rt_block}
  <div class="flowhero">
    <span class="num">{_flow_span(r0)}<small style="font-size:13px;color:#999"> 万 · 主力净流入（{today.get('date', '—')}）</small></span>
    <span>收盘 {today.get('close', '—')} · {_pct_span(today.get('pct', 0.0))} · 换手 {today.get('turnover_pct', '—')}%</span>
    <span class="muted">全口径净流入 {_flow_span(today.get('net_wan', 0.0))} 万 · 成交额约 {today.get('amount_yi') or '—'} 亿</span>
  </div>
  {flow_ul}
  {charts_block}
  {pattern_block}
  {regime_block}
  {fc_block}
  {holder_block}
  <table class="tbl"><tr><th>日期</th><th>涨跌幅</th><th>换手率</th><th>主力净流入（万）</th><th>全口径（万）</th><th>成交额（亿）</th></tr>
  {rows7}</table>
</div>"""

    # ── 技术面 ─────────────────────────────────
    def ma_line(key, label):
        v = tech.get(key)
        if not v:
            return ""
        state = "站上" if tech.get("close", 0) >= v else "跌破"
        cls = "up" if state == "站上" else "down"
        return f"<span class='chip' style='background:#f0f4f9'>MA{label} {v}（{state}）</span>"
    ma_chips = ma_line("ma5", "5") + ma_line("ma10", "10") + ma_line("ma20", "20")
    tech_lines = []
    if tech.get("bias5_pct") is not None:
        b = tech["bias5_pct"]
        note = "，短线乖离偏大，存在回踩需求" if abs(b) >= 5 else ""
        tech_lines.append(f"现价较 MA5 乖离 {b:+.1f}%{note}")
    if tech.get("rsi6") is not None:
        r = tech["rsi6"]
        note = "超买区（>80），追高谨慎" if r > 80 else ("超卖区（<20），关注反抽" if r < 20 else "中性区间")
        tech_lines.append(f"RSI6 = {r}，处{note}")
    if tech.get("vol_ratio") is not None:
        vr = tech["vol_ratio"]
        note = "放量（5 日均量 > 20 日均量 20%）" if vr > 1.2 else ("缩量（<0.8）" if vr < 0.8 else "量能平稳")
        tech_lines.append(f"量能：5 日均量 {tech.get('vol_ma5_wan')} 万股 / 20 日均量 {tech.get('vol_ma20_wan')} 万股"
                          f"（量比 {vr}），{note}")
    if tech.get("low20") and tech.get("high20"):
        tech_lines.append(f"关键价位：支撑 {tech['low20']}（近 20 日最低）· 压力 {tech['high20']}（近 20 日最高）"
                          f"· MA20 {tech.get('ma20')}")
    tech_card = f"""
<div class="section">技术面（腾讯前复权日K，截至 {tech.get('asof', '—')}）</div>
<div class="card"><h3>现价 {tech.get('close', '—')} 与均线</h3>
  <div style="margin-bottom:8px">{_svg_price(flows)}</div>
  <div>{ma_chips}</div>
  <ul class='lines'>{"".join(f"<li>{x}</li>" for x in tech_lines)}</ul>
</div>"""

    # ── 基本面 ─────────────────────────────────
    fund_lines = []
    from icg.market_ctx import gate_state as _gate, load_market_ctx as _lmctx
    _g = _gate(_lmctx(PKG_ROOT / "data" / "market_ctx.json"))
    if _g.get("ok"):
        _tw = "顺风（大盘与行业均强）" if _g["tailwind"] else "非顺风（大盘或行业偏弱）"
        fund_lines.append(
            f"大盘与行业：创业板指 5 日 {_g.get('chinext_mom5', 0):+.2f}%，"
            f"{'站上' if _g.get('chinext_above_ma20') else '跌破'} MA20；"
            f"材料链篮子 5 日 {_g.get('basket_anchor_sum5', 0):+.2f}% · "
            f"算力链篮子 5 日 {_g.get('basket_icg_sum5', 0):+.2f}%（{_g.get('basket_icg_date', '')}）"
            f"——当前判为<b>{_tw}</b>，冷市规则（如 E4 换手沉淀反转）"
            f"{'暂歇' if _g['tailwind'] else '生效'}")
    if v:
        pe = f"{v['pe_ttm']:.1f}" if isinstance(v.get("pe_ttm"), (int, float)) else "缺失"
        pb = f"{v['pb']:.1f}" if isinstance(v.get("pb"), (int, float)) else "缺失"
        mv = f"{v['total_mv_yi']:.0f} 亿" if isinstance(v.get("total_mv_yi"), (int, float)) else "缺失"
        hn = f"{v['holder_num']/10000:.1f} 万户（{v.get('holder_date', '')}）" if v.get("holder_num") else "缺失"
        fund_lines.append(f"PE(TTM) {pe} · PB {pb} · 总市值 {mv} · 股东户数 {hn}")
        fund_lines.extend(valuation_reasoning("中性", v))
    recent = _events_by_company(name, limit=3) if covered else {}
    for d, ts in recent.items():
        t, url = ts[0]
        link = f" <a href='{html.escape(url)}' target='_blank'>[出处]</a>" if url else ""
        fund_lines.append(f"图谱事件 {d}：《{html.escape(t.split('：', 1)[-1][:30])}》{link}")
    fund_card = f"""
<div class="section">基本面（估值快照 + 图谱事件）</div>
<div class="card"><ul class='lines'>{"".join(f"<li>{x}</li>" for x in fund_lines) or "<li class='muted'>暂无估值数据</li>"}</ul></div>"""

    body = (selector + flow_card + tech_card + fund_card +
            "<div class='foot'>数据源：新浪资金流向（交易所口径）· 腾讯日K/行情快照 · 巨潮公告图谱；"
            "技术指标为简单移动平均口径。本页为数据整合与统计规律展示，不构成投资建议。</div>")
    return _stock_doc(f"{name}（{ticker}）股价分析", name, body)


def _stock_doc(title: str, name: str, body: str) -> str:
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{title} · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>{title}</h1><div class="sub">资金面 &gt; 技术面 &gt; 基本面 · 对齐 Ref/DailyReports 日报口径</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}</div></body></html>"""


# 已识别但尚未接入配置中心的模型（页面如实标注，后续版本接入）
_UNREGISTERED = [
    ("回测窗口", "锚点库 T+20 交易日 / AI 链 T+20", "backtest.py"),
    ("均线窗口", "MA5 / MA10 / MA20", "fetch_moneyflow.py"),
    ("RSI 窗口", "RSI6（6 日）", "fetch_moneyflow.py"),
    ("量比窗口", "5 日均量 vs 20 日均量", "fetch_moneyflow.py"),
]


def _models_page() -> str:
    """模型配置中心：四组已登记模型参数（覆盖层 = data/model_config.json，按 mtime 自刷新）。"""
    from icg.model_config import _norm_multi, current, label

    cards = []
    for g in ("valuation", "flow", "priority", "guardrail", "forecast"):
        rows = []
        for k, item, mod in current(g):
            v = item.get("v")
            opts = item.get("options")
            if opts and item.get("multi"):  # 多选混搭：复选框组
                selected = set(_norm_multi(v))
                inp = "".join(
                    f"<div style='margin:3px 0'><label style='cursor:pointer'>"
                    f"<input type='checkbox' name='{k}' value='{html.escape(ov)}'"
                    f"{' checked' if ov in selected else ''}> {html.escape(ol)}</label></div>"
                    for ov, ol in opts)
            elif opts:  # 单选：下拉框
                inp = (f"<select class='inp wide' name='{k}'>" + "".join(
                    f"<option value='{html.escape(ov)}'{' selected' if ov == v else ''}>"
                    f"{html.escape(ol)}</option>" for ov, ol in opts) + "</select>")
            elif item.get("unit") == "词表":
                inp = f"<input class='inp wide' name='{k}' value='{html.escape(str(v))}'>"
            else:
                inp = f"<input class='inp' name='{k}' value='{html.escape(str(v))}'>"
            badge = "<span class='mod'>已调整</span>" if mod else ""
            rows.append(f"<tr><td style='white-space:nowrap'>{k}</td><td>{inp}</td>"
                        f"<td class='muted'>{item.get('unit', '')}</td>"
                        f"<td>{item.get('label', '')}{badge}</td></tr>")
        cards.append(f"""
<div class="card"><h3>{label(g)}</h3>
<form method="post" action="/models/save">
<input type="hidden" name="group" value="{g}">
<table class="tbl"><tr><th>参数</th><th>当前值</th><th>单位</th><th>说明</th></tr>{''.join(rows)}</table>
<button class="btn" type="submit">保存本组</button>
<button class="btn ghost" type="submit" formaction="/models/reset"
 onclick="return confirm('恢复「{label(g)}」全部默认值？')">恢复默认</button>
</form></div>""")

    unreg = "".join(f"<tr><td>{n}</td><td>{v}</td><td class='muted'>{src}</td></tr>"
                    for n, v, src in _UNREGISTERED)
    body = f"""
<div class="card"><h3>说明</h3><ul class="lines">
<li>默认值 = 现网行为（与各模型既有测试口径一致）；页面改动只写入
<code>industry_chain/data/model_config.json</code> 覆盖层，代码默认值永不改动。</li>
<li>模型行为复选框，可<b>多选混搭</b>：估值/分级场景中排位最前的选中项为主模型（出结论），
其余为对照模型（结论附对照行，分叉如实标注）；资金流场景多模型并排展示；
数字护栏多选 = 全部模型通过才算命中（更严格）。全部不勾视为不修改（保持原值）。</li>
<li>保存后即时生效（下次请求按文件修改时间自动重载），无需重启服务；
估值推理、资金流规律、四象限分级、数字护栏四处消费端共用同一配置源。</li>
<li>词表类参数用中英文逗号分隔均可；数值项留空或非法输入会被跳过（保持原值）。</li></ul></div>
{''.join(cards)}
<div class="card"><h3>未登记模型（后续版本接入，暂不可调）</h3>
<table class="tbl"><tr><th>模型</th><th>当前口径</th><th>代码位置</th></tr>{unreg}</table></div>"""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>模型配置中心 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>模型配置中心</h1><div class="sub">各场景数学评估模型的可调参数 · 保存即时生效</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · model_config · 配置存于 industry_chain/data/model_config.json</div>
</div></body></html>"""


def dump_index(path: Path) -> None:
    """生成静态主页快照（供每日流水线调用；链接按项目根目录 file:// 打开定位）。"""
    path.write_text(build_page("industry_chain/output/",
                               stock_href="http://127.0.0.1:8009/stock",
                               models_href="http://127.0.0.1:8009/models",
                               pool_href="http://127.0.0.1:8009/pool",
                               rules_href="http://127.0.0.1:8009/rules",
                               patterns_href="http://127.0.0.1:8009/patterns",
                               comp_href="http://127.0.0.1:8009/comp"), encoding="utf-8")


def _dashboard_page(ticker: str) -> str:
    """决策仪表盘：展示壳（评分/方向/点位/风险/催化/检查清单）+ 台账决策核。
    每条判断挂来源与证据分级；弃权是合法输出；点位只给区间与触发条件。"""
    from icg.dashboard import build_dashboard

    d = build_dashboard(PKG_ROOT, ticker)
    dirn = d["direction"]
    big_prob = dirn["big_prob"]
    big_txt = f"{big_prob * 100:.0f}%" if big_prob is not None else "—"
    vote_rows = "".join(
        f"<tr><td>{r['signal']}</td><td>{'流入' if r['vote'] > 0 else ('流出' if r['vote'] < 0 else '弃权')}</td>"
        f"<td>{r['weight']:.2f}</td></tr>" for r in dirn["votes"])
    vote_tbl = (f"<table class='tbl'><tr><th>信号</th><th>投票</th><th>权重</th></tr>{vote_rows}</table>"
                if vote_rows else "")
    abstain = (f"<div class='notice'>弃权理由：{dirn['abstain_reason']}</div>"
               if dirn["abstain_reason"] else "")
    parts = d["score_parts"]
    parts_tbl = (f"<table class='tbl'><tr><th>评分构成</th><th>贡献</th></tr>"
                 f"<tr><td>方向项（pending 得分）</td><td>{parts['direction']:+.1f}</td></tr>"
                 f"<tr><td>台账项（命中率先验）</td><td>{parts['ledger']:+.1f}</td></tr>"
                 f"<tr><td>资金项（当日主力幅度）</td><td>{parts['flow']:+.1f}</td></tr>"
                 f"<tr><td>技术/市场项</td><td>{parts['tech']:+.1f}</td></tr></table>")
    lv = d["levels"]
    def _lv(label, key):
        return f"<tr><td>{label}</td><td>{lv.get(key) if lv.get(key) is not None else '—'}</td></tr>"
    lv_tbl = ("<table class='tbl'>" + _lv("现价", "close") + _lv("MA5（支撑/压力）", "ma5")
              + _lv("MA20（趋势开关）", "ma20") + _lv("20 日低点", "low20")
              + _lv("20 日高点", "high20") + _lv("大额 streak 末日（阻力）", "streak_end") + "</table>")
    risk_rows = "".join(f"<li><span class='chip' style='background:#f0f4f9'>{r['tag']}</span> "
                        f"{html.escape(r['text'])}</li>" for r in d["risks"])
    cat_rows = "".join(
        f"<li><span class='muted'>{c['date']}</span> {html.escape(c['text'][:40])}"
        + (f" <a href='{html.escape(c['url'])}' target='_blank'>[源]</a>" if c["url"] else "")
        + "</li>" for c in d["catalysts"])
    ck_rows = "".join(f"<li>{html.escape(c)}</li>" for c in d["checklist"])
    ld = d["ledger"]
    hit_txt = (f"命中率 <b>{ld['hit_pct']}%</b>" if ld["hit_pct"] is not None else "尚无已验证记录")
    abstain_rate = f" · 弃权率 {ld['abstain_rate']}%" if ld["abstain_rate"] is not None else ""
    pat_txt = " · ".join(f"{k} {v}" for k, v in d["patterns"].items() if v)
    regime_txt = {"trend": "趋势态", "revert": "回归态", "mixed": "混沌态"}.get(dirn["regime"], "—")
    body = f"""
<div class="grid">
<div class="card"><h3>综合评分（确定性公式，可复算）</h3>
  <div class="flowhero"><span class="num">{d['score']}</span><span class="muted">/100 · 基准 50 · 数据截至 {d['asof']}</span></div>
  {parts_tbl}</div>
<div class="card"><h3>次日流向判断（台账投票核）</h3>
  <div class="flowhero"><span class="num">{dirn['label']}</span>
  <span class="muted">得分 {dirn['score']:+.2f} · {regime_txt} · 大额概率 {big_txt}</span></div>
  {abstain}{vote_tbl}</div>
<div class="card"><h3>点位（区间+触发条件，不给裸单点）</h3>{lv_tbl}</div>
<div class="card wide"><h3>风险（每条挂来源与证据分级）</h3>
  <ul class="lines">{risk_rows or '<li class="muted">无触发</li>'}</ul></div>
<div class="card"><h3>催化剂（图谱最近事件）</h3>
  <ul class="lines">{cat_rows or '<li class="muted">近期无图谱事件</li>'}</ul></div>
<div class="card"><h3>检查清单</h3><ul class="lines">{ck_rows}</ul></div>
</div>
<div class="card"><h3>决策核口径</h3><ul class="lines">
<li>流向台账：{ld['n']} 条 · 出具 {ld['issued']} · 弃权 {ld['abstained']}（{hit_txt}{abstain_rate}）——
"弃权率 {ld['abstain_rate']}%"是诚实性指标，不是缺陷。</li>
<li>规律库：{pat_txt or '无'}；证伪条目留档防复用。</li>
<li>评分公式：50 + 方向项(±20) + 台账项(命中率先验) + 资金项(±10) + 技术/市场项；
无任何 LLM 自由判断参与。</li>
<li>声明：条件频率统计，不构成投资建议；流向→股价通道已被证伪（P6），
流向置信度高于价格。</li></ul></div>"""
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(d['name'])} · 决策仪表盘 · KG-Ledger</title><style>{_CSS}</style></head><body>
<div class="topbar"><div class="wrap row">
  <div><h1>{html.escape(d['name'])}（{d['ticker']}）· 决策仪表盘</h1>
  <div class="sub">展示壳 + 台账决策核 · 每条判断可考核 · 弃权合法</div></div>
  <div class="date"><a href="/" style="color:#dce8f5">← 返回门户</a> ·
  <a href="/stock?ticker={d['ticker']}" style="color:#dce8f5">完整分析页</a></div>
</div></div>
<div class="wrap">{body}
<div class="foot">KG-Ledger · dashboard · 数据源见各条目来源标签 · 每次打开实时计算</div>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path == "/stock":
                qs = parse_qs(u.query)
                return self._html(_stock_page((qs.get("ticker") or ["999806"])[0]))
            if u.path == "/models":
                return self._html(_models_page())
            if u.path == "/rules":
                return self._html(_rules_page())
            if u.path == "/patterns":
                return self._html(_patterns_page())
            if u.path == "/comp":
                qs = parse_qs(u.query)
                return self._html(_comp_page((qs.get("ticker") or ["999806"])[0]))
            if u.path == "/desk":
                qs = parse_qs(u.query)
                return self._html(_desk_page((qs.get("ticker") or ["999806"])[0]))
            if u.path == "/health":
                return self._html(_health_page())
            if u.path == "/pool":
                qs = parse_qs(u.query)
                return self._html(_pool_page((qs.get("msg") or [""])[0]))
            if u.path == "/dashboard":
                qs = parse_qs(u.query)
                return self._html(_dashboard_page((qs.get("ticker") or ["300806"])[0]))
            if u.path.startswith("/output/"):
                self._serve_output()
            else:
                self._html(build_page("/output/"))
        except Exception as e:
            self._html(f"<h1>500</h1><pre>{e}</pre>", code=500)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path in ("/models/save", "/models/reset"):
            return self._models_post(u.path)
        if u.path in ("/pool/add", "/pool/remove"):
            return self._pool_post(u.path)
        if u.path == "/pool/build":
            return self._pool_build()
        if u.path in ("/pool/alert_add", "/pool/alert_remove"):
            return self._alert_post(u.path)
        self._html("<h1>404</h1>", code=404)

    def _alert_post(self, path: str):
        """告警线增删（注册表 data/alert_rules.json，晨跑生效）。"""
        from urllib.parse import quote

        from icg.alert_rules import add_rule, remove_rule

        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        if path.endswith("/alert_remove"):
            remove_rule((form.get("id") or [""])[0])
            return self._redirect303("/pool?msg=" + quote("告警线已删除"))
        try:
            ok, msg = add_rule((form.get("ticker") or [""])[0],
                               (form.get("metric") or [""])[0],
                               (form.get("op") or [""])[0],
                               float((form.get("value") or [""])[0]),
                               (form.get("note") or [""])[0])
        except ValueError:
            ok, msg = False, "阈值须为数字"
        self._redirect303("/pool?msg=" + quote(msg))

    def _pool_build(self):
        """立即后台建图谱：子进程跑 run_pool.py（公告 30 天回溯），完成后图谱页可见。"""
        import subprocess
        from urllib.parse import quote

        log_dir = PKG_ROOT / "output" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log = open(log_dir / "run_pool_triggered.log", "a", encoding="utf-8")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen([sys.executable, "run_pool.py", "--days", "30"],
                         cwd=str(PKG_ROOT), stdout=log, stderr=subprocess.STDOUT,
                         creationflags=flags)
        self._redirect303("/pool?msg=" + quote("建图谱已在后台启动（约 1–3 分钟），稍后刷新查看「事件图谱」列"))

    def _pool_post(self, path: str):
        """自选池添加/移出：添加即触发回填（流向深历史+估值快照+台账重放），完成 303 回 /pool。"""
        from urllib.parse import quote

        from icg.user_pool import add_ticker, onboard, remove_ticker

        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        ticker = (form.get("ticker") or [""])[0].strip()
        if path.endswith("/remove"):
            remove_ticker(ticker)
            return self._redirect303("/pool?msg=" + quote(f"{ticker} 已移出（历史数据保留）"))
        name = (form.get("name") or [""])[0].strip()
        note = (form.get("note") or [""])[0].strip()
        ok, msg = add_ticker(ticker, name, note)
        if ok:
            try:
                res = onboard(PKG_ROOT, ticker, name)
                msg += (f"：流向 {res['flow_days']} 天"
                        f"{' · 技术面✓' if res['tech'] else ' · 技术面待晨跑'}"
                        f"{' · 估值✓' if res['quote'] else ''} · 台账 {res['ledger']} 条")
            except Exception as e:
                msg += f"（回填部分失败：{e}，次日晨跑自动补齐）"
        self._redirect303("/pool?msg=" + quote(msg))

    def _redirect303(self, location: str):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _models_post(self, path: str):
        """模型配置保存/重置：按默认值类型强转（int/float/词表字符串），非法输入跳过保原值。"""
        from icg.model_config import DEFAULTS, reset_group, save_group

        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        group = (form.get("group") or [""])[0]
        if group not in DEFAULTS:
            return self._html("<h1>400</h1><p>未知分组</p>", code=400)
        if path.endswith("/reset"):
            reset_group(group)
        else:
            values = {}
            for k, item in DEFAULTS[group].items():
                if k.startswith("_"):
                    continue
                raw = (form.get(k) or [""])[0].strip()
                opts = item.get("options")
                if opts is not None:
                    valid = [ov for ov, _ in opts]
                    if item.get("multi"):  # 多选：勾选值全集，按 options 顺序排（最前者为主模型）
                        sel = [ov for ov in valid if ov in set(form.get(k, []))]
                        if sel:
                            values[k] = sel
                    elif raw in valid:  # 单选：只接受登记过的选项值
                        values[k] = raw
                    continue
                if not raw:
                    continue
                dv = item.get("v")
                try:
                    if isinstance(dv, int):
                        values[k] = int(float(raw))
                    elif isinstance(dv, float):
                        values[k] = float(raw)
                    else:  # 词表等字符串原样存
                        values[k] = raw
                except ValueError:
                    continue
            save_group(group, values)
        self.send_response(303)
        self.send_header("Location", "/models")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _html(self, doc: str, code: int = 200):
        b = doc.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")  # 门户页全部动态生成，禁缓存防旧版错位
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _serve_output(self):
        # 允许 output/ 下单层子目录（alerts/）；resolve 后必须仍落在 output 根内，挡路径穿越
        rel = unquote(self.path[len("/output/"):].split("?")[0]).strip("/")
        root = (PKG_ROOT / "output").resolve()
        f = (root / rel).resolve()
        if not rel or f == root or root not in f.parents or not f.is_file():
            self._html("<h1>404</h1>", code=404)
            return
        b = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", _MIME.get(f.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8009)
    ap.add_argument("--dump", type=str, default=None,
                    help="生成静态主页快照到指定路径后退出（如 ../index.html）")
    args = ap.parse_args()
    if args.dump:
        dump_index(Path(args.dump))
        print(f"index written: {args.dump}")
    else:
        print(f"总门户：http://localhost:{args.port}/")
        # 多线程：浏览器并发拉取（页面+favicon+产物）时，
        # 单线程 HTTPServer 会被队首请求堵死、listen backlog 打满后拒绝新连接
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
