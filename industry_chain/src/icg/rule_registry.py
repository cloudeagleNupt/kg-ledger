"""规则全景聚合器：全系统生效规则一页可查（只读索引，不改存储）。

六类规则各归其源（源文件即权威，本模块只做汇总展示）：
1. 传导规则 R1–R6（rules.py，引擎内置，事件→判断的传播逻辑）
2. 锚点业务规则 KB-R（kb_anchor/rules/rules.json，数据化维护，示例新材专属）
3. Schema 校验规则（ontology_def.py，写入侧硬约束：禁止无依据判断等）
4. 四象限词表（model_config priority 组，页面可调）
5. 资金流信号（flow_forecast 基础信号 + experience_rules.json 状态机）
6. 告警规则（alerts.py：质押触发线 / 观察清单迁移）

    from icg.rule_registry import collect_rules
"""

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _conduction() -> list[dict]:
    from icg.rules import (DirectImpactRule, EarningsSurpriseRule,
                           HoldingReductionRule, PriceChangeRule,
                           ProspectusWatchRule, TenderPropagationRule)
    out = []
    for cls in (DirectImpactRule, TenderPropagationRule, ProspectusWatchRule,
                EarningsSurpriseRule, HoldingReductionRule, PriceChangeRule):
        doc = (cls.__doc__ or "").strip().splitlines()
        out.append({"id": cls.rule_id, "name": doc[0] if doc else cls.rule_id,
                    "status": "生效", "source": "src/icg/rules.py",
                    "note": "引擎内置（代码评审管理）"})
    return out


def _kb() -> list[dict]:
    f = _ROOT / "kb_anchor" / "rules" / "rules.json"
    try:
        rules = json.loads(f.read_text(encoding="utf-8")).get("rules", [])
    except (OSError, json.JSONDecodeError):
        rules = []
    return [{"id": r.get("rule_id", "?"), "name": r.get("name", ""),
             "status": r.get("status", "生效"), "source": "kb_anchor/rules/rules.json",
             "note": "数据化维护（文件为源，加载器幂等物化）"} for r in rules]


def _schema() -> list[dict]:
    from icg.ontology_def import build_ontology
    out = []
    for at in build_ontology().action_types.values():
        for vr in (getattr(at, "validation_rules", None) or []):
            out.append({"id": vr.rule_id, "name": vr.message,
                        "status": "生效", "source": "src/icg/ontology_def.py",
                        "note": f"写入侧硬约束（{at.action_id}）：{vr.expression}"})
    return out


def _priority() -> list[dict]:
    from icg.model_config import cfg
    out = []
    for key, name in (("urgent_words", "紧急词表"), ("important_words", "重要词表"),
                      ("routine_words", "例行词表")):
        words = cfg(f"priority.{key}") or []
        out.append({"id": key, "name": f"{name}（{len(words)} 词）",
                    "status": "生效", "source": "model_config.json → /models 页",
                    "note": "、".join(words[:8]) + ("…" if len(words) > 8 else "")})
    out.append({"id": "days_urgent", "name": f"紧急时效 {cfg('priority.days_urgent')} 天",
                "status": "生效", "source": "model_config.json → /models 页", "note": ""})
    models = cfg("priority.model") or ["keyword"]
    out.append({"id": "priority.model", "name": f"分级模型：{' + '.join(models)}",
                "status": "生效", "source": "model_config.json → /models 页",
                "note": "多选混搭：主模型定级，对照模型附注"})
    return out


def _flow() -> list[dict]:
    from icg.experience import load_rules
    from icg.flow_forecast import SIGNALS
    out = [{"id": k, "name": lb, "status": "生效（基础信号）",
            "source": "src/icg/flow_forecast.py",
            "note": "权重按台账命中率在线学习，≤50% 归零"} for k, lb, _ in SIGNALS]
    for r in load_rules():
        out.append({"id": r["id"], "name": r.get("name", r["id"]),
                    "status": {"shadow": "影子验证中", "active": "已晋升主投票池",
                               "retired": "已淘汰"}.get(r.get("status"), r.get("status", "?")),
                    "source": "data/experience_rules.json",
                    "note": r.get("hypothesis", "")[:40]})
    return out


def _alerts() -> list[dict]:
    return [
        {"id": "pledge_watch", "name": "质押触发线即时告警", "status": "生效",
         "source": "src/icg/alerts.py", "note": "新质押公告 → output/alerts/ + webhook"},
        {"id": "checklist", "name": "观察清单迁移告警", "status": "生效",
         "source": "src/icg/alerts.py", "note": "清单条目状态迁移（待观察→证实/证伪）即时告警"},
    ]


def collect_rules() -> list[tuple[str, list[dict]]]:
    """聚合全系统规则：[(分类, [规则...])]，各归其源（只读索引）。"""
    return [
        ("传导规则（事件→判断，引擎内置）", _conduction()),
        ("锚点业务规则（数据化维护）", _kb()),
        ("Schema 校验规则（写入侧硬约束）", _schema()),
        ("四象限分级词表（/models 可调）", _priority()),
        ("资金流信号（自学习权重 + 经验状态机）", _flow()),
        ("即时告警规则", _alerts()),
    ]
