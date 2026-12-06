"""日报生成：事件 → 传导 → 影响判断 → 回测，HTML 一页。"""

import html
from pathlib import Path

from icg.pipeline import DailyResult
from icg.rules import _neighbors

_CSS = """
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;margin:2em;color:#222}
h1{border-bottom:3px solid #154f8b;padding-bottom:.3em}
h2{color:#154f8b;margin-top:1.6em}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:6px 9px;text-align:left;vertical-align:top}
th{background:#eaf1f8}.up{color:#b71c1c;font-weight:bold}.down{color:#1e7e34;font-weight:bold}
.muted{color:#888;font-size:.9em}code{background:#f4f4f4;padding:1px 4px}
.banner{background:#eaf1f8;border-left:4px solid #154f8b;padding:8px 12px}
"""

_DIR_CLS = {"利好": "up", "利空": "down", "中性": ""}


def _e(x) -> str:
    return html.escape(str(x))


_PUBLIC_DIR_MAP = {"利好": "积极变化", "利空": "承压变化", "中性": "观察项"}
_MEDIA_DISCLAIMER = (
    "本文仅为产业链公开信息整理与影响分析，不构成投资建议，据此操作风险自担。\n"
    "信息来源：巨潮资讯网法定信息披露平台（公告原文可溯）；"
    "分析由系统按公开规则自动完成，依据与过程完整留存、可供核查。"
)

_DISCLOSURE_DEADLINES = [("一季报", "04-30"), ("年报", "04-30"),
                         ("半年报", "08-31"), ("三季报", "10-31")]


def disclosure_deadline_note(now=None) -> str:
    """C2 披露日历：距最近法定定期报告截止日的天数提醒。"""
    from datetime import datetime
    now = now or datetime.now()
    cands = []
    for name, md in _DISCLOSURE_DEADLINES:
        for y in (now.year, now.year + 1):
            d = datetime.strptime(f"{y}-{md}", "%Y-%m-%d")
            if d.date() >= now.date():
                cands.append((d, name))
                break
    d, name = min(cands)
    return f"披露日历：距最近法定披露窗口（{name}）截止 {(d.date()-now.date()).days} 天（{d.date()}）"

_POLISH_SYSTEM = (
    "你是产业链情报撰写人。只根据给定的事实写一段不超过 120 字的简报开头，"
    "不得添加任何未提供的实体、数字、关系或判断；"
    "禁止出现价格、涨跌幅、买卖建议、利好利空字样；"
    "不得出现「图谱」「传导路径」「命中规则」「直接命中」「规则编号」等系统术语，"
    "用普通人看得懂的话讲产业链关系；结尾不加任何建议。"
    "风格：客观、克制、像通讯社简讯。"
)

_TITLE_SYSTEM = (
    "你是公众号标题撰写人。根据给定事实写一个不超过 22 字的标题，客观克制；"
    "禁止出现价格、涨跌幅、买卖建议、利好利空、看涨看跌、预测性词汇；"
    "不使用感叹号和夸张修辞。只输出标题本身，不加引号不加标点后缀。"
)


def _polish_headline(llm, facts: str) -> str | None:
    """真实 LLM 润色头条；mock/失败时返回 None（调用方回退模板句）。"""
    if llm is None:
        return None
    try:
        out = llm.complete(_POLISH_SYSTEM, facts)
        return out.strip() if out and out.strip() else None
    except Exception:
        return None


def _llm_title(llm, facts: str) -> str | None:
    """真实 LLM 起标题（合规约束）；mock/失败时返回 None。"""
    if llm is None:
        return None
    try:
        out = llm.complete(_TITLE_SYSTEM, facts)
        out = (out or "").strip().strip('"').strip("《》").rstrip("。！!，,")
        return out if 4 <= len(out) <= 30 else None
    except Exception:
        return None


def _plain_relation(store, company_id: str, company_name: str) -> str:
    """白话版产业链关系句：从图谱一阶邻居生成，公开文案专用，不含任何系统术语。"""
    suppliers, customers = _neighbors(store, company_id)

    def _nm(cid: str) -> str:
        co = store.get(cid)
        return co.properties.get("name", cid) if co else cid

    bits = []
    if suppliers:
        bits.append("上游供应商包括" + "、".join(_nm(s) for s in suppliers))
    if customers:
        bits.append("下游客户包括" + "、".join(_nm(c) for c in customers))
    if not bits:
        return ""
    return f"从公开披露的产业链关系看，{company_name}的" + "，".join(bits) + "。"


