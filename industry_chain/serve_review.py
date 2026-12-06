"""研究审核台（Web）：待审核简报队列 + 通过/驳回操作（研究服务的人机闭环界面）。

    python serve_review.py --port 8013 --dual-stack

GET  /            队列（状态计数 + WAITING_REVIEW 列表 + 历史状态分布）
GET  /task/<id>   简报详情（四节带小标题渲染：事实/计算/推断/校验；
                  计算节指标附中文含义，推断节附"股价预期影响"统计块）
POST /review      提交审核（verdict=通过|驳回, reviewer, comment）→ ReviewService.submit
"""

import argparse
import html
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PKG_ROOT = Path(__file__).resolve().parent
DB = PKG_ROOT / "data" / "research.db"

_CSS = """
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;margin:0;display:flex;height:100vh;color:#222}
#side{width:340px;border-right:1px solid #ddd;padding:14px;overflow-y:auto;background:#fafafa}
#main{flex:1;padding:18px 26px;overflow-y:auto}
h1{font-size:16px;color:#154f8b;border-bottom:2px solid #154f8b;padding-bottom:6px}
.task{border:1px solid #ddd;border-radius:6px;padding:8px 10px;margin:8px 0;background:#fff}
.task a{color:#154f8b;text-decoration:none;font-weight:bold}
.muted{color:#888;font-size:12px}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin-left:6px}
.b-pend{background:#fdf6e3;color:#8a6d00}.b-ok{background:#e6f4ea;color:#1e7e34}
.b-fail{background:#fdecea;color:#b71c1c}.b-ig{background:#eee;color:#666}
button{padding:8px 18px;margin-right:10px;border:1px solid #154f8b;border-radius:4px;cursor:pointer;font-size:14px}
.ok{background:#1e7e34;color:#fff;border-color:#1e7e34}.no{background:#fff;color:#b71c1c;border-color:#b71c1c}
input,textarea{padding:6px;margin:4px 0;border:1px solid #ccc;border-radius:4px}
pre{background:#f7f7f7;padding:10px;border-radius:6px;white-space:pre-wrap;font-size:13px;line-height:1.6}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:3px 8px;font-size:12px}
th{background:#eaf1f8}
"""


def _db():
    return sqlite3.connect(DB)



_URGENT_WORDS = ("减持", "质押", "立案", "处罚", "警示函", "退市", "诉讼", "业绩预告", "业绩快报")
_IMPORTANT_WORDS = ("扩产", "投资建设", "收购", "购买资产", "增资", "回购", "增持", "重大合同",
                    "中标", "业绩", "三季度报告", "年度报告", "战略合作", "量产", "投产")
_ROUTINE_WORDS = ("股东会", "董事会", "监事会", "法律意见", "核查意见", "决议公告", "通知",
                  "月报表", "续聘", "独立董事", "章程")


def _priority_words() -> tuple[tuple, tuple, tuple, int]:
    """四象限分级词表与紧急天数：读模型配置中心（data/model_config.json 可页面调整）。"""
    from icg.model_config import cfg as _mcfg
    return (tuple(_mcfg("priority.urgent_words") or _URGENT_WORDS),
            tuple(_mcfg("priority.important_words") or _IMPORTANT_WORDS),
            tuple(_mcfg("priority.routine_words") or _ROUTINE_WORDS),
            int(_mcfg("priority.days_urgent") or 3))


