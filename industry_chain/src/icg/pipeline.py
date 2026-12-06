"""每日流水线：种子图谱 → 事件接入 → 规则传导 → 影响判断（审计） → 回测 → 日报。"""

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from aml.audit_chain import HashChainedAuditLog
from aml.llm import LLMClient, default_client
from foundry_ontology.engine.action_executor import ActionExecutor
from foundry_ontology.engine.object_store import ObjectStore

from icg import ingest
from icg.anchor_data import load_anchor
from icg.kb_loader import KeywordRulesFromKb, load_kb_graph
from icg.ontology_def import build_ontology
from icg.rules import ALL_RULES, RuleHit
from icg.seed_data import load_seed

ANALYST = "industry_agent"
ROLE = ["industry_analyst"]

# A1 事件类型标签与考核窗口（证据：回购脉冲型 T+1 见顶回吐 vs 业绩蓄力型 T+5 兑现）
_EVENT_TAGS = {
    "资本运作": ["回购", "增持", "收购", "发行股份", "定增", "购买资产"],   # 脉冲型，T+1 考核
    "业绩": ["业绩预告", "业绩快报", "季度报告", "年度报告", "半年度报告"],  # 蓄力型，T+5 考核
    "风险": ["减持", "诉讼", "处罚", "立案", "警示函", "质押"],              # 情绪冲击，T+1 考核
}
_TAG_WINDOW = {"资本运作": "T+1", "业绩": "T+5", "风险": "T+1", "传导": "T+5"}


def _event_tag(rule_ids: str, narrative: str) -> str:
    """判断的事件类型标签：先看规则，再看叙述关键词，默认传导。"""
    if "R4" in rule_ids or "KB-R05" in rule_ids:
        return "业绩"
    if "R5" in rule_ids or "KB-R02" in rule_ids:
        return "风险"
    if "KB-R03" in rule_ids:
        return "资本运作"
    for tag, kws in _EVENT_TAGS.items():
        if any(k in narrative for k in kws):
            return tag
    return "传导"


def _tag_window(tag: str) -> str:
    return _TAG_WINDOW.get(tag, "T+1")


_STAGE_WORDS = re.compile(r"进展|完成结果|完成|结果|首次|第[一二三四五六七八九十0-9]+期|方案|报告书|实施完毕|期限届满|暨.*$")


def _cluster_key(store, pred) -> tuple[str, str]:
    """A2 事件簇键：同公司 + 去阶段词/渠道前缀的归一化标题（同一回购的连续剧归一簇）。"""
    ev = store.get(pred.properties.get("event_id", ""))
    title = ev.properties.get("title", "") if ev else ""
    names = {c.properties.get("name", "") for c in store.search("Company")} - {""}
    t = DailyPipeline._norm_title(title, names)
    return pred.properties.get("company_id", ""), _STAGE_WORDS.sub("", t)


def cumulative_stats(store, bench: dict[str, float] | None = None) -> dict:
    """统一回测统计：双窗口全量 + 主考核口径（A1）+ 事件簇口径（A2）+ 相对基准胜率（A3）。"""
    records = []
    dup = 0
    for bt in store.search("BacktestResult"):
        pred = store.get(bt.properties["prediction_id"])
        if not pred:
            continue
        if bt.properties.get("is_duplicate") or pred.properties.get("is_duplicate"):
            dup += 1
            continue
        records.append((pred, bt))

    def _rate(items):
        t = len(items)
        h = sum(1 for b in items if b.properties["hit"])
        return h, t

    by_horizon: dict[str, list] = {}
    by_rule: dict[str, list] = {}
    by_dir: dict[str, list] = {}
    for pred, bt in records:
        hz = bt.properties.get("horizon") or "T+1"
        by_horizon.setdefault(hz, []).append(bt)
        for rid in pred.properties.get("rule_ids", "").split(","):
            if rid:
                by_rule.setdefault(rid, []).append(bt)
        by_dir.setdefault(pred.properties.get("direction", ""), []).append(bt)

    # 主考核口径：每条判断按其事件标签指定窗口取回测（无该窗口记录则跳过，不计入）
    primary_bts = []
    for pred in store.search("Prediction"):
        pp = pred.properties
        if pp.get("is_duplicate") or pp.get("direction") == "中性":
            continue
        tag = pp.get("event_tag") or _event_tag(pp.get("rule_ids", ""), pp.get("narrative", ""))
        want = _tag_window(tag)
        for _, bt in records:
            if bt.properties["prediction_id"] == pred.instance_id and (bt.properties.get("horizon") or "T+1") == want:
                primary_bts.append(bt)
                break

    # 事件簇口径：同簇同窗口只计一次（簇内方向与行情日一致，任取其一）
    seen_cluster = set()
    cluster_bts = []
    for pred, bt in records:
        key = (_cluster_key(store, pred), bt.properties.get("horizon") or "T+1")
        if key in seen_cluster:
            continue
        seen_cluster.add(key)
        cluster_bts.append(bt)

    # 相对基准：方向一致性超额（利好 pct-bench>0；利空 bench-pct>0）
    rel_win = rel_n = 0
    if bench:
        for pred, bt in records:
            d = bt.properties.get("evaluated_at", "")
            if d not in bench:
                continue
            rel_n += 1
            excess = (bt.properties["actual_pct"] - bench[d]) * (1 if pred.properties["direction"] == "利好" else -1)
            rel_win += 1 if excess > 0 else 0

    # H2 非普跌日口径（普跌日命中 16% vs 非普跌日 49%，2026-10-30 验证；打标不剔除，分列展示）
    risk_off_bts = [b for _, b in records if b.properties.get("risk_off_day")]
    normal_bts = [b for _, b in records if not b.properties.get("risk_off_day")]

    return {
        "total": len(records), "hits": sum(1 for _, b in records if b.properties["hit"]),
        "by_horizon": {k: _rate(v) for k, v in sorted(by_horizon.items())},
        "by_rule": {k: _rate(v) for k, v in sorted(by_rule.items())},
        "by_dir": {k: _rate(v) for k, v in sorted(by_dir.items())},
        "primary": _rate(primary_bts),
        "cluster": _rate(cluster_bts),
        "rel": (rel_win, rel_n),
        "risk_off": (sum(1 for b in risk_off_bts if b.properties["hit"]), len(risk_off_bts)),
        "normal_day": (sum(1 for b in normal_bts if b.properties["hit"]), len(normal_bts)),
        "duplicates_excluded": dup,
    }