def _collect_article_content(result: DailyResult, anchor_id: str | None,
                             anchor_name: str | None, llm,
                             checklist_path: str | Path | None) -> dict:
    """采集每日文案内容（markdown 与 HTML 渲染共用），LLM 调用只发生在这里。"""
    s = result.store
    pred_ids = result.predictions or [p.instance_id for p in s.search("Prediction")]
    preds = [p for pid in pred_ids if (p := s.get(pid))]
    date_str = max((s.get(e).properties.get("event_date", "") for e in result.events
                    if s.get(e)), default="") or ""

    def _co(cid: str) -> str:
        co = s.get(cid)
        return co.properties.get("name", cid) if co else cid

    def _ev(eid: str) -> str:
        ev = s.get(eid)
        return ev.properties.get("title", eid) if ev else eid

    headline = None
    if anchor_id:
        headline = next((p for p in preds if p.properties["company_id"] == anchor_id
                         and p.properties["direction"] != "中性"), None)
    if headline is None:
        headline = next((p for p in preds if p.properties["direction"] != "中性"), None)
    if headline is None and preds:
        headline = preds[0]

    content: dict = {"anchor_name": anchor_name, "date_str": date_str, "headline": None,
                     "briefs": [], "watch": [], "checklist": None,
                     "sources": _collect_sources(s, preds),
                     "n_predictions": len(preds)}
    if headline:
        p = headline.properties
        company = _co(p["company_id"])
        event_title = _ev(p["event_id"])
        relation = _plain_relation(s, p["company_id"], company)
        facts = f"事件：{event_title}；标的：{company}；产业链关系：{relation or '未披露'}"
        title = _llm_title(llm, facts) or f"{anchor_name or '产业链'}观察 · {date_str or '每日'}"
        lead = _polish_headline(llm, facts) or (event_title + "。" + relation)
        content["headline"] = {
            "company": company, "event_title": event_title,
            "relation": relation,
            "direction_word": _PUBLIC_DIR_MAP.get(p["direction"], "观察项"),
            "title": title, "lead": lead,
        }
        content["briefs"] = [
            {"company": _co(x.properties["company_id"]),
             "direction_word": _PUBLIC_DIR_MAP.get(x.properties["direction"], "观察项"),
             "event_title": _ev(x.properties["event_id"])}
            for x in preds if x is not headline and x.properties["direction"] != "中性"
        ][:6]
    content["watch"] = [
        {"company": _co(x.properties["company_id"]), "event_title": _ev(x.properties["event_id"])}
        for x in preds if x.properties["direction"] == "中性"
    ][:4]

    if checklist_path and Path(checklist_path).is_file():
        text = Path(checklist_path).read_text(encoding="utf-8")
        items = []
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln.startswith("|") or "---" in ln:
                continue
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if len(cells) < 5 or not cells[0].isdigit():
                continue
            status = ("pending" if "⏳" in ln else
                      "confirmed" if "✅" in ln else
                      "refuted" if "❌" in ln else "pending")
            items.append({"topic": cells[1], "signal": cells[2], "status": status})
        content["checklist"] = {
            "pending": sum(1 for i in items if i["status"] == "pending"),
            "confirmed": sum(1 for i in items if i["status"] == "confirmed"),
            "refuted": sum(1 for i in items if i["status"] == "refuted"),
            "items": [i for i in items if i["status"] == "pending"],
        }
    return content


