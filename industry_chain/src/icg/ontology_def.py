"""产业链图谱本体 —— 语义层（对象/关系）+ 动力层（动作/校验）。

对象：Company（公司）、Component（零部件/产品）、Event（新闻/公告事件）、
Tender（招标）、Prediction（影响判断记录）、BacktestResult（回测结果）。
动作全部经 ActionExecutor 执行并进哈希链审计（audit_chain）。
"""

from foundry_ontology.core import (
    ActionEffect,
    ActionParameter,
    ActionType,
    Cardinality,
    LinkType,
    ObjectType,
    Ontology,
    Property,
    PropertyType,
    ValidationRule,
)


def _company() -> ObjectType:
    return ObjectType(
        type_id="Company", display_name="公司", primary_key="company_id",
        description="产业链上的公司（上市/非上市/境外）",
        properties={
            "company_id": Property("company_id", "公司ID", PropertyType.STRING, required=True, is_primary_key=True),
            "name": Property("name", "名称", PropertyType.STRING, required=True),
            "ticker": Property("ticker", "代码", PropertyType.STRING),
            "exchange": Property("exchange", "交易所", PropertyType.STRING),
            "sector": Property("sector", "所属环节", PropertyType.STRING),
            "listed": Property("listed", "是否上市", PropertyType.BOOLEAN),
        },
    )


def _component() -> ObjectType:
    return ObjectType(
        type_id="Component", display_name="零部件/产品", primary_key="component_id",
        properties={
            "component_id": Property("component_id", "组件ID", PropertyType.STRING, required=True, is_primary_key=True),
            "name": Property("name", "名称", PropertyType.STRING, required=True),
            "category": Property("category", "类别", PropertyType.STRING),
        },
    )


def _event() -> ObjectType:
    return ObjectType(
        type_id="Event", display_name="事件（新闻/公告）", primary_key="event_id",
        description="非结构化文本经 LLM 抽取、Schema 校验后入库",
        properties={
            "event_id": Property("event_id", "事件ID", PropertyType.STRING, required=True, is_primary_key=True),
            "title": Property("title", "标题", PropertyType.STRING, required=True),
            "event_type": Property("event_type", "类型", PropertyType.STRING,
                                   options=["tender", "prospectus", "earnings", "news"]),
            "event_date": Property("event_date", "日期", PropertyType.STRING, required=True),
            "amount_yi": Property("amount_yi", "金额(亿元)", PropertyType.DECIMAL),
            "pct_change": Property("pct_change", "业绩变动幅度%", PropertyType.DECIMAL),
            "summary": Property("summary", "摘要", PropertyType.STRING),
            "source": Property("source", "来源", PropertyType.STRING),
            "source_url": Property("source_url", "公告原文链接", PropertyType.STRING),
            "is_demo": Property("is_demo", "是否演示虚构数据", PropertyType.BOOLEAN),
        },
    )


def _tender() -> ObjectType:
    return ObjectType(
        type_id="Tender", display_name="招标", primary_key="tender_id",
        properties={
            "tender_id": Property("tender_id", "招标ID", PropertyType.STRING, required=True, is_primary_key=True),
            "title": Property("title", "标题", PropertyType.STRING, required=True),
            "amount_yi": Property("amount_yi", "预算金额(亿元)", PropertyType.DECIMAL, required=True),
            "tender_date": Property("tender_date", "日期", PropertyType.STRING),
            "sector": Property("sector", "所属环节", PropertyType.STRING),
            "event_id": Property("event_id", "关联事件", PropertyType.OBJECT_REFERENCE),
        },
    )


def _prediction() -> ObjectType:
    return ObjectType(
        type_id="Prediction", display_name="影响判断记录", primary_key="prediction_id",
        description="每个判断必须引用命中规则（禁止无依据判断），供回测评估",
        properties={
            "prediction_id": Property("prediction_id", "判断ID", PropertyType.STRING, required=True, is_primary_key=True),
            "event_id": Property("event_id", "关联事件", PropertyType.OBJECT_REFERENCE, required=True),
            "company_id": Property("company_id", "标的", PropertyType.OBJECT_REFERENCE, required=True),
            "rule_ids": Property("rule_ids", "命中规则", PropertyType.STRING, required=True),
            "direction": Property("direction", "方向", PropertyType.STRING, options=["利好", "利空", "中性"]),
            "horizon": Property("horizon", "观察窗口", PropertyType.STRING, options=["T+1", "T+5"]),
            "narrative": Property("narrative", "判断叙述", PropertyType.STRING),
            "chain_path": Property("chain_path", "传导链条", PropertyType.STRING),
            "event_tag": Property("event_tag", "事件类型", PropertyType.STRING,
                                  options=["资本运作", "业绩", "风险", "传导"]),
            "created_at": Property("created_at", "创建时间", PropertyType.STRING),
        },
    )


