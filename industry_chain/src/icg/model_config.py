"""模型配置中心：各场景数学评估模型的可调参数（默认值 = 现行硬编码行为）。

    from icg.model_config import cfg
    cfg("valuation.pe_high")          # → 80
    cfg("priority.days_urgent")       # → 3
    cfg("priority.urgent_words")      # → ["减持", ...]

设计纪律：
- 默认值与现网行为一字不差（估值推理/资金流规律/四象限/数字护栏的既有测试必须原样通过）；
- 页面编辑只写 data/model_config.json（用户覆盖层），代码默认值永不被改；
- 词表类参数以逗号分隔字符串存，读时拆为列表；
- 未登记模型（回测窗口/MA/RSI 窗口）后续版本接入，页面如实标注"暂不可调"。
"""

import json
import threading
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "data" / "model_config.json"

# 分组默认值（与现网硬编码一致；label/unit 供模型页渲染）
DEFAULTS: dict[str, dict] = {
    "valuation": {
        "_label": "估值推理（股价预期影响·审核台）",
        "model": {"v": "threshold", "label": "PE 分带评估模型（可多选混搭）", "unit": "模型", "multi": True,
                  "options": [("threshold", "固定阈值法（默认）：PE ≥ 高位线判高位、≥ 中高线判中高"),
                              ("percentile", "历史分位法：按个股自身 PE 历史分位判带（≥80% 高位 / ≥50% 中高），样本不足自动回落阈值法"),
                              ("zscore", "Z 分数均值回归法：PE 偏离自身历史均值的标准化倍数判带（≥2σ 高位 / ≥0.5σ 中高），附 AR(1) 半衰期估计；零方差自动回落阈值法")]},
        "pe_high": {"v": 80, "label": "PE 高位阈值（≥ 为高位）", "unit": "倍"},
        "pe_mid": {"v": 30, "label": "PE 中高阈值（≥ 为中高）", "unit": "倍"},
        "mcap_small_yi": {"v": 100, "label": "小市值上限（< 为小市值）", "unit": "亿元"},
        "mcap_large_yi": {"v": 500, "label": "大市值下限（> 为大市值）", "unit": "亿元"},
        "float_ratio_pressure": {"v": 0.6, "label": "流通盘解禁压力线（< 为压力）", "unit": "比例"},
        "float_ratio_full": {"v": 0.95, "label": "接近全流通线（≥ 为全流通）", "unit": "比例"},
        "turnover_divergent_pct": {"v": 10, "label": "换手率分歧大线（≥ 为分歧大）", "unit": "%"},
        "turnover_low_pct": {"v": 2, "label": "换手率滞后线（≤ 为关注滞后）", "unit": "%"},
        "per_capita_inst_wan": {"v": 50, "label": "户均持股机构化线（≥ 为集中）", "unit": "万元"},
        "per_capita_retail_wan": {"v": 10, "label": "户均持股散户化线（< 为分散）", "unit": "万元"},
        "holder_qoq_band_pct": {"v": 5, "label": "股东户数环比变动带（±为显著）", "unit": "%"},
    },
    "flow": {
        "_label": "资金流规律分析（股价分析页）",
        "model": {"v": "lift", "label": "关键指标评估模型（可多选混搭）", "unit": "模型", "multi": True,
                  "options": [("lift", "信息差法（默认）：顺势/逆势组次日上涨率之差，按 |信息差| 排序"),
                              ("spearman", "秩相关法：指标值与次日涨跌幅的 Spearman ρ（-1~1），按 |ρ| 排序，捕捉单调关系"),
                              ("ols", "线性回归法（OLS）：次日涨跌幅 ~ 主力净流入+全口径+换手率+成交额，输出系数、t 检验、样本内/外 R²（前 2/3 训练后 1/3 验证）")]},
        "big_day_wan": {"v": 2000, "label": "大额流向日阈值（|主力|≥ 为大额日）", "unit": "万元"},
        "min_pairs": {"v": 10, "label": "次日规律最小样本对数（< 不出具）", "unit": "对"},
        "pctile_alert_hi": {"v": 80, "label": "今日分位高位线（≥ 为罕见放量流入）", "unit": "%"},
        "pctile_alert_lo": {"v": 20, "label": "今日分位低位线（≤ 为罕见流出）", "unit": "%"},
        "inflow_shift_pp": {"v": 10, "label": "净流入频率迁移线（前后段差 ≥ 为迁移）", "unit": "pp"},
        "amount_shift_pct": {"v": 20, "label": "量能显著变化线（前后段 ± 为显著）", "unit": "%"},
        "pe_hist_min_points": {"v": 10, "label": "PE 分位最小快照数（< 为积累中）", "unit": "个"},
    },
    "priority": {
        "_label": "事件四象限分级（审核台队列）",
        "model": {"v": "keyword", "label": "分级模型（可多选：主模型定级，对照模型在理由中附注）", "unit": "模型", "multi": True,
                  "options": [("keyword", "词表法（默认）：命中任一紧急词即紧急、任一重要词即重要"),
                              ("score", "打分法：紧急 = 风险词+时效组合计分 ≥3（单个风险词不够，须有时效）；重要 = 金额/规则/关键词计分 ≥2")]},
        "days_urgent": {"v": 3, "label": "紧急时效天数（事件距今 ≤ 为紧急）", "unit": "天"},
        "urgent_words": {"v": "减持,质押,立案,处罚,警示函,退市,诉讼,业绩预告,业绩快报",
                          "label": "紧急词表", "unit": "词表"},
        "important_words": {"v": "扩产,投资建设,收购,购买资产,增资,回购,增持,重大合同,中标,业绩,三季度报告,年度报告,战略合作,量产,投产",
                             "label": "重要词表", "unit": "词表"},
        "routine_words": {"v": "股东会,董事会,监事会,法律意见,核查意见,决议公告,通知,月报表,续聘,独立董事,章程",
                           "label": "例行词表", "unit": "词表"},
    },
    "guardrail": {
        "_label": "数字护栏（研究简报独立校验）",
        "model": {"v": "relative", "label": "数字匹配模型（多选 = 全部通过才算命中，更严格）", "unit": "模型", "multi": True,
                  "options": [("relative", "相对容差法（默认）：|差| ≤ max(证据值 × 容差, 绝对下限)，全量级同口径"),
                              ("tiered", "分级容差法：小数字（<10，多为百分数）容差减半更严、大数字（≥100）容差加倍更宽")]},
        "tolerance_pct": {"v": 1.0, "label": "数字匹配相对容差", "unit": "%"},
        "pp_floor": {"v": 0.02, "label": "数字匹配绝对下限", "unit": "数值"},
    },
    "forecast": {
        "_label": "资金流向预测（自学习跟踪 · 股价分析页）",
        "learn_min_votes": {"v": 5, "label": "信号出学习期的最小投票次数（< 则低权重参与）", "unit": "次"},
        "abstain_score": {"v": 0.3, "label": "出具预测的最低综合得分（|得分|< 则弃权）", "unit": "分"},
        "track_keep": {"v": 120, "label": "预测台账保留窗口（先进先出）", "unit": "条"},
        "big_shrink": {"v": 8, "label": "大额概率条件频率收缩强度（小样本向基准收缩）", "unit": "α"},
        "big_min_hist": {"v": 15, "label": "大额概率出具的最小历史样本对数（< 不出具）", "unit": "对"},
        "regime_window": {"v": 10, "label": "状态识别窗口（近 N 日符号延续率判趋势/回归）", "unit": "天"},
        "trend_hi": {"v": 0.55, "label": "趋势态判定线（延续率 ≥ 为趋势态）", "unit": "比率"},
        "revert_lo": {"v": 0.45, "label": "回归态判定线（延续率 ≤ 为回归态）", "unit": "比率"},
    },
}

