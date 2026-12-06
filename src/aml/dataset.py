"""Synthetic AML dataset.

Two data planes, mirroring a real bank:

1. **Unstructured** — business registry snapshot texts (``REGISTRY_TEXTS``).
   These are fed to the LLM-assisted extractor, which produces Company /
   Address objects and the company_registered_at link.
2. **Structured** — core banking data (persons, customers, accounts, devices,
   transactions) loaded directly by ``load_bank_core``.

The scenario contains two laundering rings and a normal control group:

- Ring A (快进快出 + 大额): 恒信贸易 A1001 receives ¥2,000,000 and moves 85%
  to an overseas account within 100 minutes.
- Ring B (关联账户集中转账 + 化整为零): three shell companies sharing one
  virtual address and one device each send just-under-¥500k to the same
  personal account A8888 within 80 minutes.
- Control group: an import/export company, a restaurant company and a salary
  account with ordinary, business-consistent flows.
"""

import hashlib

from foundry_ontology.engine.object_store import ObjectStore

# ---------------------------------------------------------------------------
# Unstructured registry texts (LLM extraction input)
# ---------------------------------------------------------------------------

REGISTRY_TEXTS = [
    {
        "registry_id": "CO1",
        "text": "恒信贸易有限公司，成立于2025年6月，注册资本人民币10万元。"
        "注册地址：前海深港合作区某商务中心18楼1818室（集群注册地址）。"
        "经营范围：一般项目：日用百货、五金工具批发零售；货物进出口代理。",
    },
    {
        "registry_id": "CO2",
        "text": "博瑞咨询服务部，成立于2025年8月，注册资本人民币10万元。"
        "注册地址：前海深港合作区某商务中心18楼1818室（集群注册地址）。"
        "经营范围：企业管理咨询；信息咨询服务。",
    },
    {
        "registry_id": "CO3",
        "text": "腾达信息技术服务部，成立于2025年8月，注册资本人民币10万元。"
        "注册地址：前海深港合作区某商务中心18楼1818室（集群注册地址）。"
        "经营范围：信息技术咨询；软件外包服务。",
    },
    {
        "registry_id": "CO5",
        "text": "启航企业管理服务部，成立于2025年9月，注册资本人民币10万元。"
        "注册地址：前海深港合作区某商务中心18楼1818室（集群注册地址）。"
        "经营范围：企业管理咨询；市场营销策划。",
    },
    {
        "registry_id": "CO4",
        "text": "宏达机械制造有限公司，成立于2011年3月，注册资本人民币5000万元。"
        "注册地址：宝安区工业一路宏达工业园1栋（自有产权厂房）。"
        "经营范围：机械设备研发、制造、销售。",
    },
    {
        "registry_id": "CO6",
        "text": "清源进出口有限公司，成立于2015年5月，注册资本人民币500万元。"
        "注册地址：南山区科技园南区R2-B栋3层（实际办公场所）。"
        "经营范围：电子产品、机械设备进出口贸易。",
    },
    {
        "registry_id": "CO7",
        "text": "味蕾餐饮管理有限公司，成立于2019年9月，注册资本人民币50万元。"
        "注册地址：福田区车公庙泰然大厦2层201铺（实际经营门店）。"
        "经营范围：餐饮服务、餐饮管理。",
    },
]


def address_id_for(detail: str) -> str:
    """Deterministic entity resolution: same address text -> same Address id."""
    return "AD-" + hashlib.sha1(detail.strip().encode("utf-8")).hexdigest()[:6].upper()


# Convenience constants (kept in sync with REGISTRY_TEXTS above).
AD1 = address_id_for("前海深港合作区某商务中心18楼1818室（集群注册地址）")
AD2 = address_id_for("南山区科技园南区R2-B栋3层（实际办公场所）")
AD3 = address_id_for("福田区车公庙泰然大厦2层201铺（实际经营门店）")
AD4 = address_id_for("宝安区工业一路宏达工业园1栋（自有产权厂房）")


# ---------------------------------------------------------------------------
# Structured core-banking data
# ---------------------------------------------------------------------------

PERSONS = [
    {"person_id": "P1", "name": "王某", "id_number": "4403**********1234"},
    {"person_id": "P2", "name": "李某", "id_number": "4403**********5678"},
    {"person_id": "P3", "name": "陈某", "id_number": "4403**********9012"},
    {"person_id": "P4", "name": "赵某", "id_number": "4403**********3456"},
    {"person_id": "P5", "name": "钱某", "id_number": "4403**********7890"},
]

# (person, company) control relations — 王某 controls all four shells.
PERSON_CONTROLS = [
    ("P1", "CO1"), ("P1", "CO2"), ("P1", "CO3"), ("P1", "CO5"),
    ("P3", "CO4"), ("P4", "CO6"), ("P5", "CO7"),
]

