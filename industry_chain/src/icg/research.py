"""研究服务（research service）骨架：财报事件 → 研究任务状态机。

定位：独立于图谱内核的第三组件（KG-Ledger 管"事"，WB 管"人"，研究服务管"流程"）。
一期只做状态机与持久化：ResearchTask 六态主流程 + 四异常态（计划书 §5.3），
执行器/上下文构建/审核回收后续挂接。存储用独立 research.db，不侵入图谱 store。

幂等：task_id 唯一约束（重复事件重复建任务只会返回 False）；
轨迹：每次迁移写入 history（JSON 数组），可追溯。
"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path

# 状态语义注记（formal/model_check 形式化验证的结构发现）：
# CONTEXT_READY / RUNNING / WAITING_DATA 为 workflow 内部**瞬态**——只存在于
# build()/run() 原子调用内，不作为稳定节点驻留；外部可观察生命周期为
# RECEIVED→TASK_CREATED→WAITING_REVIEW→终态。勿按可驻留状态使用这三个态。
MAIN_FLOW = ["RECEIVED", "TASK_CREATED", "CONTEXT_READY", "RUNNING", "WAITING_REVIEW", "SUCCEEDED"]
EXCEPTIONS = ["IGNORED", "WAITING_DATA", "FAILED", "CANCELLED"]

_TRANSITIONS = {
    "RECEIVED": {"TASK_CREATED", "IGNORED"},
    "TASK_CREATED": {"CONTEXT_READY", "WAITING_DATA", "FAILED", "CANCELLED"},
    "CONTEXT_READY": {"RUNNING", "FAILED", "CANCELLED"},
    "RUNNING": {"WAITING_REVIEW", "FAILED", "CANCELLED"},
    "WAITING_REVIEW": {"SUCCEEDED", "CANCELLED"},
    "WAITING_DATA": {"CONTEXT_READY", "CANCELLED"},
    "FAILED": {"TASK_CREATED", "IGNORED"},   # 有限重试 + 非财报任务重分类（存量无 event_tag 任务）
    "IGNORED": set(), "CANCELLED": set(), "SUCCEEDED": set(),
}


class ResearchTaskStore:
    """研究任务存储与状态机（SQLite 单文件）。"""

    def __init__(self, db_path: str | Path = ":memory:"):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS research_tasks (
                   task_id TEXT PRIMARY KEY,
                   trace_id TEXT, event_id TEXT, object_id TEXT,
                   period TEXT, workflow_version TEXT,
                   status TEXT NOT NULL,
                   history TEXT NOT NULL,
                   created_at TEXT, updated_at TEXT)""")

    def _now(self) -> str:
        return datetime.now().isoformat(timespec="seconds")

    def create(self, task_id: str, trace_id: str, event_id: str, object_id: str,
               period: str, workflow_version: str = "wf-earnings-v1.0") -> bool:
        """创建任务（RECEIVED）。已存在返回 False（幂等）。"""
        if self.get(task_id):
            return False
        now = self._now()
        history = [{"at": now, "to": "RECEIVED", "note": "任务创建"}]
        self.conn.execute(
            "INSERT INTO research_tasks VALUES (?,?,?,?,?,?,?,?,?,?)",
            (task_id, trace_id, event_id, object_id, period, workflow_version,
             "RECEIVED", json.dumps(history, ensure_ascii=False), now, now))
        self.conn.commit()
        return True

    def transition(self, task_id: str, to_state: str, note: str = "") -> bool:
        """状态迁移；非法迁移返回 False（不静默放行）。"""
        row = self.get(task_id)
        if not row:
            return False
        cur = row["status"]
        if to_state not in _TRANSITIONS.get(cur, set()):
            return False
        history = json.loads(row["history"])
        history.append({"at": self._now(), "from": cur, "to": to_state, "note": note})
        self.conn.execute(
            "UPDATE research_tasks SET status=?, history=?, updated_at=? WHERE task_id=?",
            (to_state, json.dumps(history, ensure_ascii=False), self._now(), task_id))
        self.conn.commit()
        return True

    def get(self, task_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT task_id, trace_id, event_id, object_id, period, workflow_version,"
            " status, history, created_at, updated_at FROM research_tasks WHERE task_id=?",
            (task_id,)).fetchone()
        if not row:
            return None
        keys = ["task_id", "trace_id", "event_id", "object_id", "period",
                "workflow_version", "status", "history", "created_at", "updated_at"]
        return dict(zip(keys, row))

    def list_by_status(self, status: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT task_id FROM research_tasks WHERE status=? ORDER BY created_at", (status,))
        return [self.get(r[0]) for r in rows]


# ---------------------------------------------------------------------------
# WP3 上下文构建：回拉公告/公司/证据 → ContextBundle（固定版本与证据，输入可复现）
# ---------------------------------------------------------------------------


class ContextBuilder:
    """把研究任务需要的输入从图谱 store 回拉并固化为 ContextBundle。

    纪律（计划书 WP3）：
    - 缺失公告或公司 → 任务转 WAITING_DATA（明示缺口，不生成看似完整的上下文）
    - 每个 bundle 落库（context_bundles 表），含 data_cutoff 与 source_version，可复现
    - 指标口径：一期取事件自身属性（金额/幅度/摘要）+ 公司档案 + 同事件关联证据；
      结构化历史指标查询（I4 接口）后续版本接入
    """

    def __init__(self, store, task_store: ResearchTaskStore):
        self.store = store
        self.tasks = task_store
        self.tasks.conn.execute(
            """CREATE TABLE IF NOT EXISTS context_bundles (
                   task_id TEXT PRIMARY KEY,
                   bundle_json TEXT NOT NULL,
                   data_cutoff TEXT, source_version TEXT, created_at TEXT)""")
        self.tasks.conn.commit()

    def build(self, task_id: str) -> dict | None:
        """构建并固化上下文；成功返回 bundle，任务转 CONTEXT_READY；缺失转 WAITING_DATA 返回 None。"""
        task = self.tasks.get(task_id)
        if not task:
            return None
        if task["status"] == "RECEIVED":
            self.tasks.transition(task_id, "TASK_CREATED", "进入上下文构建")
        ev = self.store.get(task["event_id"]) if task["event_id"] else None
        if not ev:
            self.tasks.transition(task_id, "WAITING_DATA", f"事件 {task['event_id']} 不存在")
            return None
        company = self.store.get(task["object_id"]) if task["object_id"] else None
        if not company:
            self.tasks.transition(task_id, "WAITING_DATA", f"公司 {task['object_id']} 不存在")
            return None

        related = [p for p in self.store.search("Prediction")
                   if p.properties.get("event_id") == ev.instance_id]
        bundle = {
            "task_id": task_id,
            "announcement": {
                "event_id": ev.instance_id,
                "title": ev.properties.get("title", ""),
                "event_date": ev.properties.get("event_date", ""),
                "amount_yi": ev.properties.get("amount_yi"),
                "pct_change": ev.properties.get("pct_change"),
                "summary": ev.properties.get("summary", ""),
                "source_url": ev.properties.get("source_url", ""),
            },
            "company": {
                "company_id": company.instance_id,
                "name": company.properties.get("name", ""),
                "ticker": company.properties.get("ticker", ""),
                "sector": company.properties.get("sector", ""),
            },
            "related_predictions": [
                {"prediction_id": p.instance_id, "direction": p.properties.get("direction"),
                 "rule_ids": p.properties.get("rule_ids", "")} for p in related
            ],
            "evidence": [{"source_url": ev.properties.get("source_url", ""),
                          "excerpt": ev.properties.get("summary", "")[:400]}]
                        if ev.properties.get("source_url") else [],
            "data_cutoff": datetime.now().isoformat(timespec="seconds"),
            "source_version": "icg-store@" + (
                datetime.fromtimestamp(Path(self.store.db_path).stat().st_mtime).isoformat(timespec="seconds")
                if getattr(self.store, "db_path", None) and Path(self.store.db_path).is_file()
                else "memory"),
            "workflow_version": task["workflow_version"],
        }
        self.tasks.conn.execute(
            "INSERT OR REPLACE INTO context_bundles VALUES (?,?,?,?,?)",
            (task_id, json.dumps(bundle, ensure_ascii=False),
             bundle["data_cutoff"], bundle["source_version"], bundle["data_cutoff"]))
        self.tasks.conn.commit()
        self.tasks.transition(task_id, "CONTEXT_READY",
                              f"上下文固化（证据 {len(bundle['evidence'])} 条）")
        return bundle

    def get_bundle(self, task_id: str) -> dict | None:
        row = self.tasks.conn.execute(
            "SELECT bundle_json FROM context_bundles WHERE task_id=?", (task_id,)).fetchone()
        return json.loads(row[0]) if row else None


# ---------------------------------------------------------------------------
# WP4 固定财报工作流：输入检查 → 确定性计算 → 模型分析 → 简报 → 独立校验
# ---------------------------------------------------------------------------

import re

_NUM = r"([0-9]+(?:\.[0-9]+)?)"


def _to_yi(value: float, unit: str) -> float:
    return value / 10000.0 if unit.startswith("万") else value


def compute_metrics(bundle: dict) -> dict:
    """确定性指标计算（口径与 tools_timing_eval 一致：简单、显式、可单测）。

    从公告摘要文本确定性抽取：营业收入/归母净利润（统一换算为亿元）、同比增速、
    净利率、经营现金流；数字不进模型，全部可复核。
    """
    ann = bundle.get("announcement", {})
    text = ann.get("summary", "") or ""
    m: dict = {}

    def grab(pattern, name, unit="亿"):
        r = re.search(pattern, text)
        if r:
            m[name] = _to_yi(float(r.group(1)), unit) if unit else float(r.group(1))

    grab(r"营业收入" + _NUM + "亿元", "revenue")
    grab(r"归母净利润" + _NUM + "万元", "net_profit", "万元")
    if "net_profit" not in m:
        grab(r"归母净利润" + _NUM + "亿元", "net_profit")
    grab(r"扣非净利润" + _NUM + "万元", "net_profit_deducted", "万元")
    grab(r"经营活动现金流量净额(-?[0-9.]+)万元", "ocf", "万元")
    if "ocf" not in m:
        grab(r"经营活动现金流量净额(-?[0-9.]+)亿元", "ocf")
    yoys = re.findall(r"同比增长\s*(-?[0-9.]+)%", text)
    if yoys:
        m["yoy_first"] = float(yoys[0])      # 摘要文本中第一个同比增速（通常为营收）
    if ann.get("pct_change") is not None:
        m["pct_change_event"] = ann["pct_change"]  # 事件结构化字段（抽取器判定的主幅度，不复用 yoy_first）
    if m.get("revenue") and m.get("net_profit"):
        m["net_margin_pct"] = round(m["net_profit"] / m["revenue"] * 100, 2)
    if m.get("net_profit_deducted") is not None and m.get("net_profit"):
        m["deducted_lte"] = m["net_profit_deducted"] <= m["net_profit"]  # 勾稽：扣非应≤归母
    return m


_ANALYSIS_SYSTEM = (
    "你是财报分析撰写人。只根据给定事实写作，禁止编造任何未提供的数字、实体或结论；"
    "禁止出现价格、涨跌幅、买卖建议、评级词汇。"
    "输出三段（每段一行）：经营变化（≤60字）、风险点（≤60字）、待核实问题（≤60字）。"
    "风格：客观、克制、像券商研究员的工作底稿。")


_DECLINE = ("下降", "减少", "下滑", "跌", "亏损", "降", "减")


def _numbers_in(text: str) -> list[float]:
    """抽取带单位数字；百分数按前文（下降/减少/跌等）归一符号，使'下降127%'与'-127%'等价。"""
    vals = []
    for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s*(%|亿元|万元|pct)", text):
        val = float(m.group(1))
        if m.group(2) == "万元":
            val /= 10000.0
        if m.group(2) in ("%", "pct"):
            ctx = text[max(0, m.start() - 6):m.start()]
            if any(w in ctx for w in _DECLINE) and val > 0:
                val = -val
        vals.append(val)
    return vals


def _validate_numbers(inference_text: str, known_values: list[float],
                      tol_pct: float | None = None) -> list[str]:
    """独立校验（仅推断节）：模型生成文本中的数字声明是否都能在证据数字中找到。

    证据数字 = 确定性计算值 + 公告摘要原文中的全部数字。
    FACT/CALC 节不校验（它们本就是引用/工具产出）；校验的目标是模型编造。
    容差默认读模型配置中心 guardrail 组（页面可调），调用方也可显式覆盖。
    匹配模型（guardrail.model，多选 = 全部模型通过才算命中，更严格）：
    - relative（默认）：|差| ≤ max(证据值×容差, 绝对下限)，全量级同口径；
    - tiered：分级容差——小数字（<10，多为百分数）容差减半更严，
      大数字（≥100）容差加倍更宽，中间档不变。
    """
    from icg.model_config import cfg as _mcfg
    if tol_pct is None:
        tol_pct = float(_mcfg("guardrail.tolerance_pct") or 1.0)
    floor = float(_mcfg("guardrail.pp_floor") or 0.02)
    models = _mcfg("guardrail.model") or ["relative"]
    if isinstance(models, str):
        models = [models]

    def tol_of(kv: float, mode: str) -> float:
        base = abs(kv) * tol_pct / 100
        if mode != "tiered":
            return max(base, floor)
        a = abs(kv)
        if a < 10:
            return max(base * 0.5, floor * 0.5)
        if a >= 100:
            return max(base * 2, floor)
        return max(base, floor)

    violations = []
    for val in _numbers_in(inference_text):
        # 多选混搭 = AND 语义：每个模型下都能找到匹配证据才算通过
        ok = all(any(abs(val - kv) <= tol_of(kv, m) for kv in known_values)
                 for m in models)
        if not ok:
            violations.append(f"{val}")
    return violations


class EarningsWorkflow:
    """固定财报工作流（一期单流程，非通用引擎）。

    输入检查不通过 → 返回 None 并保持状态（缺关键数据则停止生成）；
    校验不通过 → FAILED（转人工，失败显式化）；通过 → WAITING_REVIEW。
    产物存 artifacts 表（版本化）。
    """

    def __init__(self, store, task_store: ResearchTaskStore, builder: ContextBuilder, llm=None):
        self.store = store
        self.tasks = task_store
        self.builder = builder
        self.llm = llm
        self.tasks.conn.execute(
            """CREATE TABLE IF NOT EXISTS artifacts (
                   task_id TEXT, version INTEGER, kind TEXT, content TEXT,
                   created_at TEXT, PRIMARY KEY (task_id, version, kind))""")
        self.tasks.conn.commit()

    def _save_artifact(self, task_id: str, kind: str, content: str, version: int = 1) -> None:
        self.tasks.conn.execute(
            "INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?,?)",
            (task_id, version, kind, content, datetime.now().isoformat(timespec="seconds")))
        self.tasks.conn.commit()

    def get_artifact(self, task_id: str, kind: str = "brief", version: int = 1) -> str | None:
        row = self.tasks.conn.execute(
            "SELECT content FROM artifacts WHERE task_id=? AND kind=? AND version=?",
            (task_id, kind, version)).fetchone()
        return row[0] if row else None

    def run(self, task_id: str) -> str | None:
        """执行工作流，返回简报文本；输入不完整返回 None，校验失败任务转 FAILED。"""
        task = self.tasks.get(task_id)
        if not task:
            return None
        if task["status"] not in ("CONTEXT_READY", "RUNNING"):
            bundle = self.builder.build(task_id)
            if not bundle or self.tasks.get(task_id)["status"] != "CONTEXT_READY":
                return None
        bundle = self.builder.get_bundle(task_id)
        # 1. 输入检查：公告、公司、至少一条可计算数字
        metrics = compute_metrics(bundle)
        if not bundle.get("announcement", {}).get("event_date") or not metrics:
            self.tasks.transition(task_id, "FAILED", "输入不完整：无日期或无可计算数字")
            return None
        self.tasks.transition(task_id, "RUNNING", "工作流执行")

        # 2. 模型分析（失败显式化：模型不可用则推断节标注，不编造）
        facts = (f"公告：{bundle['announcement']['title']}（{bundle['announcement']['event_date']}）\n"
                 f"摘要：{bundle['announcement']['summary'][:300]}\n"
                 f"确定性计算：{json.dumps(metrics, ensure_ascii=False)}")
        analysis = None
        if self.llm is not None:
            try:
                analysis = self.llm.complete(_ANALYSIS_SYSTEM, facts).strip() or None
            except Exception:
                analysis = None
        inference = analysis or "（模型不可用，本节留空待人工补写——失败显式化，不编造）"

        # 3. 简报生成（事实/计算/推断/校验 四节，frontmatter 对齐 I2 契约）
        now = datetime.now().isoformat(timespec="seconds")
        calc_lines = [f"- {k} = {v}" for k, v in metrics.items()]
        # 传导臂识别：研究对象公司 ≠ 公告主体公司时，标题显式标注"传导观察"，
        # 避免"标题是 A 公司、数字是 B 公司"的误读（评估案例：41/66 传导臂混淆）
        obj_name = bundle['company']['name']
        ann_title = bundle['announcement']['title']
        is_transmission = obj_name and obj_name not in ann_title
        if is_transmission:
            title = f"{obj_name} 传导观察简报（传导自：{ann_title}）"
            fact_lead = f"- 传导框架：本简报研究对象为 {obj_name}，证据来自关联事件——{ann_title}"
        else:
            title = f"{obj_name} {task['period']} 财报研究简报"
            fact_lead = ""
        brief = (
            "---\n"
            f"task_id: {task_id}\ntrace_id: {task['trace_id']}\nevent_ref: {task['event_id']}\n"
            f"object_id: {task['object_id']}\nperiod: {task['period']}\n"
            f"workflow_version: {task['workflow_version']}\nstatus: 待审核\n"
            f"review_comment: \"\"\nreviewer: \"\"\ncreated_at: {now}\n"
            f"data_cutoff: {bundle['data_cutoff']}\nsource_version: {bundle['source_version']}\n"
            f"arm: {'transmission' if is_transmission else 'direct'}\n"
            "---\n\n"
            f"# {title}\n\n"
            "## 事实（FACT，附证据链接）\n"
            + (fact_lead + "\n" if fact_lead else "")
            + f"- {bundle['announcement']['title']}（{bundle['announcement']['event_date']}）\n"
            f"- 摘要：{bundle['announcement']['summary'][:280]}\n"
            + (f"- 原文：{bundle['announcement']['source_url']}\n"
               if bundle['announcement'].get('source_url') else "")
            + "\n## 计算（CALCULATION，确定性工具产出）\n"
            + "\n".join(calc_lines)
            + "\n\n## 推断（INFERENCE，模型生成）\n" + inference
            + "\n\n## 校验结果与待核实问题\n（见文末校验）\n")

        # 4. 独立校验（仅推断节）：模型数字声明必须能回到证据数字
        evidence_numbers = [v for v in metrics.values() if isinstance(v, (int, float))]
        evidence_numbers += _numbers_in(bundle["announcement"].get("summary", ""))
        violations = _validate_numbers(inference, evidence_numbers)
        check_line = ("数字校验：推断节数字全部命中确定性计算或公告摘录。"
                      if not violations else f"数字校验未通过：{violations}")
        brief = brief.replace("（见文末校验）", check_line)
        self._save_artifact(task_id, "brief", brief)
        if violations:
            self.tasks.transition(task_id, "FAILED", f"数字校验未通过 {violations}，转人工")
            return None
        self.tasks.transition(task_id, "WAITING_REVIEW", "简报生成，校验通过")
        return brief


# ---------------------------------------------------------------------------
# WP5 审核闭环：通过/修改后通过/驳回 + ReviewRecord + 版本保留
# ---------------------------------------------------------------------------

VERDICTS = ("通过", "修改后通过", "驳回")


class ReviewService:
    """人工审核闭环（计划书 WP5）：审核结论落库、原稿/修改稿版本保留、状态联动。

    通过 → 任务 SUCCEEDED；修改后通过 → 简报升版本 + SUCCEEDED；驳回 → CANCELLED（产物保留）。
    仅 WAITING_REVIEW 状态可提交审核；审核记录只增不改。
    """

    def __init__(self, task_store: ResearchTaskStore, workflow: EarningsWorkflow):
        self.tasks = task_store
        self.wf = workflow
        self.tasks.conn.execute(
            """CREATE TABLE IF NOT EXISTS review_records (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   task_id TEXT, verdict TEXT, comment TEXT, reviewer TEXT,
                   artifact_version INTEGER, created_at TEXT)""")
        self.tasks.conn.commit()

    def submit(self, task_id: str, verdict: str, comment: str = "",
               reviewer: str = "", revised_content: str | None = None) -> bool:
        task = self.tasks.get(task_id)
        if not task or task["status"] != "WAITING_REVIEW":
            return False
        if verdict not in VERDICTS:
            return False
        version = 1
        if verdict == "修改后通过" and revised_content:
            version = 2
            self.wf._save_artifact(task_id, "brief", revised_content, version=version)
        self.tasks.conn.execute(
            "INSERT INTO review_records (task_id, verdict, comment, reviewer, artifact_version, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (task_id, verdict, comment, reviewer, version,
             datetime.now().isoformat(timespec="seconds")))
        self.tasks.conn.commit()
        if verdict == "驳回":
            self.tasks.transition(task_id, "CANCELLED", f"审核驳回：{comment}")
        else:
            self.tasks.transition(task_id, "SUCCEEDED", f"审核{verdict}（{reviewer or '未署名'}）")
        return True

    def records(self, task_id: str) -> list[dict]:
        rows = self.tasks.conn.execute(
            "SELECT task_id, verdict, comment, reviewer, artifact_version, created_at"
            " FROM review_records WHERE task_id=? ORDER BY id", (task_id,))
        keys = ["task_id", "verdict", "comment", "reviewer", "artifact_version", "created_at"]
        return [dict(zip(keys, r)) for r in rows]
