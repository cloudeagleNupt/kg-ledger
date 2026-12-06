"""AML ontology definition — the semantic + kinetic layers.

Modeled after Palantir Foundry's Ontology, implemented with the
foundry-ontology-open base:

- Semantic layer : ObjectTypes (Person/Company/Customer/Account/Transaction/
  Address/Device/SARReport) and LinkTypes between them.
- Kinetic layer  : ActionTypes (FlagTransaction / FlagAccount / FileSAR) that
  write decisions back into the ontology, each execution immutably audited.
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

# ---------------------------------------------------------------------------
# Object types
# ---------------------------------------------------------------------------


def _person() -> ObjectType:
    return ObjectType(
        type_id="Person",
        display_name="自然人",
        description="与银行或企业相关的自然人（法人、实控人、个人客户）",
        primary_key="person_id",
        properties={
            "person_id": Property("person_id", "人员ID", PropertyType.STRING, required=True, is_primary_key=True),
            "name": Property("name", "姓名", PropertyType.STRING, required=True),
            "id_number": Property("id_number", "证件号", PropertyType.STRING),
            "nationality": Property("nationality", "国籍", PropertyType.STRING),
            "birth_date": Property("birth_date", "出生日期", PropertyType.STRING),
            "sanction_program": Property("sanction_program", "制裁项目", PropertyType.STRING),
            "source_dataset": Property("source_dataset", "来源数据集", PropertyType.STRING),
        },
    )


def _company() -> ObjectType:
    return ObjectType(
        type_id="Company",
        display_name="企业",
        description="工商注册企业；注册信息由 LLM 从工商登记文本中抽取后经 Schema 校验入库",
        primary_key="company_id",
        properties={
            "company_id": Property("company_id", "企业ID", PropertyType.STRING, required=True, is_primary_key=True),
            "name": Property("name", "企业名称", PropertyType.STRING, required=True),
            "registered_capital": Property("registered_capital", "注册资本(元)", PropertyType.DECIMAL),
            "business_scope": Property("business_scope", "经营范围(原文)", PropertyType.STRING),
            "established_date": Property("established_date", "成立日期", PropertyType.STRING),
            "sanction_program": Property("sanction_program", "制裁项目", PropertyType.STRING),
            "source_dataset": Property("source_dataset", "来源数据集", PropertyType.STRING),
        },
    )


def _customer() -> ObjectType:
    return ObjectType(
        type_id="Customer",
        display_name="银行客户",
        primary_key="customer_id",
        properties={
            "customer_id": Property("customer_id", "客户ID", PropertyType.STRING, required=True, is_primary_key=True),
            "name": Property("name", "客户名称", PropertyType.STRING, required=True),
            "customer_type": Property(
                "customer_type", "客户类型", PropertyType.STRING, options=["individual", "enterprise"]
            ),
        },
    )


def _account() -> ObjectType:
    return ObjectType(
        type_id="Account",
        display_name="银行账户",
        primary_key="account_id",
        properties={
            "account_id": Property("account_id", "账号", PropertyType.STRING, required=True, is_primary_key=True),
            "bank": Property("bank", "开户行", PropertyType.STRING),
            "opened_date": Property("opened_date", "开户日期", PropertyType.STRING),
            "status": Property("status", "状态", PropertyType.STRING, options=["active", "closed"]),
            "is_overseas": Property("is_overseas", "是否境外账户", PropertyType.BOOLEAN),
            "flagged": Property("flagged", "是否可疑标记", PropertyType.BOOLEAN),
            "risk_level": Property("risk_level", "风险等级", PropertyType.STRING, options=["low", "medium", "high"]),
        },
    )


def _transaction() -> ObjectType:
    return ObjectType(
        type_id="Transaction",
        display_name="交易",
        primary_key="txn_id",
        properties={
            "txn_id": Property("txn_id", "交易ID", PropertyType.STRING, required=True, is_primary_key=True),
            "from_account": Property("from_account", "付款账号", PropertyType.OBJECT_REFERENCE, required=True),
            "to_account": Property("to_account", "收款账号", PropertyType.OBJECT_REFERENCE, required=True),
            "amount": Property("amount", "金额(元)", PropertyType.DECIMAL, required=True),
            "currency": Property("currency", "币种", PropertyType.STRING),
            "timestamp": Property("timestamp", "交易时间(ISO)", PropertyType.STRING, required=True),
            "memo": Property("memo", "交易附言", PropertyType.STRING),
            "channel": Property("channel", "渠道", PropertyType.STRING),
            "flagged": Property("flagged", "是否可疑标记", PropertyType.BOOLEAN),
        },
    )


def _address() -> ObjectType:
    return ObjectType(
        type_id="Address",
        display_name="地址",
        description="注册/经营地址；is_virtual 由 LLM 从地址文本语义中抽取（如集群注册、挂靠）",
        primary_key="address_id",
        properties={
            "address_id": Property("address_id", "地址ID", PropertyType.STRING, required=True, is_primary_key=True),
            "detail": Property("detail", "地址详情", PropertyType.STRING, required=True),
            "is_virtual": Property("is_virtual", "是否虚拟/挂靠地址", PropertyType.BOOLEAN),
            "country": Property("country", "国家/地区", PropertyType.STRING),
        },
    )


def _device() -> ObjectType:
    return ObjectType(
        type_id="Device",
        display_name="设备",
        primary_key="device_id",
        properties={
            "device_id": Property("device_id", "设备ID", PropertyType.STRING, required=True, is_primary_key=True),
            "device_type": Property("device_type", "设备类型", PropertyType.STRING),
            "os": Property("os", "操作系统", PropertyType.STRING),
        },
    )


def _sar_report() -> ObjectType:
    return ObjectType(
        type_id="SARReport",
        display_name="可疑交易报告(SAR)",
        description="由 FileSAR 动作创建；每一行都可追溯到具体规则、对象与审计日志",
        primary_key="report_id",
        properties={
            "report_id": Property("report_id", "报告ID", PropertyType.STRING, required=True, is_primary_key=True),
            "account_id": Property("account_id", "涉案账号", PropertyType.OBJECT_REFERENCE, required=True),
            "rule_ids": Property("rule_ids", "命中规则(逗号分隔)", PropertyType.STRING, required=True),
            "narrative": Property("narrative", "报告正文", PropertyType.STRING),
            "status": Property("status", "状态", PropertyType.STRING, options=["open", "closed"]),
            "created_by": Property("created_by", "创建人", PropertyType.STRING),
            "created_at": Property("created_at", "创建时间(ISO)", PropertyType.STRING),
            "review_decision": Property("review_decision", "复核结论", PropertyType.STRING, options=["approve", "reject"]),
            "reviewed_by": Property("reviewed_by", "复核人", PropertyType.STRING),
            "review_comment": Property("review_comment", "复核意见", PropertyType.STRING),
        },
    )


# ---------------------------------------------------------------------------
# Link types
# ---------------------------------------------------------------------------

_LINK_TYPES = [
    LinkType("customer_is_person", "客户是自然人", source_type="Customer", target_type="Person", cardinality=Cardinality.ONE_TO_ONE),
    LinkType("customer_is_company", "客户是企业", source_type="Customer", target_type="Company", cardinality=Cardinality.ONE_TO_ONE),
    LinkType("person_controls", "自然人控股/实控", source_type="Person", target_type="Company", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("company_owns_account", "企业持有账户", source_type="Company", target_type="Account", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("customer_holds_account", "个人客户持有账户", source_type="Customer", target_type="Account", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("account_initiates", "账户发起交易", source_type="Account", target_type="Transaction", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("account_receives", "账户接收交易", source_type="Account", target_type="Transaction", cardinality=Cardinality.ONE_TO_MANY),
    LinkType("account_registered_at", "账户注册地址", source_type="Account", target_type="Address", cardinality=Cardinality.ONE_TO_ONE),
    LinkType("person_registered_at", "自然人登记地址", source_type="Person", target_type="Address", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("company_registered_at", "企业注册地址", source_type="Company", target_type="Address", cardinality=Cardinality.ONE_TO_ONE),
    LinkType("account_uses_device", "账户登录设备", source_type="Account", target_type="Device", cardinality=Cardinality.MANY_TO_MANY),
    LinkType("sar_targets_account", "SAR指向账户", source_type="SARReport", target_type="Account", cardinality=Cardinality.ONE_TO_ONE),
]


# ---------------------------------------------------------------------------
# Action types (kinetic layer — every execution is audited)
# ---------------------------------------------------------------------------

_ACTION_TYPES = [
    ActionType(
        action_id="FlagTransaction",
        display_name="标记可疑交易",
        description="将一笔交易标记为可疑；参数中的 rule_id 会进入审计日志",
        parameters=[
            ActionParameter("instance_id", PropertyType.STRING, description="交易ID"),
            ActionParameter("rule_id", PropertyType.STRING, description="命中的规则ID"),
        ],
        effects=[ActionEffect("edit_object", target="Transaction", changes={"flagged": True})],
    ),
    ActionType(
        action_id="FlagAccount",
        display_name="标记可疑账户",
        description="将账户风险等级置为 high 并标记可疑",
        parameters=[
            ActionParameter("instance_id", PropertyType.STRING, description="账号"),
            ActionParameter("rule_ids", PropertyType.STRING, description="命中规则(逗号分隔)"),
            ActionParameter("reason", PropertyType.STRING, required=False, description="判定说明"),
        ],
        effects=[
            ActionEffect("edit_object", target="Account", changes={"flagged": True, "risk_level": "high"})
        ],
    ),
    ActionType(
        action_id="FileSAR",
        display_name="上报可疑交易报告",
        description="创建 SARReport 对象。强制校验：必须引用至少一条命中规则 —— 禁止无依据上报。",
        parameters=[
            ActionParameter("report_id", PropertyType.STRING),
            ActionParameter("account_id", PropertyType.STRING),
            ActionParameter("rule_ids", PropertyType.STRING, description="命中规则(逗号分隔)"),
            ActionParameter("narrative", PropertyType.STRING, required=False),
            ActionParameter("status", PropertyType.STRING, options=["open", "closed"]),
            ActionParameter("created_by", PropertyType.STRING),
            ActionParameter("created_at", PropertyType.STRING),
        ],
        validation_rules=[
            ValidationRule(
                rule_id="sar_requires_rule",
                expression="rule_ids.strip() != ''",
                message="SAR 必须引用至少一条命中规则（禁止无依据上报）",
            )
        ],
        effects=[ActionEffect("create_object", target="SARReport")],
        required_roles=["aml_analyst"],
    ),
    ActionType(
        action_id="ReviewSAR",
        display_name="复核可疑交易报告",
        description=(
            "分析师复核 SAR：approve=确认上报 / reject=复核排除，报告状态置为 closed。"
            "复核结论、复核人、意见写入报告（数据面），本动作提供审计轨迹（决策面）。"
        ),
        parameters=[
            ActionParameter("instance_id", PropertyType.STRING, description="报告ID"),
            ActionParameter("decision", PropertyType.STRING, options=["approve", "reject"]),
            ActionParameter("reviewer", PropertyType.STRING),
            ActionParameter("comment", PropertyType.STRING, required=False),
            ActionParameter("decided_at", PropertyType.STRING),
        ],
        effects=[ActionEffect("edit_object", target="SARReport", changes={"status": "closed"})],
        required_roles=["aml_analyst"],
    ),
]


def build_ontology() -> Ontology:
    """Build and validate the AML ontology."""
    o = Ontology(
        ontology_id="aml_ontology",
        display_name="反洗钱监测本体",
        version="1.0.0",
        description="以 Palantir Foundry Ontology 架构为蓝本的反洗钱/可疑交易识别本体",
    )
    for ot in [_person(), _company(), _customer(), _account(), _transaction(), _address(), _device(), _sar_report()]:
        o.register_object_type(ot)
    for lt in _LINK_TYPES:
        o.register_link_type(lt)
    for at in _ACTION_TYPES:
        o.register_action_type(at)

    errors = o.validate_ontology()
    if errors:
        raise ValueError(f"Ontology invalid: {errors}")
    return o