_LOCK = threading.Lock()
_cache: dict | None = None
_cache_mtime: float = 0.0


def _load() -> dict:
    """读默认值并叠加 data/model_config.json 用户覆盖层（每次按 mtime 刷新）。"""
    global _cache, _cache_mtime
    mtime = _PATH.stat().st_mtime if _PATH.is_file() else 0.0
    if _cache is not None and mtime == _cache_mtime:
        return _cache
    merged: dict = {g: {k: (dict(v) if isinstance(v, dict) else v)
                        for k, v in grp.items()} for g, grp in DEFAULTS.items()}
    if _PATH.is_file():
        try:
            user = json.loads(_PATH.read_text(encoding="utf-8"))
            for g, grp in user.items():
                if g in merged:
                    for k, v in grp.items():
                        if k in merged[g] and isinstance(merged[g][k], dict):
                            merged[g][k]["v"] = v
        except (json.JSONDecodeError, OSError):
            pass
    with _LOCK:
        _cache = merged
        _cache_mtime = mtime
    return merged


def _norm_multi(v) -> list:
    """多选值规范化：列表原样、逗号字符串拆分（兼容中英文逗号）。"""
    if isinstance(v, list):
        return [str(x) for x in v]
    return [s.strip() for s in str(v).replace("，", ",").split(",") if s.strip()]


def cfg(path: str):
    """dotted 路径取值："valuation.pe_high" → 80；"priority.urgent_words" → ["减持",...]；
    multi=True 的模型项统一返回列表（["lift","spearman"]），单值字符串也包成单元素列表。
    未登记路径返回 None（调用方用 `cfg(x) or 默认` 兜底）。"""
    g, _, k = path.partition(".")
    grp = _load().get(g, {})
    item = grp.get(k)
    if not isinstance(item, dict):
        return None
    v = item["v"]
    if item.get("multi"):
        return _norm_multi(v)
    if item.get("unit") == "词表" and isinstance(v, str):
        return [w for w in v.replace("，", ",").split(",") if w.strip()]
    return v


def save_group(group: str, values: dict) -> None:
    """把某组的用户覆盖值写入 data/model_config.json（只覆盖该组登记过的键）。"""
    global _cache
    user = json.loads(_PATH.read_text(encoding="utf-8")) if _PATH.is_file() else {}
    user[group] = {k: v for k, v in values.items() if k in DEFAULTS.get(group, {})}
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    _PATH.write_text(json.dumps(user, ensure_ascii=False, indent=1), encoding="utf-8")
    with _LOCK:
        _cache = None


def reset_group(group: str) -> None:
    """清除某组用户覆盖（恢复默认）。"""
    global _cache
    if not _PATH.is_file():
        return
    user = json.loads(_PATH.read_text(encoding="utf-8"))
    user.pop(group, None)
    _PATH.write_text(json.dumps(user, ensure_ascii=False, indent=1), encoding="utf-8")
    with _LOCK:
        _cache = None


def current(group: str) -> list[tuple[str, dict, bool]]:
    """供模型页渲染：[(key, item, is_modified)]，覆盖值与默认不同标记（multi 项按规范化列表比较）。"""
    grp = _load().get(group, {})
    out = []
    for k, default_item in DEFAULTS.get(group, {}).items():
        if k.startswith("_"):
            continue
        item = grp.get(k, default_item)
        if item.get("multi"):
            changed = _norm_multi(item.get("v")) != _norm_multi(default_item.get("v"))
        else:
            changed = item.get("v") != default_item.get("v")
        out.append((k, item, changed))
    return out


def label(group: str) -> str:
    return DEFAULTS.get(group, {}).get("_label", group)