def generate_article(result: DailyResult, out_path: str | Path,
                     anchor_id: str | None = None, anchor_name: str | None = None,
                     llm=None, checklist_path: str | Path | None = None) -> Path:
    """每日可发布文案（markdown 版；HTML 版见 generate_article_html）。"""
    c = _collect_article_content(result, anchor_id, anchor_name, llm, checklist_path)
    lines: list[str] = []
    h = c["headline"]
    if h:
        lines.append(f"# {h['title']}\n")
        lines.append(f"*{c['anchor_name'] or '产业链'}观察 · {c['date_str'] or '每日'}*\n")
        lines.append(h["lead"] + "\n")
        lines.append("## 一、头条深读\n")
        lines.append(f"事件：{h['event_title']}。\n")
        if h["relation"]:
            lines.append(h["relation"] + "\n")
        lines.append(f"综合判断：{h['direction_word']}。"
                     "本判断依据公开披露信息与产业链关系自动分析得出，过程完整留存、可供核查。\n")
        if c["briefs"]:
            lines.append("## 二、简讯\n")
            for b in c["briefs"]:
                lines.append(f"- **{b['company']}**（{b['direction_word']}）：{b['event_title']}")
            lines.append("")
    else:
        lines.append(f"# {c['anchor_name'] or '产业链'}观察 · {c['date_str'] or '每日'}\n")
        lines.append(f"*{c['date_str'] or '今日'} · 无重大产业链变化*\n")
        lines.append("今日无触发传导规则的新公告。监测照常运行，链条图谱与观察清单保持更新。\n")

    if c["checklist"]:
        ck = c["checklist"]
        lines.append("## 观察清单核验进度\n")
        lines.append(f"待观察 {ck['pending']} 项 · 已证实 {ck['confirmed']} 项 · 已证伪 {ck['refuted']} 项\n")
        for it in ck["items"]:
            lines.append(f"- {it['topic']}（证实信号：{it['signal']}）")
        lines.append("")

    lines.append("---\n")
    if c["sources"]:
        lines.append("## 参考出处\n")
        lines.extend(f"- {t}\n  巨潮原文：{u}" for t, u in c["sources"])
        lines.append("")
    lines.append(_MEDIA_DISCLAIMER + "\n")
    if c["anchor_name"]:
        lines.append(f"本期锚点：{c['anchor_name']}。")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


_ARTICLE_CSS = """
@page { size: A4; margin: 2.4cm 2.2cm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif; color: #1f1f1f; font-size: 11pt;
       line-height: 1.85; margin: 0 auto; max-width: 760px; padding: 2em 1.2em; }
h1 { font-size: 19pt; text-align: center; margin: 10px 0 4px; }
.subtitle { text-align: center; color: #888; font-size: 9pt; margin-bottom: 18px;
            border-bottom: 1px solid #ddd; padding-bottom: 14px; }
h2 { font-size: 13.5pt; color: #154f8b; border-left: 5px solid #154f8b; padding-left: 9px; margin: 26px 0 8px; }
.lead { background: #f4f8fc; border-left: 4px solid #154f8b; padding: 12px 16px; font-size: 11.5pt; margin: 16px 0; }
.note { background: #fdf6e3; border-left: 4px solid #d4a017; padding: 10px 14px; margin: 12px 0; font-size: 10pt; }
ul, ol { padding-left: 1.7em; margin: 6px 0; }
li { margin: 3px 0; }
.sources a { color: #666; font-size: 9pt; word-break: break-all; }
.footer { margin-top: 26px; border-top: 1px solid #ddd; padding-top: 10px; color: #777;
          font-size: 8.5pt; line-height: 1.6; }
.kicker { color: #154f8b; font-size: 9.5pt; letter-spacing: 2px; text-align: center; }
"""


def _forecast_telemetry(anchor_id: str | None, root: Path | None = None) -> str:
    """公开文案·数据系统遥测节：仅系统运行记录（台账计数与弃权纪律），
    不含任何方向预测/概率数字（合规纪律：公开文案不预测，预测留在私有门户）。
    root 供测试注入。"""
    if not anchor_id or not anchor_id.startswith("S"):
        return ""
    tk = anchor_id[1:]
    if not (tk.isdigit() and len(tk) == 6):
        return ""
    try:
        from icg.flow_forecast import load_ledger, track_stats
        root = root or Path(__file__).resolve().parents[2]
        ent = load_ledger(root / "data" / "flow_forecast.json").get(tk)
    except Exception:
        return ""
    if not ent:
        return ""
    st = track_stats(ent.get("history", []))
    parts = ["<h2>数据系统遥测</h2>"]
    hit = f"，已验证命中率 {st['hit_pct']}%" if st["hit_pct"] is not None else ""
    parts.append(f"<p>系统运行记录：跟踪台账累计 {st['n']} 条，出具 {st['issued']} 次、"
                 f"弃权 {st['abstained']} 次{hit}。系统对证据不足的日子一律弃权，"
                 "这是纪律而非故障。</p>")
    parts.append('<div class="note">本栏仅为数据系统运行遥测（记录与纪律），'
                 "不含任何走势预测或方向判断，不构成任何证券买卖建议。</div>")
    return "".join(parts)


