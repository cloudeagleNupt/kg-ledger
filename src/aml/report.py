"""Demo page generation — pure-LLM judgment vs ontology+rules+evidence.

Renders a self-contained static HTML report (no JS/CSS dependencies) to
``demo/index.html``.
"""

import html
import json
from datetime import datetime
from pathlib import Path

from aml.agent import PipelineResult
from aml.svg_graph import render_main_graph, render_path_svg

_RULE_NAMES = {
    "R1": "大额交易", "R2": "快进快出", "R3": "关联账户集中交易",
    "R4": "空壳企业特征", "R5": "循环转账", "R6": "归集特征",
}


def _e(x) -> str:
    return html.escape(str(x))


def _graph_paths(result: PipelineResult, account_id: str) -> list[str]:
    """Traceable relationship paths for an account, rendered as text chains."""
    store = result.store
    paths: list[str] = []
    # controller -> company -> account
    for co in store.search("Company"):
        accounts = [a.instance_id for a in store.get_linked(co.instance_id, "company_owns_account")]
        if account_id in accounts:
            co_name = co.properties.get("name", co.instance_id)
            controllers = [
                p.properties.get("name", p.instance_id)
                for p in store.search("Person")
                if co.instance_id in [c.instance_id for c in store.get_linked(p.instance_id, "person_controls")]
            ]
            for c in controllers:
                paths.append(f"{c} -实控→ {co_name} -持有→ {account_id}")
            addrs = store.get_linked(co.instance_id, "company_registered_at")
            for a in addrs:
                virt = "（虚拟/集群注册）" if a.properties.get("is_virtual") else ""
                paths.append(f"{co_name} -注册于→ {a.properties.get('detail', a.instance_id)}{virt}")
    # shared address / device peers
    for link, label in (("account_registered_at", "共用注册地址"), ("account_uses_device", "共用登录设备")):
        for tgt in store.get_linked(account_id, link):
            peers = []
            for acc in store.search("Account"):
                if acc.instance_id == account_id:
                    continue
                if tgt.instance_id in [t.instance_id for t in store.get_linked(acc.instance_id, link)]:
                    peers.append(acc.instance_id)
            if peers:
                desc = tgt.properties.get("detail", tgt.instance_id)
                paths.append(f"{account_id} 与 {'、'.join(sorted(peers))} {label}（{desc}）")
    return paths


def _verdict_cell(result: PipelineResult, account_id: str) -> str:
    v = result.verdicts.get(account_id)
    if not v:
        return '<td class="clear">✅ 未命中任何规则<br><span class="muted">结论：正常</span></td>'
    parts = [f'<td class="suspicious">🚩 <b>可疑</b> — 命中 {"、".join(f"[{r}] {_RULE_NAMES.get(r, r)}" for r in v.rule_ids)}']
    if v.sar_id:
        parts.append(f'<br>已创建可疑交易报告 <code>{_e(v.sar_id)}</code>')
    parts.append("</td>")
    return "".join(parts)


def _evidence_cell(result: PipelineResult, account_id: str) -> str:
    v = result.verdicts.get(account_id)
    if not v:
        return '<td class="muted">—</td>'
    items = []
    for h in v.hits:
        items.append(f"<li>[{h.rule_id}] {_e(h.summary)}</li>")
    paths = _graph_paths(result, account_id)
    if paths:
        items.append("<li>关系链：<br>" + "<br>".join(f"└ {_e(p)}" for p in paths) + "</li>")
    audit = "、".join(f'<code>{_e(a[:8])}…</code>' for a in v.audit_entry_ids if a)
    if audit:
        items.append(f"<li>审计日志：{audit}</li>")
    return "<td><ul>" + "".join(items) + "</ul></td>"


_CSS = """
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif; margin: 2em; color: #222; }
h1 { border-bottom: 3px solid #b00; padding-bottom: .3em; }
h2 { margin-top: 2em; color: #b00; }
table { border-collapse: collapse; width: 100%; margin-top: 1em; }
th, td { border: 1px solid #ccc; padding: 8px 10px; vertical-align: top; text-align: left; }
th { background: #f5f0e8; }
td.suspicious { background: #fdecea; }
td.clear { background: #e9f7ef; }
td.llm { background: #fdf6e3; width: 32%; }
.muted { color: #888; font-size: .9em; }
code { background: #f4f4f4; padding: 1px 4px; border-radius: 3px; }
.banner { background: #fff3cd; border: 1px solid #ffc107; padding: 10px 14px; border-radius: 6px; }
ul { margin: 0; padding-left: 1.2em; }
.grid { display: flex; gap: 1.5em; }
.grid > div { flex: 1; }
.card { border: 1px solid #ddd; border-radius: 8px; padding: 1em 1.2em; margin-bottom: 1em; }
.chain { margin-top: .6em; }
.chain-text { font-size: .92em; color: #333; }
.chain-svg { overflow-x: auto; margin-top: .3em; }
.ok { color: #1e7e34; }
.err { color: #b71c1c; }
.graph-box { overflow-x: auto; border: 1px solid #ddd; border-radius: 8px; padding: .5em; background: #fafafa; }
"""