def event_priority(store, task_id: str) -> tuple[int, str]:
    """事件四象限分级：1 重要且紧急 / 2 紧急不重要 / 3 重要不紧急 / 4 不重要不紧急。

    分级模型（模型配置中心 priority.model 可选）：
    - keyword（默认）：词表法——命中任一紧急词/利空/时效即紧急，任一重要词/R4/金额即重要；
    - score：打分法——紧急分 = 风险词(2)+利空(1)+时效(≤N 天 2 / ≤3N 天 1) 累计 ≥3 才紧急
      （单个风险词而事件陈旧不算紧急）；重要分 = 金额(3)+R4(2)+关键词(每命中 1，封顶 2) ≥2。
    返回 (级别, 理由)。词表与天数阈值来自模型配置中心。
    """
    urgent_words, important_words, routine_words, days_urgent = _priority_words()
    pred = store.get(task_id[3:]) if task_id.startswith("RT-") else None
    if not pred:
        return 4, "非判断类任务"
    p = pred.properties
    ev = store.get(p.get("event_id"))
    title = (ev.properties.get("title", "") if ev else "") + p.get("narrative", "")
    direction = p.get("direction", "")
    rules = p.get("rule_ids", "")
    amount = ev.properties.get("amount_yi") if ev else None
    days = 99
    try:
        from datetime import datetime
        ed = ev.properties.get("event_date", "") if ev else ""
        if ed:
            days = (datetime.now().date() - datetime.strptime(ed, "%Y-%m-%d").date()).days
    except Exception:
        pass

    from icg.model_config import cfg as _mcfg
    models = _mcfg("priority.model") or ["keyword"]
    if isinstance(models, str):
        models = [models]

    def _eval(mode: str) -> tuple[int, str]:
        """单模型定级：score = 组合计分法；keyword = 词表法（默认）。"""
        if mode == "score":
            us = (2 if any(w in title for w in urgent_words) else 0) \
                + (1 if direction == "利空" else 0) \
                + (2 if days <= days_urgent else (1 if days <= days_urgent * 3 else 0))
            imp = (3 if amount else 0) + (2 if "R4" in rules else 0) \
                + min(sum(1 for w in important_words if w in title), 2)
            if any(w in title for w in routine_words) and imp < 2:
                us, imp = 0, 0
            urgent, important = us >= 3, imp >= 2
            if important and urgent:
                return 1, f"打分法：重要 {imp} 分 + 紧急 {us} 分（规则 {rules}，{days} 天前）"
            if urgent:
                return 2, f"打分法：紧急 {us} 分（{days} 天前，重要 {imp} 分不足）"
            if important:
                return 3, f"打分法：重要 {imp} 分（规则 {rules}，紧急 {us} 分不足）"
            return 4, f"打分法：例行/信息性（紧急 {us} / 重要 {imp}）"
        urgent = (any(w in title for w in urgent_words) or direction == "利空"
                  or days <= days_urgent)
        important = (any(w in title for w in important_words) or "R4" in rules or amount)
        routine = any(w in title for w in routine_words) and not important
        if routine:
            important = False
            urgent = False
        if important and urgent:
            return 1, f"重大+时效（规则 {rules}，{days} 天前）"
        if urgent:
            return 2, f"时效优先（{days} 天前，例行属性）"
        if important:
            return 3, f"结构性重要（规则 {rules}）"
        return 4, "例行/信息性"

    lvl, why = _eval(models[0])
    if len(models) > 1:  # 混搭：对照模型定级附注在理由中（主模型不变）
        _CN = {"keyword": "词表法", "score": "打分法"}
        cmp_ = "、".join(f"{_CN.get(m, m)}判 P{_eval(m)[0]}" for m in models[1:])
        why += f"；对照：{cmp_}"
    return lvl, why


_PRIO_BADGE = {1: ("P1 重要且紧急", "#b71c1c"), 2: ("P2 紧急不重要", "#e65100"),
               3: ("P3 重要不紧急", "#154f8b"), 4: ("P4 不重要不紧急", "#888")}


def _tasks_by_status():
    c = _db()
    rows = c.execute(
        "select task_id, object_id, period, status, updated_at from research_tasks"
        " order by case status when 'WAITING_REVIEW' then 0 else 1 end, updated_at desc").fetchall()
    return rows


def _event_tag_for(pred):
    from icg.pipeline import _event_tag
    return _event_tag(pred.properties.get("rule_ids", ""), pred.properties.get("narrative", ""))