def generate_article_html(result: DailyResult, out_path: str | Path,
                          anchor_id: str | None = None, anchor_name: str | None = None,
                          llm=None, checklist_path: str | Path | None = None) -> Path:
    """每日可发布文案（HTML 杂志排版；markdown 版见 generate_article）。

    与 generate_article 共用 _collect_article_content（LLM 只调一次）；
    出处链接渲染为可点击 <a href>；公开版纪律不变：无价格/涨跌幅/买卖建议/利好利空字样。
    """
    c = _collect_article_content(result, anchor_id, anchor_name, llm, checklist_path)
    anchor = _e(c["anchor_name"] or "产业链")
    date_str = _e(c["date_str"] or "每日")
    parts: list[str] = []
    h = c["headline"]
    if h:
        parts.append(f'<div class="kicker">{anchor}观察 · {date_str}</div>')
        parts.append(f"<h1>{_e(h['title'])}</h1>")
        parts.append(f'<div class="subtitle">{anchor}产业链动态 · 每日观察</div>')
        parts.append(f'<div class="lead">{_e(h["lead"])}</div>')
        parts.append("<h2>一、头条深读</h2>")
        parts.append(f"<p>事件：{_e(h['event_title'])}。</p>")
        if h["relation"]:
            parts.append(f"<p>{_e(h['relation'])}</p>")
        parts.append(f'<div class="note">综合判断：{_e(h["direction_word"])}。'
                     "本判断依据公开披露信息与产业链关系自动分析得出，过程完整留存、可供核查。</div>")
        if c["briefs"]:
            parts.append("<h2>二、简讯</h2><ul>")
            for b in c["briefs"]:
                parts.append(f"<li><b>{_e(b['company'])}</b>（{_e(b['direction_word'])}）："
                             f"{_e(b['event_title'])}</li>")
            parts.append("</ul>")
    else:
        parts.append(f'<div class="kicker">{anchor}观察 · {date_str}</div>')
        parts.append(f"<h1>{anchor}观察 · {date_str}</h1>")
        parts.append('<div class="subtitle">今日无重大产业链变化</div>')
        parts.append('<div class="lead">今日无触发传导规则的新公告。'
                     "监测照常运行，链条图谱与观察清单保持更新。</div>")

    if c["watch"]:
        parts.append("<h2>观察项</h2><ul>")
        for w in c["watch"]:
            parts.append(f"<li>{_e(w['company'])}：{_e(w['event_title'])}</li>")
        parts.append("</ul>")

    if c["checklist"]:
        ck = c["checklist"]
        parts.append("<h2>观察清单核验进度</h2>")
        parts.append(f'<div class="note">待观察 {ck["pending"]} 项 · 已证实 {ck["confirmed"]} 项 · '
                     f'已证伪 {ck["refuted"]} 项</div>')
        if ck["items"]:
            parts.append("<ul>")
            for it in ck["items"]:
                parts.append(f"<li><b>{_e(it['topic'])}</b>（证实信号：{_e(it['signal'])}）</li>")
            parts.append("</ul>")

    telemetry = _forecast_telemetry(anchor_id)
    if telemetry:
        parts.append(telemetry)

    if c["sources"]:
        parts.append('<h2>参考出处</h2><ul class="sources">')
        for t, u in c["sources"]:
            parts.append(f'<li>{_e(t)}<br><a href="{_e(u)}" target="_blank" '
                         f'rel="noopener">{_e(u)}</a></li>')
        parts.append("</ul>")

    footer = _e(_MEDIA_DISCLAIMER).replace("\n", "<br>")
    if c["anchor_name"]:
        footer += f"<br>本期锚点：{anchor}。"
    doc = (f'<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
           f"<title>{anchor}观察 · {date_str}</title>\n<style>{_ARTICLE_CSS}</style></head><body>\n"
           + "\n".join(parts)
           + f'\n<div class="footer">{footer}</div>\n</body></html>\n')

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def _collect_sources(store, preds: list) -> list[tuple[str, str]]:
    """本期刊物涉及公告的 (标题, 巨潮原文URL) 列表，去重，markdown/HTML 渲染共用。"""
    seen: set[str] = set()
    items: list[tuple[str, str]] = []
    for p in preds:
        ev = store.get(p.properties.get("event_id"))
        if not ev:
            continue
        url = ev.properties.get("source_url", "")
        title = ev.properties.get("title", ev.instance_id)
        if not url or ev.instance_id in seen:
            continue
        seen.add(ev.instance_id)
        items.append((title, url))
    return items