def _backtest() -> ObjectType:
    return ObjectType(
        type_id="BacktestResult", display_name="回测结果", primary_key="backtest_id",
        properties={
            "backtest_id": Property("backtest_id", "回测ID", PropertyType.STRING, required=True, is_primary_key=True),
            "prediction_id": Property("prediction_id", "判断ID", PropertyType.OBJECT_REFERENCE, required=True),
            "actual_pct": Property("actual_pct", "实际涨跌幅%", PropertyType.DECIMAL),
            "hit": Property("hit", "是否命中", PropertyType.BOOLEAN),
            "horizon": Property("horizon", "回测窗口", PropertyType.STRING, options=["T+1", "T+5", "T+20"]),
            "risk_off_day": Property("risk_off_day", "普跌日标记", PropertyType.BOOLEAN),
            "evaluated_at": Property("evaluated_at", "评估时间", PropertyType.STRING),
        },
    )


_LINK_TYPES = [
    LinkType("supplies_to", "供货给", source_type="Company", target_type="Company", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("produces", "生产/提供", source_type="Company", target_type="Component", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("upstream_of", "上游于", source_type="Component", target_type="Component", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("competes_with", "与…竞争", source_type="Company", target_type="Company", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("event_mentions", "事件涉及", source_type="Event", target_type="Company", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("tender_issued_by", "招标方", source_type="Tender", target_type="Company", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("tender_relates_to", "招标关联组件", source_type="Tender", target_type="Component", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("prediction_on", "判断标的", source_type="Prediction", target_type="Company", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("prediction_from", "判断依据事件", source_type="Prediction", target_type="Event", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("backtest_of", "回测对应判断", source_type="BacktestResult", target_type="Prediction", cardinality=Cardinality.ONE_TO_ONE),
]

_ACTION_TYPES = [
    ActionType(
        action_id="IngestEvent", display_name="事件入库",
        description="LLM 抽取的事件经 Schema 校验后入图",
        parameters=[
            ActionParameter("event_id", PropertyType.STRING),
            ActionParameter("title", PropertyType.STRING),
            ActionParameter("event_type", PropertyType.STRING, options=["tender", "prospectus", "earnings", "news"]),
            ActionParameter("event_date", PropertyType.STRING),
            ActionParameter("amount_yi", PropertyType.DECIMAL, required=False),
            ActionParameter("pct_change", PropertyType.DECIMAL, required=False),
            ActionParameter("source_url", PropertyType.STRING, required=False),
        ],
        effects=[ActionEffect("create_object", target="Event")],
    ),
    ActionType(
        action_id="RecordPrediction", display_name="记录影响判断",
        description="强制校验：必须引用至少一条命中规则（禁止无依据判断）",
        parameters=[
            ActionParameter("prediction_id", PropertyType.STRING),
            ActionParameter("event_id", PropertyType.STRING),
            ActionParameter("company_id", PropertyType.STRING),
            ActionParameter("rule_ids", PropertyType.STRING),
            ActionParameter("direction", PropertyType.STRING, options=["利好", "利空", "中性"]),
            ActionParameter("horizon", PropertyType.STRING, options=["T+1", "T+5"]),
            ActionParameter("narrative", PropertyType.STRING, required=False),
            ActionParameter("chain_path", PropertyType.STRING, required=False),
            ActionParameter("event_tag", PropertyType.STRING, required=False),
            ActionParameter("created_at", PropertyType.STRING),
        ],
        validation_rules=[
            ValidationRule(
                rule_id="prediction_requires_rule",
                expression="rule_ids.strip() != ''",
                message="影响判断必须引用至少一条命中规则（禁止无依据判断）",
            )
        ],
        effects=[ActionEffect("create_object", target="Prediction")],
        required_roles=["industry_analyst"],
    ),
    ActionType(
        action_id="RecordBacktest", display_name="记录回测结果",
        parameters=[
            ActionParameter("backtest_id", PropertyType.STRING),
            ActionParameter("prediction_id", PropertyType.STRING),
            ActionParameter("actual_pct", PropertyType.DECIMAL),
            ActionParameter("hit", PropertyType.BOOLEAN),
            ActionParameter("horizon", PropertyType.STRING, required=False),
            ActionParameter("risk_off_day", PropertyType.BOOLEAN, required=False),
            ActionParameter("evaluated_at", PropertyType.STRING),
        ],
        effects=[ActionEffect("create_object", target="BacktestResult")],
        required_roles=["industry_analyst"],
    ),
]


def build_ontology() -> Ontology:
    o = Ontology(
        ontology_id="industry_chain",
        display_name="产业链图谱本体（AI 算力硬件链 v1）",
        version="1.0.0",
        description="产业链传导监测：事件 → 抽取 → 规则传导 → 影响判断 → 回测",
    )
    for ot in [_company(), _component(), _event(), _tender(), _prediction(), _backtest()]:
        o.register_object_type(ot)
    for lt in _LINK_TYPES:
        o.register_link_type(lt)
    for at in _ACTION_TYPES:
        o.register_action_type(at)
    errors = o.validate_ontology()
    if errors:
        raise ValueError(f"Ontology invalid: {errors}")
    return o
