"""锚定图谱：示例新材（999806）为中心的自我中心网络（ego graph）。

结构：锚点 → 产品（OCA/离型膜/胶粘/热管理/BOPET 基膜）
      → 下游（MLCC 厂、消费电子模组）
      → 上游（基膜/原料供应）
      → 同业（离型膜/胶带/功能膜同业）
      → 桥接到 AI 算力链（MLCC 上游于 AI 服务器整机）

关系以公开年报/调研纪要/券商研报共识部分为准；仅供研究，不构成投资建议。
"""

ANCHOR_ID = "S999806"
ANCHOR_NAME = "示例新材"

# (id, 名称, 代码, 交易所, 环节, 是否上市)
ANCHOR_COMPANIES = [
    ("S999806", "示例新材", "999806", "SZ", "功能涂层材料（锚）", True),
    ("S000636", "风华高科", "000636", "SZ", "MLCC", True),
    ("S300408", "三环集团", "300408", "SZ", "MLCC", True),
    ("S002859", "洁美科技", "002859", "SZ", "MLCC材料", True),
    ("S603681", "永冠新材", "603681", "SH", "胶粘材料", True),
    ("S001378", "德冠新材", "001378", "SZ", "功能薄膜", True),
    ("S300566", "激智科技", "300566", "SZ", "光学膜", True),
    ("S002585", "双星新材", "002585", "SZ", "BOPET基膜", True),
    ("S002475", "立讯精密", "002475", "SZ", "消费电子模组", True),
]

ANCHOR_COMPONENTS = [
    ("C-OCA", "OCA光学胶", "功能材料"),
    ("C-RELEASE", "MLCC离型膜", "功能材料"),
    ("C-ADHESIVE", "电子级胶粘材料", "功能材料"),
    ("C-THERMAL", "热管理复合材料", "功能材料"),
    ("C-BOPET", "BOPET基膜", "基材"),
    ("C-MLCC", "MLCC陶瓷电容", "被动元件"),
]

# 组件上游关系：A upstream_of B
ANCHOR_UPSTREAM = [
    ("C-BOPET", "C-OCA"), ("C-BOPET", "C-RELEASE"), ("C-BOPET", "C-ADHESIVE"),
    ("C-RELEASE", "C-MLCC"),         # 离型膜上游于 MLCC
    ("C-MLCC", "C-SERVER"),          # 桥接 AI 算力链：MLCC 上游于服务器整机
]

ANCHOR_PRODUCES = [
    ("S999806", "C-OCA"), ("S999806", "C-RELEASE"), ("S999806", "C-ADHESIVE"),
    ("S999806", "C-THERMAL"), ("S999806", "C-BOPET"),
    ("S002859", "C-RELEASE"),                       # 洁美：离型膜同业
    ("S603681", "C-ADHESIVE"),                      # 永冠：胶粘同业
    ("S001378", "C-OCA"),                           # 德冠：功能膜同业（近似品类）
    ("S300566", "C-OCA"),                           # 激智：光学膜同业
    ("S002585", "C-BOPET"),
    ("S000636", "C-MLCC"), ("S300408", "C-MLCC"),
]

ANCHOR_SUPPLIES = [
    ("S002585", "S999806"),                          # 基膜供应 → 示例新材
    ("S999806", "S000636"), ("S999806", "S300408"),  # 离型膜 → MLCC 厂
    ("S999806", "S002475"),                          # OCA/胶膜 → 消费电子模组
]

ANCHOR_COMPETITION = [
    ("S999806", "S002859"),
    ("S999806", "S300566"),
    ("S999806", "S603681"),
]


def load_anchor(store) -> None:
    """幂等载入锚定自我中心网络。"""
    for cid, name, ticker, exch, sector, listed in ANCHOR_COMPANIES:
        if not store.get(cid):
            store.create("Company", {
                "company_id": cid, "name": name, "ticker": ticker,
                "exchange": exch, "sector": sector, "listed": listed,
            }, created_by="anchor_seed")
    for cid, name, cat in ANCHOR_COMPONENTS:
        if not store.get(cid):
            store.create("Component", {"component_id": cid, "name": name, "category": cat},
                         created_by="anchor_seed")
    for a, b in ANCHOR_UPSTREAM:
        store.create_link("upstream_of", a, b)
    for cid, comp in ANCHOR_PRODUCES:
        store.create_link("produces", cid, comp)
    for a, b in ANCHOR_SUPPLIES:
        store.create_link("supplies_to", a, b)
    for a, b in ANCHOR_COMPETITION:
        store.create_link("competes_with", a, b)
        store.create_link("competes_with", b, a)


# 锚点监控范围：锚点 + 自我中心网络内公司（供公告/行情拉取）
ANCHOR_WATCH = [cid for cid, *_ in ANCHOR_COMPANIES]

# 供抽取器做名称匹配
ANCHOR_NAMES = {name: cid for cid, name, *_ in ANCHOR_COMPANIES}