def _sources_section(store, preds: list) -> list[str]:
    """公开文案尾部出处区块（markdown）：本期刊物涉及的公告原文链接（巨潮可溯）。"""
    items = _collect_sources(store, preds)
    if not items:
        return []
    return (["## 参考出处\n"]
            + [f"- {t}\n  巨潮原文：{u}" for t, u in items] + [""])


def generate_media(result: DailyResult, out_path: str | Path,
                   anchor_id: str | None = None, anchor_name: str | None = None,
                   llm=None) -> Path:
    """生成自媒体简报（markdown）：今日三条式叙事，公开版方向脱敏。

    mode=public（默认）：不出现"利好/利空/看涨看跌"，全部转为产业链影响描述；
    结尾强制免责声明与来源标注。
    """
    s = result.store
    date_str = max((s.get(e).properties.get("event_date", "") for e in result.events
                    if s.get(e)), default="")

    # ---- 取判断：本跑批新增的优先；为空时回退到库内已有判断 ---------------------
    pred_ids = result.predictions or [p.instance_id for p in s.search("Prediction")]
    preds = [p for pid in pred_ids if (p := s.get(pid))]
    headline = None
    if anchor_id:
        headline = next((p for p in preds if p.properties["company_id"] == anchor_id), None)
    if headline is None:
        headline = next((p for p in preds if p.properties["direction"] != "中性"), None)
    if headline is None and preds:
        headline = preds[0]

    def _co(cid: str) -> str:
        co = s.get(cid)
        return co.properties.get("name", cid) if co else cid

    def _ev(eid: str) -> str:
        ev = s.get(eid)
        return ev.properties.get("title", eid) if ev else eid

    lines: list[str] = []
    title_date = date_str or "每日"
    lines.append(f"# 产业链情报 · {title_date}\n")
    lines.append(f"**今日 {len(preds)} 条传导判断 · 全部附证据链**\n")

    # ---- 头条 ----------------------------------------------------------------
    if headline:
        p = headline.properties
        ev_title = _ev(p["event_id"])
        dir_word = _PUBLIC_DIR_MAP.get(p["direction"], "观察项")
        company = _co(p["company_id"])
        relation = _plain_relation(s, p["company_id"], company)
        lines.append(f"## 头条：{company} · {dir_word}\n")
        facts = f"事件：{ev_title}；标的：{company}；产业链关系：{relation or '未披露'}"
        polished = _polish_headline(llm, facts)
        if polished:
            lines.append(polished + "\n")
        else:
            lines.append(f"{ev_title}。\n")
        if relation:
            lines.append(relation)
        lines.append(
            "\n> 依据公开披露信息与产业链关系自动分析得出，过程完整留存、可供核查。\n"
        )

    # ---- 简讯（方向性条目；中性观察项单列） -------------------------------------
    briefs = [p for p in preds if p is not headline and p.properties["direction"] != "中性"]
    if briefs:
        lines.append("## 简讯\n")
        for p in briefs[:6]:
            pp = p.properties
            dir_word = _PUBLIC_DIR_MAP.get(pp["direction"], "观察项")
            lines.append(
                f"- **{_co(pp['company_id'])}**（{dir_word}）：{_ev(pp['event_id'])}"
            )
        lines.append("")

    # ---- 观察点（KB 知识库命中为中性者） ---------------------------------------
    watch = [p for p in preds if p.properties["direction"] == "中性"]
    if watch:
        lines.append("## 观察项\n")
        for p in watch[:4]:
            pp = p.properties
            lines.append(f"- {_co(pp['company_id'])}：{_ev(pp['event_id'])}")
        lines.append("")

    # ---- 尾部：出处 + 免责 -----------------------------------------------------
    lines.append("---\n")
    lines.extend(_sources_section(s, preds))
    lines.append(_MEDIA_DISCLAIMER + "\n")
    if anchor_name:
        lines.append(f"本期锚点：{anchor_name}。")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def generate_daily(result: DailyResult, out_path: str | Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    s = result.store

    ev_rows = []
    for eid in result.events:
        ev = s.get(eid)
        if not ev:
            continue
        p = ev.properties
        mentioned = [c.properties.get("name", c.instance_id) for c in s.get_linked(eid, "event_mentions")]
        ev_rows.append(
            f"<tr><td><code>{_e(eid)}</code></td><td>{_e(p['title'])}</td><td>{_e(p['event_type'])}</td>"
            f"<td>{_e(p.get('event_date',''))}</td><td>{_e(p.get('amount_yi') or '—')}</td>"
            f"<td>{_e('、'.join(mentioned))}</td></tr>"
        )

    pred_rows = []
    for pid in result.predictions:
        pr = s.get(pid)
        if not pr:
            continue
        p = pr.properties
        co = s.get(p["company_id"])
        direction = p["direction"]
        pred_rows.append(
            f"<tr><td><code>{_e(pid)}</code></td>"
            f"<td>{_e(co.properties.get('name','') if co else p['company_id'])}"
            f" <span class='muted'>{_e(co.properties.get('ticker','') if co else '')}</span></td>"
            f"<td class='{_DIR_CLS.get(direction,'')}'>{_e(direction)}</td>"
            f"<td>{_e(p['rule_ids'])}</td><td>{_e(p.get('chain_path',''))}</td>"
            f"<td class='muted'>{_e(p.get('narrative',''))}</td></tr>"
        )

    bt_rows = []
    for bt in result.backtests:
        mark = "✅ 命中" if bt["hit"] else "❌ 未中"
        bt_rows.append(f"<tr><td><code>{_e(bt['prediction_id'])}</code></td>"
                       f"<td>{bt['pct']:+.2f}%</td><td>{mark}</td></tr>")

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>产业链传导日报</title><style>{_CSS}</style></head><body>
<h1>AI 算力硬件链 · 传导监测日报</h1>
<p class="muted">本体：icg（KG-Ledger 基座） · LLM：{_e(result.llm_name)} · 审计：{'；'.join(result.notes)}</p>
<p class="banner">影响判断只依据命中规则与图中真实链路（RecordPrediction 动作强制引用规则，禁止无依据判断）；
内容供研究参考，不构成投资建议。</p>

<h2>一、今日入库事件（{len(result.events)}）</h2>
<table><tr><th>事件ID</th><th>标题</th><th>类型</th><th>日期</th><th>金额(亿)</th><th>涉及公司</th></tr>
{"".join(ev_rows) or '<tr><td colspan="6" class="muted">无</td></tr>'}</table>

<h2>二、传导影响判断（{len(result.predictions)}）</h2>
<table><tr><th>判断ID</th><th>标的</th><th>方向</th><th>命中规则</th><th>传导链条</th><th>依据摘要</th></tr>
{"".join(pred_rows) or '<tr><td colspan="6" class="muted">无</td></tr>'}</table>

<h2>三、回测结果（{len(result.backtests)}）</h2>
<table><tr><th>判断ID</th><th>实际涨跌幅</th><th>结果</th></tr>
{"".join(bt_rows) or '<tr><td colspan="3" class="muted">无（缺价格数据，见 README 回测一节）</td></tr>'}</table>

<h2>四、规则命中明细（{len(result.hits)}）</h2>
<table><tr><th>规则</th><th>标的</th><th>说明</th></tr>
{"".join(f"<tr><td>{_e(h.rule_id)}</td><td><code>{_e(h.subject_id)}</code></td><td>{_e(h.summary)}</td></tr>" for h in result.hits)}
</table>
</body></html>"""
    out_path.write_text(doc, encoding="utf-8")
    return out_path