def _signal_data(store, task_id: str) -> dict | None:
    """趋势信号数据：方向/规则/同类兑现/本判断回测（顶部趋势卡与推断节股价预期影响共用）。"""
    pred = store.get(task_id[3:]) if task_id.startswith("RT-") else None
    if not pred:
        return None
    p = pred.properties
    tag = p.get("event_tag") or _event_tag_for(pred)
    # 同类历史兑现率（全部台账，含重复排除）
    same, hit, risk_off_n = [], 0, 0
    for o in store.get_all_instances():
        if o.object_type_id != "BacktestResult" or o.properties.get("is_duplicate"):
            continue
        pr = store.get(o.properties.get("prediction_id"))
        if not pr:
            continue
        ptag = pr.properties.get("event_tag") or _event_tag_for(pr)
        if ptag == tag:
            same.append(o)
            hit += 1 if o.properties["hit"] else 0
            risk_off_n += 1 if o.properties.get("risk_off_day") else 0
    # 该判断自身的回测状态
    own = [o for o in store.get_all_instances()
           if o.object_type_id == "BacktestResult" and o.properties.get("prediction_id") == pred.instance_id]
    return {"pred": pred, "p": p, "tag": tag, "same": same, "hit": hit,
            "risk_off_n": risk_off_n, "own": own}


def _own_backtest_line(own) -> str:
    return ("、".join(f"{o.properties.get('horizon','T+1')} "
                     f"{'✅' if o.properties['hit'] else '❌'}"
                     f"（{o.properties.get('actual_pct')}%，{o.properties.get('evaluated_at','')}）"
                     for o in own) or "行情未到期，待回测")


def trend_signal(store, task_id: str) -> str:
    """趋势信号卡（统计口径）：方向信号 × 同类历史兑现率 × 当前环境 × 提升度。

    纪律：这是"可校准的统计信号"，不是投资建议、不是目标价预测（四法实验已证明
    裸预测无信息含量；付费形态=可审计的信号与历史兑现记录）。
    """
    d = _signal_data(store, task_id)
    if not d:
        return ""
    p, same, hit = d["p"], d["same"], d["hit"]
    own_line = _own_backtest_line(d["own"])
    rate = f"{hit}/{len(same)}（{hit/len(same):.0%}）" if same else "样本不足"
    off_note = f"其中普跌日 {d['risk_off_n']} 条" if same else ""
    return f"""
<div class="card" style="border-left:4px solid #154f8b">
<b>趋势信号 · {html.escape(d['tag'])}类 · {html.escape(p.get('direction',''))}</b>
<div class="muted">规则 {html.escape(p.get('rule_ids',''))}</div>
<table style="width:100%;font-size:12px;margin-top:6px">
<tr><td class="muted">本判断回测</td><td>{own_line}</td></tr>
<tr><td class="muted">同类历史兑现</td><td>{rate}（{off_note}）</td></tr>
<tr><td class="muted">口径说明</td><td>统计信号（历史兑现口径），不构成投资建议；不做目标价预测</td></tr>
</table></div>"""


_RISK_WORDS = ("质押", "减持", "立案", "处罚", "警示函", "诉讼", "退市")


def _risk_context(store, company_id: str) -> str:
    """图谱风险上下文：同公司近 90 天质押/减持/立案等风险类公告计数与最近一条。

    数据只取自图谱中真实存在的事件（标题含公司名 + 风险词），不臆测。
    """
    from datetime import datetime, timedelta
    name = ""
    try:
        comp = store.get(company_id)
        name = comp.properties.get("name", "") if comp else ""
    except Exception:
        pass
    if not name:
        return ""
    cutoff = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
    hits = []
    for o in store.search("Event"):
        t = o.properties.get("title", "")
        if name in t and o.properties.get("event_date", "") >= cutoff:
            words = [w for w in _RISK_WORDS if w in t]
            if words:
                hits.append((o.properties["event_date"], t, words[0]))
    if not hits:
        return ""
    hits.sort(reverse=True)
    counts: dict[str, int] = {}
    for _, _, w in hits:
        counts[w] = counts.get(w, 0) + 1
    cnt_txt = "、".join(f"{w}×{n}" for w, n in sorted(counts.items(), key=lambda x: -x[1]))
    latest_date, latest_title, _ = hits[0]
    short = latest_title.split("：", 1)[-1][:24]
    return (f"近 90 天风险类公告 {len(hits)} 条（{cnt_txt}）；"
            f"最近 {latest_date[5:]}《{short}》——纳入风险计价")


