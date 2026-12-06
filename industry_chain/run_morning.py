"""连续预测 · 每日晨跑（约 7 点）：拉取公告与行情 → 跑批 → 当日与累计统计。

    python run_morning.py                 # 拉取近 2 天（重叠去重），近 10 天行情
    python run_morning.py --days 3 --price-days 20

持久化：图谱与判断存在 data/icg_store.db（跨天累计，回测随行情到期自动补齐）。
"""

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.fetch_prices import fetch_prices  # noqa: E402
from icg.fetch_real import fetch_by_companies  # noqa: E402
from icg.pipeline import DailyPipeline, cumulative_stats  # noqa: E402
from icg.report import generate_daily  # noqa: E402

STORE = PKG_ROOT / "data" / "icg_store.db"


def _load_bench(csv_path: Path) -> dict:
    """沪深300 基准涨跌幅（A3 大盘剥离用）。"""
    bench = {}
    if Path(csv_path).is_file():
        with open(csv_path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["ticker"] == "SH000300":
                    bench[r["date"]] = float(r["pct_change"])
    return bench


def _cumulative(pipe: DailyPipeline) -> dict:
    return cumulative_stats(pipe.store, _load_bench(PKG_ROOT / "data" / "prices.csv"))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=2, help="拉取近 N 天公告（重叠去重）")
    ap.add_argument("--price-days", type=int, default=10, help="拉取近 N 天行情")
    ap.add_argument("--no-fetch", action="store_true", help="跳过拉取，只跑批")
    args = ap.parse_args()

    if not args.no_fetch:
        files = fetch_by_companies(PKG_ROOT / "data" / "events", days=args.days)
        print(f"公告拉取：新增 {len(files)} 条（近 {args.days} 天，已去重）")
        n = fetch_prices(PKG_ROOT / "data" / "prices.csv", days=args.price_days)
        print(f"行情更新：{n} 行")

    pipe = DailyPipeline(store_path=STORE)
    r = pipe.run(PKG_ROOT / "data" / "events", PKG_ROOT / "data" / "prices.csv")

    # 研究服务接线：判断自动建研究任务（幂等，存量回填与新判断并轨；与 run_anchor 对称）
    try:
        from icg.research import ResearchTaskStore
        rts = ResearchTaskStore(STORE.parent / "research.db")
        created_n = 0
        for pr in pipe.store.search("Prediction"):
            p = pr.properties
            if p.get("is_duplicate"):
                continue
            ev = pipe.store.get(p["event_id"])
            ed = ev.properties.get("event_date", "") if ev else ""
            period = (f"{ed[:4]}Q{(int(ed[5:7]) - 1) // 3 + 1}" if len(ed) >= 7 else "")
            if rts.create(f"RT-{pr.instance_id}", pr.instance_id, p["event_id"], p["company_id"],
                          period or "unknown"):
                created_n += 1
        if created_n:
            print(f"研究任务：新建 {created_n} 条（幂等回填）")
    except Exception as e:
        print(f"  [research] 自动建任务失败（不阻塞）: {e}")

    print(f"\n=== 当日跑批 ===")
    print(f"入库事件 {len(r.events)} 条 · 规则命中 {len(r.hits)} 条 · 新判断 {len(r.predictions)} 条")
    for h in r.hits:
        print(f"  {h.summary}")

    c = _cumulative(pipe)
    print(f"\n=== 累计回测（含历史） ===")
    if c["total"]:
        print(f"全量双窗 {c['total']} 条 · 命中 {c['hits']} · 命中率 {c['hits']/c['total']:.1%}"
              + (f"（另排除重复判断 {c['duplicates_excluded']} 条）" if c["duplicates_excluded"] else ""))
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
        for rid, (h, t) in c["by_rule"].items():
            print(f"  规则 {rid}: {h}/{t} = {h/t:.0%}")
        for d, (h, t) in c["by_dir"].items():
            print(f"  {d}: {h}/{t} = {h/t:.0%}")
    else:
        print("暂无可回测判断（T+1 行情未到期）")
    ok, n = r.audit.verify_chain()
    print(f"审计链：{'通过' if ok else '断裂'}（{n} 条）")
    # 11 备份：单文件 SQLite 是单点，每日跑批后自动留带日期副本
    import shutil
    backup = STORE.parent / "backups" / f"{STORE.stem}_{datetime.now().strftime('%Y%m%d')}.db"
    backup.parent.mkdir(exist_ok=True)
    shutil.copyfile(STORE, backup)
    day = datetime.now().strftime("%Y%m%d")
    out = generate_daily(r, PKG_ROOT / "output" / f"daily_report_{day}.html")
    print(f"日报：{out}")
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
        from icg.seed_data import COMPANIES
        from icg.user_pool import as_company_tuples
        vv = fetch_valuation(PKG_ROOT / "data" / "valuation.json",
                             companies=COMPANIES + as_company_tuples(),
                             events_dirs=[PKG_ROOT / "data" / "events"])
        print(f"估值快照：{len(vv)} 只")
    except Exception as e:
        print(f"  [valuation] 估值快照失败（不阻塞）: {e}")
    # 14 资金面+技术面快照（新浪资金流向/腾讯日K）：门户 /stock 股价分析数据底座
    try:
        from icg.fetch_moneyflow import update_moneyflow
        from icg.seed_data import COMPANIES
        from icg.user_pool import as_company_tuples
        mn = update_moneyflow(PKG_ROOT / "data" / "moneyflow.json",
                              COMPANIES + as_company_tuples())
        print(f"资金面快照：{mn} 只")
    except Exception as e:
        print(f"  [moneyflow] 资金面快照失败（不阻塞）: {e}")


if __name__ == "__main__":
    main()
