"""事件接入：非结构化公告/快讯 → LLM 抽取 → Schema 校验 → 入图（审计动作）。

离线 Mock 抽取器用规则模拟（名称匹配种子库 + 关键词分类 + 金额正则）；
配 AML_LLM_API_KEY 后切换真实模型（复用 aml.llm 的 OpenAI 兼容客户端）。
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from aml.llm import LLMClient, MockLLM

from icg.anchor_data import ANCHOR_NAMES
from icg.seed_data import SEED_ALIASES, SEED_NAMES

# 名称匹配表 = AI 算力链种子 + 锚定自我中心网络
NAME_MAP = {**SEED_NAMES, **SEED_ALIASES, **ANCHOR_NAMES}

_TYPE_KEYWORDS = [
    ("prospectus", ["招股说明书", "招股意向书", "上会稿"]),
    ("tender", ["招标", "中标", "采购公告", "中标公示"]),
    ("earnings", ["业绩预告", "财报", "年报", "季报", "净利润"]),
]

_COMPONENT_KEYWORDS = {
    "封装测试": "C-PKG", "封测": "C-PKG", "光模块": "C-OPT", "PCB": "C-PCB",
    "服务器": "C-SERVER", "液冷": "C-COOL", "散热": "C-COOL", "HBM": "C-HBM",
    "存储": "C-HBM", "晶圆": "C-FOUNDRY", "代工": "C-FOUNDRY", "设备": "C-EQUIP",
    "硅片": "C-SILICON", "芯片": "C-ASIC", "GPU": "C-ASIC",
}


@dataclass
class ExtractedEvent:
    title: str
    event_type: str
    event_date: str
    amount_yi: float | None = None
    pct_change: float | None = None   # 业绩变动幅度%（正增负减）
    mentioned_ids: list[str] = field(default_factory=list)
    new_company: dict | None = None   # 链外公司：{"name":..., "components":[...]}
    sector: str = ""
    summary: str = ""
    is_demo: bool = False             # 演示虚构数据（禁止参与真实回测）
    source_url: str = ""              # 公告原文链接（巨潮附件）


def mock_extract(filename: str, text: str, name_map: dict | None = None) -> ExtractedEvent:
    """确定性离线抽取（模拟 LLM 抽取器的行为）。name_map 缺省为种子库映射，
    自选池等独立图谱库由管线传入合并映射（池公司可命中）。"""
    name_map = name_map or NAME_MAP
    title = text.strip().split("\n")[0].strip("# ").strip()
    event_type = "news"
    for t, kws in _TYPE_KEYWORDS:
        if any(k in text for k in kws):
            event_type = t
            break
    m = re.search(r"(\d+(?:\.\d+)?)\s*亿元", text)
    amount = float(m.group(1)) if m else None
    dm = re.search(r"(\d{4})[-年](\d{1,2})[-月](\d{1,2})", text)
    date = f"{dm.group(1)}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}" if dm else ""
    # 业绩变动幅度：第一个百分数，带方向词判正负
    pm = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    pct = None
    if pm:
        sign = -1.0 if any(w in text for w in ("下降", "减少", "预减", "亏损", "下滑")) else 1.0
        pct = sign * float(pm.group(1))
    mentioned = []
    for name, cid in name_map.items():
        if name in text and cid not in mentioned:
            mentioned.append(cid)
    new_company = None
    nm = re.search(r"([\u4e00-\u9fa5]{2,18}(?:有限公司|股份有限公司))", text)
    if nm and nm.group(1) not in SEED_NAMES and event_type == "prospectus":
        comps = sorted({cid for kw, cid in _COMPONENT_KEYWORDS.items() if kw in text})
        new_company = {"name": nm.group(1), "components": comps}
    sector = ""
    for kw in ("封装测试", "封测", "光模块", "服务器", "液冷", "晶圆", "存储"):
        if kw in text:
            sector = kw
            break
    return ExtractedEvent(
        title=title or filename, event_type=event_type, event_date=date,
        amount_yi=amount, pct_change=pct, mentioned_ids=mentioned, new_company=new_company,
        sector=sector, summary=text.strip()[:200],
        is_demo=("虚构" in text or "示例" in text),
        source_url=(m.group(0) if (m := _SOURCE_URL_RE.search(text)) else ""),
    )


def llm_extract(llm: LLMClient, filename: str, text: str,
                name_map: dict | None = None) -> ExtractedEvent:
    """真实 LLM 抽取（输出 JSON，落回与 mock 相同的结构）。name_map 语义同 mock_extract。"""
    name_map = name_map or NAME_MAP
    import json
    system = (
        "你是公告信息抽取器。只输出 JSON：{\"title\":str,\"event_type\":tender|prospectus|earnings|news,"
        "\"event_date\":\"YYYY-MM-DD\",\"amount_yi\":number|null,\"mentioned_names\":[str],"
        "\"new_company\":{\"name\":str,\"components\":[str]}|null,\"sector\":str,\"summary\":str,"
        "\"pct_change\":number|null}。"
        "金额统一换算为亿元；pct_change 为业绩变动幅度百分数（增长为正、下降为负）；"
        "mentioned_names 为文中出现的公司名原文。"
    )
    out = llm.complete(system, f"文件名:{filename}\n\n{text}")
    m = re.search(r"\{.*\}", out, re.S)
    d = json.loads(m.group(0)) if m else {}
    mentioned = []
    for name in d.get("mentioned_names", []):
        cid = name_map.get(name)
        if cid and cid not in mentioned:
            mentioned.append(cid)
    return ExtractedEvent(
        title=d.get("title", filename), event_type=d.get("event_type", "news"),
        event_date=d.get("event_date", ""), amount_yi=d.get("amount_yi"),
        pct_change=d.get("pct_change"),
        mentioned_ids=mentioned, new_company=d.get("new_company"),
        sector=d.get("sector", ""), summary=d.get("summary", ""),
    )


_SOURCE_URL_RE = re.compile(r"https?://static\.cninfo\.com\.cn/\S+")


def extract(filename: str, text: str, llm: LLMClient | None = None,
            name_map: dict | None = None) -> ExtractedEvent:
    if llm is not None and not isinstance(llm, MockLLM):
        try:
            ex = llm_extract(llm, filename, text, name_map)
        except Exception as e:
            # LLM 故障（限流/超时/熔断）→ 确定性规则抽取兜底：事件不丢、跑批不死，
            # 抽取质量降级在日志中显式化（2026-11-03 案例：Moonshot 全天 429 致晨跑中断）
            print(f"  [ingest] LLM 抽取失败，降级规则抽取（{filename}：{type(e).__name__}）")
            ex = mock_extract(filename, text, name_map)
    else:
        ex = mock_extract(filename, text, name_map)
    # 公告原文链接是确定性字段，无论哪种抽取器都直接从原文正则兜底
    if not ex.source_url:
        m = _SOURCE_URL_RE.search(text)
        ex.source_url = m.group(0) if m else ""
    return ex


def iter_pending(events_dir: str | Path):
    pending = Path(events_dir) / "pending"
    if not pending.is_dir():
        return []
    return sorted(pending.glob("*.md"))