@dataclass
class DailyResult:
    store: ObjectStore
    audit: HashChainedAuditLog
    events: list[str] = field(default_factory=list)
    hits: list[RuleHit] = field(default_factory=list)
    predictions: list[str] = field(default_factory=list)
    backtests: list[dict] = field(default_factory=list)
    llm_name: str = ""
    notes: list[str] = field(default_factory=list)


class DailyPipeline:
    def __init__(self, llm: LLMClient | None = None, store_path: str | Path | None = None,
                 anchor: bool = False, kb_dir: str | Path | None = None,
                 seed: bool = True) -> None:
        """store_path 跨天持久化；anchor=True 加载锚定网络；kb_dir 加载知识库（图+声明式规则）。
        seed=False 跳过 AI 算力链种子（自选池等独立图谱库只装自己的公司）。"""
        self.ontology = build_ontology()
        self.store = ObjectStore(self.ontology) if store_path is None \
            else ObjectStore(self.ontology, db_path=str(store_path))
        self.audit = HashChainedAuditLog()
        self.executor = ActionExecutor(self.ontology, self.store, self.audit)
        self.llm = llm or default_client()
        if seed:
            load_seed(self.store)
        if anchor:
            load_anchor(self.store)
        self._kb_rule_sets = []
        if kb_dir:
            load_kb_graph(self.store, kb_dir)
            self._kb_rule_sets = [KeywordRulesFromKb(kb_dir)]

    # -- 1. 事件接入 ----------------------------------------------------------

    @staticmethod
    def _norm_title(title: str, names: set[str]) -> str:
        """标题归一化（二级判重）：去渠道前缀、公司名与标点，同事件不同渠道版本归一。

        案例：兆易创新回购进展（"兆易创新关于…" vs "关于…"）、三环/立讯回购进展
        （"海外监管公告 - 关于…" vs "关于…"）曾重复入库并重复产生判断/回测。
        """
        t = title.replace("海外监管公告 - ", "")
        for n in names:
            t = t.replace(n, "")
        return re.sub(r"[\s：:，,（）()《》\-—·\"'（）]", "", t)

    def ingest_events(self, events_dir: str | Path, move_done: bool = True) -> list[str]:
        created = []
        done_dir = Path(events_dir) / "done"
        store_names = {c.properties.get("name", "") for c in self.store.search("Company")} - {""}
        names = store_names
        # 抽取映射：种子库 + 本库公司合并（自选池等独立图谱库的池公司可被命中）
        name_map = dict(ingest.NAME_MAP)
        name_map.update({c.properties.get("name", ""): c.instance_id
                         for c in self.store.search("Company")
                         if c.properties.get("name")})
        # 判重键：归一化标题 + 涉及公司集合 + 事件日间隔 ≤3 天（同事件多渠道重复挂网）。
        # 必须带公司集合——不同公司同日同名公告（如"股东会通知"）不是重复（曾误杀）。
        seen: list[tuple[str, str, frozenset]] = [
            (self._norm_title(e.properties.get("title", ""), names),
             e.properties.get("event_date", ""),
             frozenset(c.instance_id for c in self.store.get_linked(e.instance_id, "event_mentions")))
            for e in self.store.search("Event")
        ]

        def _is_dup(nt: str, date: str, comps: frozenset) -> bool:
            for t0, d0, c0 in seen:
                if t0 != nt or c0 != comps:
                    continue
                try:
                    gap = abs((datetime.strptime(date, "%Y-%m-%d")
                               - datetime.strptime(d0, "%Y-%m-%d")).days)
                except ValueError:
                    gap = 99
                if gap <= 3:
                    return True
            return False

        for f in ingest.iter_pending(events_dir):
            ex = ingest.extract(f.name, f.read_text(encoding="utf-8"), self.llm, name_map)
            nt = self._norm_title(ex.title, names)
            comps = frozenset(ex.mentioned_ids)
            if nt and _is_dup(nt, ex.event_date or "", comps):
                print(f"  去重：同事件已有记录，跳过入库（{ex.title[:40]}）")
                if move_done:
                    done_dir.mkdir(exist_ok=True)
                    target = done_dir / f.name
                    if target.exists():
                        target.unlink()
                    f.rename(target)
                continue
            seen.append((nt, ex.event_date or "", comps))
            # 链外新公司（招股书场景）
            if ex.new_company:
                cid = "NEW-" + ex.new_company["name"][:12]
                if not self.store.get(cid):
                    self.store.create("Company", {
                        "company_id": cid, "name": ex.new_company["name"], "ticker": "",
                        "exchange": "", "sector": ex.sector, "listed": False,
                    }, created_by="llm_extract")
                    for comp in ex.new_company.get("components", []):
                        if self.store.get(comp):
                            self.store.create_link("produces", cid, comp)
                if cid not in ex.mentioned_ids:
                    ex.mentioned_ids.append(cid)

            eid = "EV-" + f.stem
            r = self.executor.execute("IngestEvent", {
                "event_id": eid, "title": ex.title, "event_type": ex.event_type,
                "event_date": ex.event_date or "1970-01-01",
                "amount_yi": ex.amount_yi, "pct_change": ex.pct_change,
                "summary": ex.summary, "source": f.name, "is_demo": ex.is_demo,
                "source_url": ex.source_url,
            }, executed_by=ANALYST)
            if not r.success:
                continue
            for cid in ex.mentioned_ids:
                self.store.create_link("event_mentions", eid, cid)
            if ex.event_type == "tender" and ex.amount_yi:
                tid = "TD-" + f.stem
                self.store.create("Tender", {
                    "tender_id": tid, "title": ex.title, "amount_yi": ex.amount_yi,
                    "tender_date": ex.event_date, "sector": ex.sector, "event_id": eid,
                }, created_by=ANALYST)
                for cid in ex.mentioned_ids:
                    self.store.create_link("tender_issued_by", tid, cid)
            created.append(eid)
            if move_done:
                done_dir.mkdir(exist_ok=True)
                target = done_dir / f.name
                if target.exists():
                    target.unlink()
                f.rename(target)
        return created

    # -- 2. 规则传导 + 影响判断 ------------------------------------------------

    def assess(self) -> tuple[list[RuleHit], list[str]]:
        hits: list[RuleHit] = []
        for rule in ALL_RULES:
            hits.extend(rule.evaluate(self.store))
        for kb_rules in self._kb_rule_sets:  # 知识库声明式规则
            hits.extend(kb_rules.evaluate(self.store))
        pred_ids = []
        # 每个 (事件, 公司) 聚合一条判断
        grouped: dict[tuple[str, str], list[RuleHit]] = {}
        for h in hits:
            ev = h.evidence.get("event_id") or h.evidence.get("tender_id", "")
            grouped.setdefault((ev, h.subject_id), []).append(h)

        # 冲突降级（案例：2026-10-30 示例新材自身业绩利好 vs 永冠传导利空同存）：
        # 同公司同批次方向冲突时，传导臂（全部命中均带 via 的判断）降级为中性观察项
        direct_dirs: dict[str, set] = {}
        candidates = []
        for (ev_id, cid), hs in sorted(grouped.items()):
            direction = "利空" if any(h.direction == "利空" for h in hs) else (
                "利好" if any(h.direction == "利好" for h in hs) else "中性")
            is_transmit = bool(hs) and all(h.evidence.get("via") for h in hs)
            candidates.append((ev_id, cid, hs, direction, is_transmit))
            if not is_transmit and direction != "中性":
                direct_dirs.setdefault(cid, set()).add(direction)
        for ev_id, cid, hs, direction, is_transmit in candidates:
            if (is_transmit and direction != "中性" and cid in direct_dirs
                    and direction not in direct_dirs[cid]):
                direction = "中性"  # 传导臂与直击臂冲突 → 降级为观察项
            rule_ids = ",".join(sorted({h.rule_id for h in hs}))
            narrative = "；".join(h.summary for h in hs)
            chain = " ‖ ".join(h.chain_path for h in hs if h.chain_path)
            pid = f"PR-{ev_id}-{cid}"
            if self.store.get(pid):
                continue
            r = self.executor.execute("RecordPrediction", {
                "prediction_id": pid, "event_id": ev_id or "UNKNOWN", "company_id": cid,
                "rule_ids": rule_ids, "direction": direction, "horizon": "T+1",
                "narrative": narrative, "chain_path": chain,
                "created_at": hs[0].evidence.get("event_date", ""),
                "event_tag": _event_tag(rule_ids, narrative),
            }, executed_by=ANALYST, executed_by_roles=ROLE)
            if r.success:
                pred_ids.append(pid)
                self.store.create_link("prediction_on", pid, cid)
                if self.store.get(ev_id):
                    self.store.create_link("prediction_from", pid, ev_id)
        return hits, pred_ids

    # -- 3. 回测（价格数据齐备时） --------------------------------------------

    def backtest(self, prices_csv: str | Path) -> list[dict]:
        prices = Path(prices_csv)
        if not prices.is_file():
            return []
        by_ticker: dict[str, list[tuple[str, float]]] = {}
        for r in csv.DictReader(open(prices, encoding="utf-8")):
            by_ticker.setdefault(r["ticker"], []).append((r["date"], float(r["pct_change"])))
        for rows in by_ticker.values():
            rows.sort()
        results = []
        for pred in self.store.search("Prediction"):
            p = pred.properties
            ev = self.store.get(p["event_id"])
            co = self.store.get(p["company_id"])
            if not ev or not co or not co.properties.get("ticker"):
                continue
            if ev.properties.get("is_demo"):
                continue  # 演示虚构事件严禁参与真实回测
            if p.get("is_duplicate"):
                continue  # 重复事件产生的判断不参与回测（判重清洗口径）
            ev_date = ev.properties.get("event_date", "")
            if ev_date:
                try:
                    lag = (pred.created_at.date()
                           - datetime.strptime(ev_date, "%Y-%m-%d").date()).days
                except ValueError:
                    lag = 0
                if lag > 7:
                    continue  # 回填事件（入库远晚于事件日）不回测：事后视角不算预测效力
            if p["direction"] == "中性":
                continue  # 中性不做方向性主张，不参与回测命中率
            ticker_rows = by_ticker.get(co.properties["ticker"], [])
            future = [(d, pct) for d, pct in ticker_rows if d > ev_date]
            if not future:
                continue
            # 双窗口：T+1（事件后第 1 个交易日）与 T+5（第 5 个交易日，验证利好类判断的兑现周期）
            # T+20：传导类长故事补考（证据：扩产类兑现周期以年计，V5 复盘条款）
            for n_day, horizon, prefix in ((1, "T+1", "BT-"), (5, "T+5", "BT5-"), (20, "T+20", "BT20-")):
                if len(future) < n_day:
                    continue  # 行情未到期
                key, pct = future[n_day - 1]
                hit = (p["direction"] == "利好" and pct > 0) or (p["direction"] == "利空" and pct < 0)
                bid = prefix + pred.instance_id
                if self.store.get(bid):
                    continue
                # H2 已验证（2026-10-30，108 样本）：普跌日命中 16% vs 非普跌日 49%——打标不剔除
                bench_rows = by_ticker.get("SH000300", [])
                bench_map = dict(bench_rows)
                bench_pct = bench_map.get(key)
                risk_off = bench_pct is not None and bench_pct <= -1.0
                r = self.executor.execute("RecordBacktest", {
                    "backtest_id": bid, "prediction_id": pred.instance_id,
                    "actual_pct": pct, "hit": hit, "horizon": horizon, "evaluated_at": key,
                    "risk_off_day": risk_off,
                }, executed_by=ANALYST, executed_by_roles=ROLE)
                if r.success:
                    self.store.create_link("backtest_of", bid, pred.instance_id)
                    results.append({"prediction_id": pred.instance_id, "pct": pct,
                                    "hit": hit, "horizon": horizon})
        return results

    # -- 全流程 ----------------------------------------------------------------

    def run(self, events_dir: str | Path, prices_csv: str | Path | None = None) -> DailyResult:
        events = self.ingest_events(events_dir)
        hits, preds = self.assess()
        backtests = self.backtest(prices_csv) if prices_csv else []
        ok, n = self.audit.verify_chain()
        return DailyResult(
            store=self.store, audit=self.audit, events=events, hits=hits,
            predictions=preds, backtests=backtests, llm_name=self.llm.name,
            notes=[f"审计链校验：{'通过' if ok else f'断裂@{n}'}（{n} 条）"],
        )
