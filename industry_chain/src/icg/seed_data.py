"""AI 算力硬件链种子图谱（v1 手工播种）。

关系以公开常识为准（券商研报产业链梳理的共识部分）；仅供演示与研究，
不构成投资建议。链条自上而下：硅片/设备 → 晶圆代工 → AI 芯片（GPU/ASIC）
→ 封装测试 → 服务器整机 → 数据中心配套（光模块/PCB/散热/电源）。
"""

# (id, 名称, 代码, 交易所, 环节, 是否上市)
COMPANIES = [
    ("NVDA", "英伟达", "NVDA", "NASDAQ", "AI芯片", True),
    ("S600584", "长电科技", "600584", "SH", "封装测试", True),
    ("S002156", "通富微电", "002156", "SZ", "封装测试", True),
    ("S002185", "华天科技", "002185", "SZ", "封装测试", True),
    ("S688981", "中芯国际", "688981", "SH", "晶圆代工", True),
    ("S688347", "华虹公司", "688347", "SH", "晶圆代工", True),
    ("S688041", "海光信息", "688041", "SH", "AI芯片", True),
    ("S688256", "寒武纪", "688256", "SH", "AI芯片", True),
    ("HW", "华为", "", "未上市", "AI芯片", False),
    ("S300308", "中际旭创", "300308", "SZ", "光模块", True),
    ("S300502", "新易盛", "300502", "SZ", "光模块", True),
    ("S300394", "天孚通信", "300394", "SZ", "光器件", True),
    ("S002463", "沪电股份", "002463", "SZ", "PCB", True),
    ("S002916", "深南电路", "002916", "SZ", "PCB", True),
    ("S601138", "工业富联", "601138", "SH", "服务器整机", True),
    ("S000977", "浪潮信息", "000977", "SZ", "服务器整机", True),
    ("S603019", "中科曙光", "603019", "SH", "服务器整机", True),
    ("S002837", "英维克", "002837", "SZ", "液冷散热", True),
    ("S301018", "申菱环境", "301018", "SZ", "液冷散热", True),
    ("S688120", "华海清科", "688120", "SH", "半导体设备", True),
    ("S688012", "中微公司", "688012", "SH", "半导体设备", True),
    ("S002371", "北方华创", "002371", "SZ", "半导体设备", True),
    ("S688126", "沪硅产业", "688126", "SH", "硅片", True),
    ("S301308", "江波龙", "301308", "SZ", "存储模组", True),
    ("S603986", "兆易创新", "603986", "SH", "存储芯片", True),
]

# (id, 名称, 类别)
COMPONENTS = [
    ("C-SILICON", "半导体硅片", "材料"),
    ("C-EQUIP", "半导体设备", "设备"),
    ("C-FOUNDRY", "晶圆代工服务", "制造"),
    ("C-ASIC", "AI 芯片（GPU/ASIC）", "芯片"),
    ("C-HBM", "HBM 高带宽存储", "存储"),
    ("C-PKG", "封装测试服务", "封测"),
    ("C-OPT", "光模块/光器件", "网络互联"),
    ("C-PCB", "高端 PCB", "互连基板"),
    ("C-SERVER", "AI 服务器整机", "整机"),
    ("C-COOL", "液冷散热系统", "配套"),
]

# 组件上游关系：A upstream_of B（A 是 B 的上游）
COMPONENT_UPSTREAM = [
    ("C-SILICON", "C-FOUNDRY"),
    ("C-EQUIP", "C-FOUNDRY"),
    ("C-EQUIP", "C-PKG"),
    ("C-FOUNDRY", "C-ASIC"),
    ("C-HBM", "C-ASIC"),
    ("C-PKG", "C-ASIC"),
    ("C-ASIC", "C-SERVER"),
    ("C-OPT", "C-SERVER"),
    ("C-PCB", "C-SERVER"),
    ("C-COOL", "C-SERVER"),
]

# 公司生产/提供组件
COMPANY_PRODUCES = [
    ("S688126", "C-SILICON"),
    ("S688120", "C-EQUIP"), ("S688012", "C-EQUIP"), ("S002371", "C-EQUIP"),
    ("S688981", "C-FOUNDRY"), ("S688347", "C-FOUNDRY"),
    ("NVDA", "C-ASIC"), ("S688041", "C-ASIC"), ("S688256", "C-ASIC"), ("HW", "C-ASIC"),
    ("S301308", "C-HBM"), ("S603986", "C-HBM"),
    ("S600584", "C-PKG"), ("S002156", "C-PKG"), ("S002185", "C-PKG"),
    ("S300308", "C-OPT"), ("S300502", "C-OPT"), ("S300394", "C-OPT"),
    ("S002463", "C-PCB"), ("S002916", "C-PCB"),
    ("S601138", "C-SERVER"), ("S000977", "C-SERVER"), ("S603019", "C-SERVER"),
    ("S002837", "C-COOL"), ("S301018", "C-COOL"),
]

# 公司间供货关系（公开常识层面）
COMPANY_SUPPLIES = [
    ("S688981", "S688041"), ("S688981", "S688256"),      # 代工 → 芯片设计
    ("S600584", "S688041"), ("S600584", "NVDA"),          # 封测 → 芯片
    ("S002156", "NVDA"),
    ("S601138", "NVDA"),                                   # 整机代工 → 英伟达链
    ("S300308", "NVDA"), ("S300502", "NVDA"),              # 光模块 → 海外算力链
    ("S688120", "S688981"), ("S002371", "S688981"),        # 设备 → 代工
    ("S688120", "S600584"), ("S002371", "S600584"),        # 设备 → 封测（长电）
    ("S002371", "S002185"), ("S688012", "S002185"),        # 设备 → 封测（华天）
    ("S688012", "S002156"),                                # 设备 → 封测（通富）
    ("S688126", "S688981"),                                # 硅片 → 代工
    ("S002463", "S601138"), ("S002916", "S601138"),        # PCB → 整机
    ("S002837", "S601138"),                                # 散热 → 整机
]

# 竞争关系
COMPETITION = [
    ("S300308", "S300502"),                      # 光模块双雄
    ("S600584", "S002156"), ("S600584", "S002185"), ("S002156", "S002185"),  # 封测三强
    ("S601138", "S000977"), ("S000977", "S603019"),  # 服务器整机
]


def load_seed(store) -> None:
    """幂等载入种子图谱（已存在的对象跳过）。"""
    for cid, name, ticker, exch, sector, listed in COMPANIES:
        if not store.get(cid):
            store.create("Company", {
                "company_id": cid, "name": name, "ticker": ticker,
                "exchange": exch, "sector": sector, "listed": listed,
            }, created_by="seed")
    for cid, name, cat in COMPONENTS:
        if not store.get(cid):
            store.create("Component", {"component_id": cid, "name": name, "category": cat},
                         created_by="seed")
    for src, tgt in COMPONENT_UPSTREAM:
        store.create_link("upstream_of", src, tgt)
    for cid, comp in COMPANY_PRODUCES:
        store.create_link("produces", cid, comp)
    for src, tgt in COMPANY_SUPPLIES:
        store.create_link("supplies_to", src, tgt)
    for a, b in COMPETITION:
        store.create_link("competes_with", a, b)
        store.create_link("competes_with", b, a)


# 供抽取器做名称匹配
SEED_NAMES = {name: cid for cid, name, *_ in COMPANIES}
SEED_ALIASES = {
    "英伟达": "NVDA", "NVIDIA": "NVDA", "Nvidia": "NVDA",
    "华为": "HW", "昇腾": "HW",
}