CUSTOMERS = [
    {"customer_id": "CU1", "name": "恒信贸易有限公司", "customer_type": "enterprise"},
    {"customer_id": "CU2", "name": "博瑞咨询服务部", "customer_type": "enterprise"},
    {"customer_id": "CU3", "name": "腾达信息技术服务部", "customer_type": "enterprise"},
    {"customer_id": "CU5", "name": "启航企业管理服务部", "customer_type": "enterprise"},
    {"customer_id": "CU4", "name": "宏达机械制造有限公司", "customer_type": "enterprise"},
    {"customer_id": "CU6", "name": "清源进出口有限公司", "customer_type": "enterprise"},
    {"customer_id": "CU7", "name": "味蕾餐饮管理有限公司", "customer_type": "enterprise"},
    {"customer_id": "CU9", "name": "王某", "customer_type": "individual"},
    {"customer_id": "CU10", "name": "李某", "customer_type": "individual"},
]

CUSTOMER_COMPANY = [("CU1", "CO1"), ("CU2", "CO2"), ("CU3", "CO3"), ("CU5", "CO5"),
                    ("CU4", "CO4"), ("CU6", "CO6"), ("CU7", "CO7")]
CUSTOMER_PERSON = [("CU9", "P1"), ("CU10", "P2")]

ACCOUNTS = [
    {"account_id": "A1001", "bank": "深发展银行前海分行", "opened_date": "2025-06-20", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A2001", "bank": "深发展银行前海分行", "opened_date": "2025-08-15", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A2002", "bank": "深发展银行前海分行", "opened_date": "2025-08-15", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A2003", "bank": "深发展银行前海分行", "opened_date": "2025-09-02", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A4001", "bank": "深发展银行宝安支行", "opened_date": "2011-04-01", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A6001", "bank": "深发展银行南山支行", "opened_date": "2015-06-10", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A7001", "bank": "深发展银行福田支行", "opened_date": "2019-10-08", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A8001", "bank": "深发展银行南山支行", "opened_date": "2020-03-15", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A8888", "bank": "深发展银行前海分行", "opened_date": "2025-05-30", "status": "active", "is_overseas": False, "flagged": False, "risk_level": "low"},
    {"account_id": "A9001", "bank": "境外某银行", "opened_date": "", "status": "active", "is_overseas": True, "flagged": False, "risk_level": "low"},
]

COMPANY_ACCOUNT = [("CO1", "A1001"), ("CO2", "A2001"), ("CO3", "A2002"), ("CO5", "A2003"),
                   ("CO4", "A4001"), ("CO6", "A6001"), ("CO7", "A7001")]
CUSTOMER_ACCOUNT = [("CU9", "A8888"), ("CU10", "A8001")]

# account -> registered address id (entity-resolved from registry texts).
ACCOUNT_ADDRESS = [
    ("A1001", AD1), ("A2001", AD1), ("A2002", AD1), ("A2003", AD1),
    ("A4001", AD4), ("A6001", AD2), ("A7001", AD3),
]

DEVICES = [
    {"device_id": "DV1", "device_type": "PC", "os": "Windows 10"},
    {"device_id": "DV4", "device_type": "PC", "os": "Windows 11"},
    {"device_id": "DV6", "device_type": "手机", "os": "Android 14"},
    {"device_id": "DV7", "device_type": "手机", "os": "HarmonyOS 4"},
    {"device_id": "DV8", "device_type": "手机", "os": "iOS 18"},
]

ACCOUNT_DEVICE = [
    ("A1001", "DV1"), ("A2001", "DV1"), ("A2002", "DV1"), ("A2003", "DV1"),
    ("A4001", "DV4"), ("A6001", "DV6"), ("A7001", "DV7"), ("A8001", "DV8"),
]