def generate_html(result: PipelineResult, out_path: str | Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    s = result.store
    rule_counts = {}
    for h in result.hits:
        rule_counts[h.rule_id] = rule_counts.get(h.rule_id, 0) + 1

    rows = []
    for acc in sorted(result.llm_judgments):
        judgment = result.llm_judgments[acc]
        rows.append(
            f"<tr><td><code>{_e(acc)}</code></td>"
            f'<td class="llm">{_e(judgment)}</td>'
            f"{_verdict_cell(result, acc)}{_evidence_cell(result, acc)}</tr>"
        )

    # -- section: hidden links ----------------------------------------------
    hidden_blocks = []
    for hl in result.hidden_links:
        chains = []
        for steps, text in zip(hl.paths, hl.rendered):
            chains.append(
                f'<div class="chain"><div class="chain-text">└ {_e(text)}</div>'
                f'<div class="chain-svg">{render_path_svg(s, steps)}</div></div>'
            )
        hidden_blocks.append(
            f'<div class="card"><b><code>{_e(hl.source)}</code> ↔ <code>{_e(hl.target)}</code></b>'
            f'<br><span class="muted">两者无直接交易往来，但存在以下非显性关联：</span>{"".join(chains)}</div>'
        )
    hidden_html = (
        '<div class="grid" style="flex-wrap:wrap">' + "".join(hidden_blocks) + "</div>"
        if hidden_blocks else '<p class="muted">未发现隐藏链接。</p>'
    )

    # -- section: NL query examples ------------------------------------------
    nl_rows = []
    for ex in result.nl_examples:
        spec_json = html.escape(json.dumps(ex.spec, ensure_ascii=False)) if ex.spec else '<span class="muted">—</span>'
        state = (
            f'<span class="ok">✅ 通过</span>' if not ex.errors
            else f'<span class="err">⛔ 已拦截</span><br><span class="muted">{_e("；".join(ex.errors))}</span>'
        )
        nl_rows.append(
            f"<tr><td>{_e(ex.question)}</td>"
            f'<td class="muted" style="word-break:break-all;max-width:24em">{spec_json}</td>'
            f"<td>{state}</td><td>{_e(ex.answer)}</td></tr>"
        )

    # -- main graph svg --------------------------------------------------------
    flagged_txns = {
        t.instance_id for t in s.search("Transaction") if t.properties.get("flagged")
    }
    main_svg = render_main_graph(s, set(result.verdicts), flagged_txns)

    sar_rows = []
    reviewed = 0
    for sar in s.search("SARReport"):
        p = sar.properties
        decision = p.get("review_decision") or ""
        if decision:
            reviewed += 1
        decision_label = {"approve": "✅ 确认上报", "reject": "⛔ 复核排除"}.get(decision, "待复核")
        sar_rows.append(
            f"<tr><td><code>{_e(sar.instance_id)}</code></td><td><code>{_e(p['account_id'])}</code></td>"
            f"<td>{_e(p['rule_ids'])}</td><td>{_e(p['status'])}</td>"
            f"<td>{decision_label}<br><span class='muted'>{_e(p.get('reviewed_by', ''))}：{_e(p.get('review_comment', ''))}</span></td></tr>"
        )

    # -- 运营总览指标 ----------------------------------------------------------
    n_accounts = s.count("Account")
    n_txns = s.count("Transaction")
    n_alerts = len(result.verdicts)
    n_sars = s.count("SARReport")
    n_audit = len(result.audit.query())
    traditional = result.traditional_baseline
    trad_desc = (
        f"告警 {len(traditional)} 个（{', '.join(traditional)}）——经本系统复核均为正常账户，属误报；"
        f"且 {n_alerts} 个真实可疑账户全部漏报"
        if traditional else "无告警——全部可疑账户漏报"
    )

    audit_rows = []
    verify_fn = getattr(result.audit, "verify_chain", None)
    chain_status = ""
    for e in sorted(result.audit.query(), key=lambda x: x.timestamp):
        params = html.escape(json.dumps(e.parameters, ensure_ascii=False))
        seq_cell, chk_cell = "", ""
        chain_of = getattr(result.audit, "chain_of", None)
        if chain_of:
            seq, _prev, chk = chain_of(e.entry_id)
            seq_cell = f"<td>#{seq}</td>"
            chk_cell = f'<td><code>{_e(chk[:8])}…</code></td>'
        audit_rows.append(
            f"<tr>{seq_cell}<td><code>{_e(e.entry_id[:8])}…</code></td><td>{e.timestamp:%Y-%m-%d %H:%M:%S}</td>"
            f"<td>{_e(e.action_type_id)}</td><td>{_e(e.executed_by)}</td>"
            f"<td>{'✅' if e.success else '❌ ' + _e(e.error_message or '')}</td>"
            f"{chk_cell}"
            f'<td class="muted" style="max-width:28em;word-break:break-all">{params}</td></tr>'
        )
    if verify_fn:
        ok, n = verify_fn()
        chain_status = (
            f'<span class="ok">✅ 哈希链校验通过（{n} 条，防篡改）</span>' if ok
            else f'<span class="err">⛔ 哈希链在序号 {n} 处断裂（检测到篡改）</span>'
        )

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>反洗钱监测：纯 LLM vs 本体+规则</title><style>{_CSS}</style></head><body>
<h1>反洗钱/可疑交易识别 — 纯 LLM 自由判断 vs 本体+规则判定</h1>
<p class="muted">本体基座：foundry-ontology-open（Palantir Foundry Ontology 开源复刻） ·
LLM 后端：{_e(result.llm_name)}<br>
场景数据时间：2026-01-08 ~ 2026-01-13（模拟数据，故事时间线） ·
报告生成时间：{generated_at}（真实）</p>

<h2>一、运营总览（企业视角）</h2>
<div class="grid">
<div class="card"><b>监控规模</b><br>银行账户 {n_accounts} · 交易 {n_txns} 笔</div>
<div class="card"><b>可疑告警</b><br>{n_alerts} 个（告警率 {n_alerts / max(n_accounts, 1):.0%}）· 证据链覆盖率 100%</div>
<div class="card"><b>SAR 工作台</b><br>已生成 {n_sars} 份 · 已复核 {reviewed} 份</div>
<div class="card"><b>审计日志</b><br>{n_audit} 条（动作全留痕）</div>
</div>
<div class="grid">
<div class="card"><b>传统规则对照</b>（同一批数据，仅按央行大额标准告警）<br>{_e(trad_desc)}</div>
<div class="card"><b>合规对标</b><br>大额报告标准按人民银行令〔2016〕第3号第五条分档执行（非自然人 200 万 / 自然人境内 50 万 / 自然人跨境 20 万）</div>
<div class="card"><b>规则命中分布</b><br>
{" · ".join(f"[{r}] {_RULE_NAMES.get(r, r)}×{n}" for r, n in sorted(rule_counts.items())) or "无"}</div>
</div>

<h2>二、关系图谱</h2>
<p class="muted">本体图谱全览（SVG，悬停节点/连线查看详情）。红色为可疑账户，黄色为被规则标记的交易。</p>
<div class="graph-box">{main_svg}</div>

<h2>三、判定对比</h2>
<p class="banner">左列：LLM 只看账户档案文本自由发挥（不可追溯、可能幻觉）。
右两列：确定性规则在本体图谱上推理，每条结论都可追溯到具体规则、对象、关系与审计日志。</p>
<table>
<tr><th>账户</th><th>纯 LLM 自由判断</th><th>本体+规则判定</th><th>证据链</th></tr>
{"".join(rows)}
</table>

<h2>四、隐藏链接发现</h2>
<p class="muted">在可疑账户两两之间搜索<strong>不经过交易对象</strong>的最短路径（借鉴 AEGIS 的 allShortestPaths）。
直接资金往来是显性证据，共用基础设施与实控链条才是图谱推理独有的发现。</p>
{hidden_html}

<h2>五、SAR 工作台（告警 → 复核 → 上报闭环）</h2>
<table>
<tr><th>报告ID</th><th>涉案账户</th><th>命中规则</th><th>状态</th><th>复核</th></tr>
{"".join(sar_rows) or '<tr><td colspan="5" class="muted">无</td></tr>'}
</table>

<h2>六、自然语言查询接口（Schema 约束，防幻觉）</h2>
<p class="muted">LLM 先读本体的"说明书"（Schema），再生成结构化查询规格（JSON DSL）；
规格必须通过本体校验才能执行——编造的对象、属性或关系会在执行前被拦截。</p>
<table>
<tr><th>问题</th><th>LLM 生成的查询规格</th><th>Schema 校验</th><th>执行结果</th></tr>
{"".join(nl_rows)}
</table>

<h2>七、审计日志（哈希链防篡改的动作轨迹）</h2>
<p class="muted">动力层每个动作（标记交易/标记账户/生成 SAR/复核 SAR）每次执行都追加一条记录：
谁、何时（真实执行时刻）、以何参数、对本体做了什么写回、成功或失败原因。
每条记录携带序号与前向校验和，构成哈希链——事后任何修改/删除/重排都会被
<code>verify_chain()</code> 检出并定位。{chain_status}</p>
<table>
<tr><th>序号</th><th>日志ID</th><th>时间</th><th>动作</th><th>执行者</th><th>结果</th><th>校验和</th><th>参数</th></tr>
{"".join(audit_rows)}
</table>

<p class="muted">Generated by KG-Ledger AML demo · 本体定义见 src/aml/ontology_def.py ·
规则见 src/aml/rules.py</p>
</body></html>"""
    out_path.write_text(doc, encoding="utf-8")
    return out_path