def _price_impact_html(d: dict, store) -> str:
    """推断节末尾的"股价预期影响"块（统计口径 + 估值×方向×筹码推理 + 图谱风险上下文；非投资建议）。"""
    p = d["p"]
    direction = p.get("direction", "中性") or "中性"
    same, hit = d["same"], d["hit"]
    rate = f"{hit}/{len(same)}（{hit/len(same):.0%}）" if same else "样本不足"
    own_txt = _own_backtest_line(d["own"])
    off_note = f"；同类中普跌日 {d['risk_off_n']} 条" if same and d["risk_off_n"] else ""
    rows = [f"<b>股价预期影响（统计口径）</b>：方向 <b>{html.escape(direction)}</b> · "
            f"同类历史兑现 {rate}{off_note} · 本判断 {own_txt}"]
    # 当前估值（腾讯行情快照 + 定期报告股东户数；每日晨跑刷新 valuation.json，渲染只读）
    from icg.fetch_valuation import load_valuation, valuation_reasoning
    ticker = (p.get("company_id") or "")[1:]
    v = load_valuation(PKG_ROOT / "data" / "valuation.json").get(ticker)
    if v:
        qt = v.get("quote_time", "")
        qt = f"{qt[:4]}-{qt[4:6]}-{qt[6:8]}" if len(qt) >= 8 else (qt or "未知")
        pe = f"{v['pe_ttm']:.1f}" if isinstance(v.get("pe_ttm"), (int, float)) else "缺失"
        pb = f"{v['pb']:.1f}" if isinstance(v.get("pb"), (int, float)) else "缺失"
        mv = f"{v['total_mv_yi']:.0f}亿" if isinstance(v.get("total_mv_yi"), (int, float)) else "缺失"
        price = f"{v['price']:.2f}" if isinstance(v.get("price"), (int, float)) else "缺失"
        rows.append(f"<b>当前估值</b>：现价 {price} · PE(TTM) {pe} · PB {pb} · "
                    f"总市值 {mv}（行情 {qt}）")
        reasons = valuation_reasoning(direction, v)
        if reasons:
            rows.append(f"<b>推理</b>：{'；'.join(html.escape(x) for x in reasons)}")
    risk = _risk_context(store, p.get("company_id", ""))
    if risk:
        rows.append(f"<b>风险上下文</b>：{html.escape(risk)}")
    rows.append("<span class='muted'>历史统计信号与公开数据推理，不构成投资建议，不做目标价预测</span>")
    return (f"<div style='margin-top:10px;padding:8px 12px;background:#fff8e6;"
            f"border-left:3px solid #e65100;font-size:13px;border-radius:0 6px 6px 0'>"
            + "<br>".join(rows) + "</div>")


def _fm_and_body(text: str):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        return {}, text
    fm = {}
    for ln in m.group(1).splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    return fm, m.group(2)


# 计算节指标键 → 中文含义（与 icg.research.compute_metrics 的产出口径一致）
_METRIC_CN = {
    "revenue": "营业收入（亿元）",
    "net_profit": "归母净利润（亿元）",
    "net_profit_deducted": "扣非净利润（亿元）",
    "ocf": "经营现金流净额（亿元）",
    "yoy_first": "同比增速（%，摘要首项·通常为营收）",
    "pct_change_event": "事件主幅度（%，抽取器判定）",
    "net_margin_pct": "净利率（%）",
    "deducted_lte": "勾稽校验（扣非≤归母）",
}

_SEC_CHIPS = (("事实", "#154f8b"), ("计算", "#1e7e34"), ("推断", "#e65100"), ("校验", "#777"))


def _chip_for(title: str) -> tuple[str | None, str]:
    for key, color in _SEC_CHIPS:
        if title.startswith(key):
            return key, color
    return None, "#888"


def _md_lines(lines, translate_metrics: bool = False) -> str:
    out = []
    for ln in lines:
        t = ln.strip()
        if t.startswith("- "):
            content = t[2:]
            if translate_metrics and "=" in content:
                k, _, v = content.partition("=")
                k, v = k.strip(), v.strip()
                if v in ("True", "False"):
                    v = "是" if v == "True" else "否（需关注）"
                out.append(f"<li><b>{html.escape(_METRIC_CN.get(k, k))}</b> = {html.escape(v)}</li>")
            else:
                out.append(f"<li>{html.escape(content)}</li>")
        elif t:
            out.append(f"<p>{html.escape(t)}</p>")
    return "\n".join(out)


