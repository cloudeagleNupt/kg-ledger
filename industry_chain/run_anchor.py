"""锚点模式：以示例新材（999806）为中心的公告监测与传导预测。

    python run_anchor.py [--days 10] [--price-days 20]

监控范围：锚点 + 自我中心网络（MLCC 厂、消费电子模组、基膜供应、同业）。
"""

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.anchor_data import ANCHOR_COMPANIES, ANCHOR_ID, ANCHOR_NAME  # noqa: E402
from icg.fetch_prices import fetch_prices  # noqa: E402
from icg.fetch_real import fetch_by_companies  # noqa: E402
from icg.fetch_irm import fetch_irm  # noqa: E402
from icg.pipeline import DailyPipeline, cumulative_stats  # noqa: E402
from icg.report import generate_article_html, generate_daily, generate_media  # noqa: E402

STORE = PKG_ROOT / "data" / "anchor_store.db"


def _load_bench(csv_path: Path) -> dict:
    bench = {}
    if Path(csv_path).is_file():
        with open(csv_path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["ticker"] == "SH000300":
                    bench[r["date"]] = float(r["pct_change"])
    return bench


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--price-days", type=int, default=20)
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--kb", default=str(PKG_ROOT / "kb_anchor"),
                    help="知识库目录（默认 kb_anchor；传 'none' 关闭）")
    args = ap.parse_args()

    print(f"锚点：{ANCHOR_NAME}（{ANCHOR_ID[1:]}） · 监控 {len(ANCHOR_COMPANIES)} 家公司（含自我中心网络）")
    from icg.report import disclosure_deadline_note
    print(disclosure_deadline_note())
    if not args.no_fetch:
        files = fetch_by_companies(PKG_ROOT / "data" / "events_anchor", days=args.days,
                                   companies=ANCHOR_COMPANIES)
        print(f"公告拉取：新增 {len(files)} 条")
        irm_files = fetch_irm(PKG_ROOT / "data" / "events_anchor", ANCHOR_COMPANIES, days=args.days)
        print(f"互动易拉取：新增 {len(irm_files)} 条")
        n = fetch_prices(PKG_ROOT / "data" / "prices_anchor.csv", days=args.price_days,
                         companies=ANCHOR_COMPANIES)
        print(f"行情更新：{n} 行")

    kb_dir = None if args.kb.lower() == "none" else args.kb
    pipe = DailyPipeline(store_path=STORE, anchor=True, kb_dir=kb_dir)
    r = pipe.run(PKG_ROOT / "data" / "events_anchor", PKG_ROOT / "data" / "prices_anchor.csv")

    # 1 研究服务接线：当日新判断自动建研究任务（RECEIVED 态，幂等）
    try:
        from icg.research import ResearchTaskStore
        rts = ResearchTaskStore(STORE.parent / "research.db")
        created_n = 0
        for pr in pipe.store.search("Prediction"):  # 幂等：存量回填与新判断并轨（老任务 create 返回 False）
            p = pr.properties
            if p.get("is_duplicate"):
                continue
            ev = pipe.store.get(p["event_id"])
            ed = ev.properties.get("event_date", "") if ev else ""
            period = (f"{ed[:4]}Q{(int(ed[5:7]) - 1) // 3 + 1}" if len(ed) >= 7 else "")
            if rts.create(f"RT-{pr.instance_id}", pr.instance_id, p["event_id"], p["company_id"],
                          period or "unknown"):
                created_n += 1
        print(f"研究任务：库内共 {len(rts.list_by_status('RECEIVED')) + len(rts.list_by_status('TASK_CREATED')) + len(rts.list_by_status('CONTEXT_READY')) + len(rts.list_by_status('RUNNING')) + len(rts.list_by_status('WAITING_REVIEW')) + len(rts.list_by_status('SUCCEEDED'))} 条（本批新建 {created_n}）")
    except Exception as e:
        print(f"  [research] 自动建任务失败（不阻塞）: {e}")

    # 研究任务日常流转：RECEIVED → CONTEXT_READY → WAITING_REVIEW 批量推进
    try:
        from aml.llm import default_client
        from icg.research import ResearchTaskStore
        from tools_research_daily import advance
        _rts = ResearchTaskStore(STORE.parent / "research.db")
        _st = advance(pipe.store, _rts, llm=default_client(), limit=10)
        print(f"研究流转：上下文 {_st['context_built']}（缺数 {_st['waiting_data']}）"
              f" · 工作流 {_st['workflowed']}（失败 {_st['failed']}）"
              f" · 待审核队列 {len(_rts.list_by_status('WAITING_REVIEW'))} 条")
    except Exception as e:
        print(f"  [research] 日常流转失败（不阻塞）: {e}")

    print(f"\n=== 当日跑批 ===")
    print(f"入库事件 {len(r.events)} 条 · 规则命中 {len(r.hits)} 条 · 新判断 {len(r.predictions)} 条")
    for h in r.hits:
        print(f"  {h.summary}")

    c = cumulative_stats(pipe.store, _load_bench(PKG_ROOT / "data" / "prices_anchor.csv"))
    if c["total"]:
        print(f"\n累计回测：{c['total']} 条 · 命中 {c['hits']} · 命中率 {c['hits']/c['total']:.1%}"
              + (f"（排除重复 {c['duplicates_excluded']} 条）" if c["duplicates_excluded"] else ""))
        for hz, (h, t) in c["by_horizon"].items():
            print(f"  窗口 {hz}: {h}/{t} = {h/t:.0%}")
        ph, pt = c["primary"]
        if pt:
            print(f"  主考核口径（资本运作/风险→T+1，业绩/传导→T+5）: {ph}/{pt} = {ph/pt:.0%}")
        ch, ct = c["cluster"]
        if ct:
            print(f"  按事件簇去重: {ch}/{ct} = {ch/ct:.0%}")
        rw, rn = c["rel"]
        if rn:
            print(f"  相对沪深300胜率: {rw}/{rn} = {rw/rn:.0%}")
        ro, rt = c["risk_off"]
        nh, nt = c["normal_day"]
        if nt:
            line = f"  非普跌日口径: {nh}/{nt} = {nh/nt:.0%}"
            if rt:
                line += f"（普跌日另计 {ro}/{rt} = {ro/rt:.0%}）"
            print(line)
    else:
        print("\n累计回测：暂无（T+1 行情未到期）")
    ok, n = r.audit.verify_chain()
    print(f"审计链：{'通过' if ok else '断裂'}（{n} 条）")
    # 3 触发线即时告警：质押新公告不等晨报，即时留档+提醒（详见 icg/alerts.py）
    try:
        from icg.alerts import check_checklist_transitions, check_pledge_events
        check_pledge_events(pipe.store)
        check_checklist_transitions(Path(kb_dir) / "observations" / "2026Q4_checklist.md") if kb_dir else None
    except Exception as e:
        print(f"  [alerts] 触发线检查失败（不阻塞）: {e}")
    # 11 备份：单文件 SQLite 是单点，每日跑批后自动留带日期副本
    import shutil
    backup = STORE.parent / "backups" / f"{STORE.stem}_{datetime.now().strftime('%Y%m%d')}.db"
    backup.parent.mkdir(exist_ok=True)
    shutil.copyfile(STORE, backup)
    day = datetime.now().strftime("%Y%m%d")
    out = generate_daily(r, PKG_ROOT / "output" / f"anchor_report_{day}.html")
    print(f"日报：{out}")
    media = generate_media(r, PKG_ROOT / "output" / f"media_anchor_{day}.md",
                           anchor_id=ANCHOR_ID, anchor_name=ANCHOR_NAME, llm=pipe.llm)
    print(f"自媒体简报（公开脱敏版）：{media}")
    article = generate_article_html(r, PKG_ROOT / "output" / f"article_anchor_{day}.html",
                                    anchor_id=ANCHOR_ID, anchor_name=ANCHOR_NAME, llm=pipe.llm,
                                    checklist_path=PKG_ROOT / "kb_anchor" / "observations" / "2026Q4_checklist.md")
    print(f"每日可发布文案（HTML）：{article}")
    # 12 静态主页快照：项目根 index.html（file:// 双击可开；失败不阻塞跑批）
    try:
        import serve_portal
        serve_portal.dump_index(PKG_ROOT.parent / "index.html")
        print("主页快照：index.html")
    except Exception as e:
        print(f"  [index] 主页快照失败（不阻塞）: {e}")
    # 13 估值快照（腾讯行情+定期报告股东户数）：审核台"股价预期影响"推理输入
    try:
        from icg.fetch_valuation import fetch_valuation
        from icg.user_pool import as_company_tuples
        vv = fetch_valuation(PKG_ROOT / "data" / "valuation.json",
                             companies=ANCHOR_COMPANIES + as_company_tuples(),
                             events_dirs=[PKG_ROOT / "data" / "events_anchor"])
        print(f"估值快照：{len(vv)} 只")
    except Exception as e:
        print(f"  [valuation] 估值快照失败（不阻塞）: {e}")
    # 14 资金面+技术面快照（新浪资金流向/腾讯日K）：门户 /stock 股价分析数据底座
    try:
        from icg.fetch_moneyflow import update_moneyflow
        from icg.user_pool import as_company_tuples
        mn = update_moneyflow(PKG_ROOT / "data" / "moneyflow.json",
                              ANCHOR_COMPANIES + as_company_tuples())
        print(f"资金面快照：{mn} 只")
    except Exception as e:
        print(f"  [moneyflow] 资金面快照失败（不阻塞）: {e}")
    # 14.5 市场上下文（创业板指 + 两条产业链篮子）：大盘/行业热度门的数据底座
    try:
        from icg.market_ctx import build_market_ctx
        from icg.fetch_moneyflow import load_moneyflow
        _anchor_tks = {t for _, _, t, _, _, listed in ANCHOR_COMPANIES if listed and t}
        mc = build_market_ctx(PKG_ROOT / "data" / "market_ctx.json",
                              load_moneyflow(PKG_ROOT / "data" / "moneyflow.json"),
                              _anchor_tks)
        print(f"市场上下文：创业板 {len(mc['chinext'])} 天 · 材料篮 {len(mc['basket_anchor'])} 天")
    except Exception as e:
        print(f"  [market_ctx] 市场上下文失败（不阻塞）: {e}")
    # 14.6 自定义告警线判定（用户规则 × 最新快照）：命中即出告警文件
    try:
        from icg.alert_rules import eval_rules, metric_label
        from icg.alerts import emit_alert
        from icg.fetch_moneyflow import load_moneyflow
        trig = eval_rules(load_moneyflow(PKG_ROOT / "data" / "moneyflow.json"))
        for t in trig:
            r = t["rule"]
            emit_alert("user_rule",
                       f"{t['name']}（{r['ticker']}）{metric_label(r['metric'])} "
                       f"{'≥' if r['op'] == '>=' else '≤'} {r['value']}",
                       f"规则 {r['id']}：{t['date']} 实际 {t['actual']}（备注：{r.get('note', '') or '—'}）")
        if trig:
            print(f"自定义告警线：命中 {len(trig)} 条")
    except Exception as e:
        print(f"  [alert_rules] 自定义告警线失败（不阻塞）: {e}")
    # 15 资金流向预测台账：结算昨日待定预测 → 出具次日预测（自学习权重，无前视）
    try:
        from icg.fetch_moneyflow import load_moneyflow
        from icg.flow_forecast import update_ledger
        mf = load_moneyflow(PKG_ROOT / "data" / "moneyflow.json")
        for tk, ent in mf.items():
            if ent.get("flow"):
                update_ledger(PKG_ROOT / "data" / "flow_forecast.json", tk, ent["flow"])
        print(f"流向预测台账：{len(mf)} 只")
    except Exception as e:
        print(f"  [forecast] 流向预测台账失败（不阻塞）: {e}")
    # 16 自选池图谱管线（Phase 2）：池非空时续跑（公告增量 → 入库 → 判断 → 回测）
    try:
        from icg.user_pool import as_company_tuples
        if as_company_tuples():
            import subprocess
            subprocess.run(
                [sys.executable, str(PKG_ROOT / "run_pool.py"), "--days", "3",
                 "--price-days", "30"],
                cwd=str(PKG_ROOT), check=False, timeout=900)
        else:
            print("自选池图谱：池为空，跳过")
    except Exception as e:
        print(f"  [pool] 自选池管线失败（不阻塞）: {e}")


if __name__ == "__main__":
    main()