TRANSACTIONS = [
    # --- Ring A: 快进快出 ---
    {"txn_id": "T001", "from_account": "A4001", "to_account": "A1001", "amount": 2_000_000.0, "currency": "CNY", "timestamp": "2026-01-10T09:30:00", "memo": "货款", "channel": "网银", "flagged": False},
    {"txn_id": "T002", "from_account": "A1001", "to_account": "A9001", "amount": 900_000.0, "currency": "CNY", "timestamp": "2026-01-10T10:20:00", "memo": "服务费", "channel": "网银", "flagged": False},
    {"txn_id": "T003", "from_account": "A1001", "to_account": "A9001", "amount": 800_000.0, "currency": "CNY", "timestamp": "2026-01-10T11:10:00", "memo": "咨询费", "channel": "网银", "flagged": False},
    # --- Ring B: 进款（化整为零前的铺垫） ---
    {"txn_id": "T100A", "from_account": "A4001", "to_account": "A2001", "amount": 495_000.0, "currency": "CNY", "timestamp": "2026-01-10T15:00:00", "memo": "合同预付款", "channel": "网银", "flagged": False},
    {"txn_id": "T100B", "from_account": "A4001", "to_account": "A2002", "amount": 495_000.0, "currency": "CNY", "timestamp": "2026-01-10T15:05:00", "memo": "合同预付款", "channel": "网银", "flagged": False},
    {"txn_id": "T100C", "from_account": "A4001", "to_account": "A2003", "amount": 495_000.0, "currency": "CNY", "timestamp": "2026-01-10T15:10:00", "memo": "合同预付款", "channel": "网银", "flagged": False},
    # --- Ring B: 关联账户向同一个人账户集中转账 ---
    {"txn_id": "T101", "from_account": "A2001", "to_account": "A8888", "amount": 490_000.0, "currency": "CNY", "timestamp": "2026-01-11T10:00:00", "memo": "咨询费", "channel": "手机银行", "flagged": False},
    {"txn_id": "T102", "from_account": "A2002", "to_account": "A8888", "amount": 480_000.0, "currency": "CNY", "timestamp": "2026-01-11T10:40:00", "memo": "服务费", "channel": "手机银行", "flagged": False},
    {"txn_id": "T103", "from_account": "A2003", "to_account": "A8888", "amount": 495_000.0, "currency": "CNY", "timestamp": "2026-01-11T11:20:00", "memo": "技术服务费", "channel": "手机银行", "flagged": False},
    # --- Control group: normal flows ---
    {"txn_id": "T200", "from_account": "A7001", "to_account": "A6001", "amount": 320_000.0, "currency": "CNY", "timestamp": "2026-01-08T10:00:00", "memo": "货款", "channel": "网银", "flagged": False},
    {"txn_id": "T201", "from_account": "A6001", "to_account": "A4001", "amount": 300_000.0, "currency": "CNY", "timestamp": "2026-01-09T14:00:00", "memo": "设备采购款", "channel": "网银", "flagged": False},
    {"txn_id": "T202", "from_account": "A6001", "to_account": "A4001", "amount": 280_000.0, "currency": "CNY", "timestamp": "2026-01-12T10:00:00", "memo": "设备采购款", "channel": "网银", "flagged": False},
    {"txn_id": "T301", "from_account": "A6001", "to_account": "A8001", "amount": 35_000.0, "currency": "CNY", "timestamp": "2026-01-10T09:00:00", "memo": "工资", "channel": "网银", "flagged": False},
    {"txn_id": "T302", "from_account": "A8001", "to_account": "A7001", "amount": 8_000.0, "currency": "CNY", "timestamp": "2026-01-10T12:00:00", "memo": "团建聚餐", "channel": "手机银行", "flagged": False},
    {"txn_id": "T401", "from_account": "A7001", "to_account": "A4001", "amount": 50_000.0, "currency": "CNY", "timestamp": "2026-01-13T11:00:00", "memo": "设备采购款", "channel": "网银", "flagged": False},
]


def load_bank_core(store: ObjectStore) -> None:
    """Load the structured data plane and create all links."""
    for p in PERSONS:
        store.create("Person", p, created_by="core_banking")
    for c in CUSTOMERS:
        store.create("Customer", c, created_by="core_banking")
    for a in ACCOUNTS:
        store.create("Account", a, created_by="core_banking")
    for d in DEVICES:
        store.create("Device", d, created_by="core_banking")
    for t in TRANSACTIONS:
        store.create("Transaction", t, created_by="core_banking")

    for person_id, company_id in PERSON_CONTROLS:
        store.create_link("person_controls", person_id, company_id)
    for customer_id, company_id in CUSTOMER_COMPANY:
        store.create_link("customer_is_company", customer_id, company_id)
    for customer_id, person_id in CUSTOMER_PERSON:
        store.create_link("customer_is_person", customer_id, person_id)
    for company_id, account_id in COMPANY_ACCOUNT:
        store.create_link("company_owns_account", company_id, account_id)
    for customer_id, account_id in CUSTOMER_ACCOUNT:
        store.create_link("customer_holds_account", customer_id, account_id)
    for account_id, address_id in ACCOUNT_ADDRESS:
        store.create_link("account_registered_at", account_id, address_id)
    for account_id, device_id in ACCOUNT_DEVICE:
        store.create_link("account_uses_device", account_id, device_id)
    for t in TRANSACTIONS:
        store.create_link("account_initiates", t["from_account"], t["txn_id"])
        store.create_link("account_receives", t["to_account"], t["txn_id"])