def _render_brief(store, task_id: str, body: str) -> str:
    """简报正文渲染：按 ## 节分卡，每节带小标题徽章（事实/计算/推断/校验）；
    计算节指标加中文含义；推断节末尾追加"股价预期影响"统计块。"""
    lines = body.splitlines()
    title_html = ""
    if lines and lines[0].startswith("# "):
        title_html = f"<h2>{html.escape(lines[0][2:])}</h2>"
        lines = lines[1:]
    secs, cur_title, cur = [], None, []
    for ln in lines:
        if ln.startswith("## "):
            if cur_title is not None:
                secs.append((cur_title, cur))
            cur_title, cur = ln[3:].strip(), []
        elif cur_title is not None:
            cur.append(ln)
    if cur_title is not None:
        secs.append((cur_title, cur))

    out = [title_html]
    for title, slines in secs:
        key, color = _chip_for(title)
        chip_txt = key or title[:2]
        chip = (f"<span class='badge' style='background:{color};color:#fff;"
                f"font-size:12px;margin-left:0'>{html.escape(chip_txt)}</span>")
        body_html = _md_lines(slines, translate_metrics=(key == "计算"))
        extra = ""
        if key == "推断":
            d = _signal_data(store, task_id)
            if d:
                extra = _price_impact_html(d, store)
        out.append(
            f"<div style='margin:14px 0;padding:10px 14px;border:1px solid #e3e8ef;"
            f"border-radius:8px;background:#fff'>"
            f"<div style='margin-bottom:6px'>{chip}"
            f"<span class='muted' style='margin-left:8px'>{html.escape(title)}</span></div>"
            f"{body_html}{extra}</div>")
    return "\n".join(out)


class Handler(BaseHTTPRequestHandler):
    def _page(self, title: str, body: str):
        doc = (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
               f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>{body}</body></html>")
        b = doc.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self._queue()
        if u.path.startswith("/task/"):
            return self._task(u.path[6:])
        self._page("404", "<h1>404</h1>")

    def _queue(self):
        from foundry_ontology.engine.object_store import ObjectStore
        from icg.ontology_def import build_ontology
        store = ObjectStore(build_ontology(), str(PKG_ROOT / "data" / "anchor_store.db"))
        rows = _tasks_by_status()
        counts = {}
        cards_data = []
        for tid, oid, period, status, ts in rows:
            counts[status] = counts.get(status, 0) + 1
            lvl, why = event_priority(store, tid)
            cards_data.append((tid, oid, period, status, ts, lvl, why))
        cards_data.sort(key=lambda x: (0 if x[3] == "WAITING_REVIEW" else 1, x[5], x[4]),
                        reverse=False)
        badge = {"WAITING_REVIEW": "b-pend", "SUCCEEDED": "b-ok", "FAILED": "b-fail", "IGNORED": "b-ig"}
        cards = []
        for tid, oid, period, status, ts, lvl, why in cards_data:
            cls = badge.get(status, "b-ig")
            pname, pcolor = _PRIO_BADGE[lvl]
            cards.append(
                f"<div class='task'>"
                f"<span class='badge' style='background:{pcolor};color:#fff'>{pname}</span>"
                f"<a href='/task/{html.escape(tid)}'>{html.escape(oid)} · {html.escape(period)}</a>"
                f"<span class='badge {cls}'>{html.escape(status)}</span>"
                f"<div class='muted'>{html.escape(why)}</div></div>")
        head = "".join(f"<span class='badge b-pend'>{k} {v}</span>" for k, v in sorted(counts.items()))
        side = (f"<div id='side'><h1>研究审核台</h1>"
                f"<div style='margin-bottom:10px'>{head}</div>{''.join(cards)}</div>")
        main = ("<div id='main'><h1>待审核简报队列</h1>"
                "<p class='muted'>按重要性四象限排序（P1 重要且紧急 → P4 不重要不紧急）。"
                "左侧点击任务进入详情。操作纪律：通过/驳回均留痕，原稿保留。</div>")
        self._page("研究审核台", side + main)

    def _task(self, task_id: str):
        c = _db()
        row = c.execute("select task_id, trace_id, object_id, period, status, history from research_tasks where task_id=?",
                        (task_id,)).fetchone()
        if not row:
            return self._page("不存在", "<h1>任务不存在</h1>")
        tid, trace, oid, period, status, hist = row
        art = c.execute("select content from artifacts where task_id=? and kind='brief' order by version desc limit 1",
                        (task_id,)).fetchone()
        hist = json.loads(hist or "[]")
        hist_rows = "".join(
            f"<tr><td>{html.escape(h.get('at','')[:19])}</td><td>{html.escape(h.get('from',''))} → {html.escape(h.get('to',''))}</td>"
            f"<td>{html.escape(h.get('note',''))}</td></tr>" for h in hist)
        side = (f"<div id='side'><h1>{html.escape(oid)} · {html.escape(period)}</h1>"
                f"<div class='task'><b>状态：</b>{html.escape(status)}<br><b>trace：</b>{html.escape(trace)}</div>"
                f"<table><tr><th>时间</th><th>迁移</th><th>备注</th></tr>{hist_rows}</table></div>")
        from foundry_ontology.engine.object_store import ObjectStore
        from icg.ontology_def import build_ontology
        store = ObjectStore(build_ontology(), str(PKG_ROOT / "data" / "anchor_store.db"))
        if art:
            fm, body = _fm_and_body(art[0])
            brief_html = _render_brief(store, tid, body)
        else:
            brief_html = "<p class='muted'>（该任务尚无简报产物）</p>"
        form = ""
        if status == "WAITING_REVIEW":
            form = (f"<div style='margin:18px 0;padding:14px;border:1px solid #154f8b;border-radius:8px'>"
                    f"<form method='post' action='/review'>"
                    f"<input type='hidden' name='task_id' value='{html.escape(tid)}'>"
                    f"审核人：<input name='reviewer' placeholder='姓名'> "
                    f"意见：<input name='comment' placeholder='审核意见（可空）' size='40'><br><br>"
                    f"<button class='ok' name='verdict' value='通过'>✔ 通过</button>"
                    f"<button class='no' name='verdict' value='驳回'>✘ 驳回</button></form></div>")
        trend = trend_signal(store, tid)
        main = f"<div id='main'><h2>简报</h2>{trend}{brief_html}{form}</div>"
        self._page(f"{oid} · {period}", side + main)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/review":
            return self._page("404", "<h1>404</h1>")
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            body_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            body_text = raw.decode("gbk", errors="replace")  # Windows GBK 控制台中文 POST
        data = parse_qs(body_text)
        task_id = (data.get("task_id") or [""])[0]
        verdict = (data.get("verdict") or [""])[0]
        reviewer = (data.get("reviewer") or ["web"])[0] or "web"
        comment = (data.get("comment") or [""])[0]
        from icg.research import EarningsWorkflow, ContextBuilder, ResearchTaskStore, ReviewService
        from foundry_ontology.engine.object_store import ObjectStore
        from icg.ontology_def import build_ontology
        ts = ResearchTaskStore(DB)
        store = ObjectStore(build_ontology(), str(PKG_ROOT / "data" / "anchor_store.db"))
        wf = EarningsWorkflow(store, ts, ContextBuilder(store, ts), llm=None)
        ok = ReviewService(ts, wf).submit(task_id, verdict, comment=comment, reviewer=reviewer)
        if ok:
            self.send_response(303)
            self.send_header("Location", f"/task/{task_id}")
            self.end_headers()
        else:
            self._page("审核失败", f"<h1>审核提交失败</h1><p>任务 {html.escape(task_id)} 状态不可审核（需 WAITING_REVIEW）。</p>"
                                   f"<p><a href='/'>返回队列</a></p>")

    def log_message(self, *a):
        pass


def _dual_stack_server_class():
    import socket

    class DualStack(HTTPServer):
        address_family = socket.AF_INET6

        def server_bind(self):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
            return super().server_bind()

    return DualStack


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8013)
    ap.add_argument("--dual-stack", action="store_true",
                    help="同时监听 IPv4 与 IPv6（解决浏览器 localhost 解析到 ::1 无法访问）")
    args = ap.parse_args()
    if args.dual_stack:
        server_cls = _dual_stack_server_class()
        print(f"研究审核台（双栈）：http://127.0.0.1:{args.port}/ 或 http://[::1]:{args.port}/")
        server_cls(("::", args.port), Handler).serve_forever()
    else:
        print(f"研究审核台：http://127.0.0.1:{args.port}/")
        HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
