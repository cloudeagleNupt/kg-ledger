# KG-Ledger · 本体驱动的合规与研究引擎

**主系统：反洗钱/可疑交易识别** —— 面向企业合规场景的监测系统，以 Palantir Foundry Ontology 架构为蓝本。
**子系统：产业链图谱投研（ICG）** —— 供应链图谱 / 事件入库 / 资金流向分析（`industry_chain/`，合成示例锚点，自带 README 与测试）。

> **商业化定制 / 部署交付 / 规则库共建**：请联系 cloudeagle_bupt@sina.com
**目标不是证明某种技术更强，而是回答企业反洗钱的三个现实问题**：

1. **告警要多少人工复核？** —— 传统大额阈值规则误报率高，分析师大量时间
   浪费在正常客户上；本系统对同一批数据零误报（基准评测见下）
2. **监管检查能不能过？** —— 大额报告标准按人民银行令〔2016〕第3号第五条
   分档执行；每条结论自带规则条款、交易明细、关系链与不可篡改的审计日志；
   SAR 生成→复核→上报全流程闭环且留痕
3. **漏掉的风险有多大？** —— 漏报账户明示列出（含现有规则未覆盖的跑分模式），
   新 typology 以约 70 行确定性规则接入

LLM 在系统中的角色被刻意限制为**辅助**：工商文本抽取、报告撰写、自然语言
查询接口；可疑判定完全由确定性规则在本体图谱上推理完成。

基座为社区开源实现 [foundry-ontology-open](https://github.com/cloudbadal007/foundry-ontology-open)
（vendored 于 `third_party/`），规则设计借鉴 [palantir/policy-bot](https://github.com/palantir/policy-bot)
的"命名规则 → 可评估判定 → 状态与原因"模型。

## 适用场景

- 城商行/农商行、支付机构反洗钱合规（现有规则引擎误报高、审计链路缺失）
- 跨境电商/外贸企业的交易监测
- 招投标围标串标识别（多家投标方共用地址/设备/实控人——与 R3 同构）
- 信贷团伙骗贷、保险欺诈团伙识别

## 快速开始

无需安装任何依赖（纯标准库，Python 3.10+）：

```bash
python run_demo.py          # 跑完整流水线，生成 demo/index.html + outputs/
python run_benchmark.py     # 量化基准：规则 vs LLM 混淆矩阵（24 个带标签账户）
python ask.py "哪些账户被标记为可疑？"   # NL 查询（无参数进入交互模式）
python serve.py             # Web 服务：http://127.0.0.1:8000/（报告页 + /ask + JSON API）
cd tests && python -m unittest discover -v   # 60 个测试
```

Web 路由：`/` 报告页 · `/ask` NL 查询页 · `/api/ask?q=` 查询 JSON ·
`/api/objects/<类型>` 对象浏览 · `/api/audit` 审计日志。
默认绑定 `127.0.0.1`，局域网共享用 `python serve.py --host 0.0.0.0`。

### 访问控制

本系统仅供本机/局域网使用，不含公网隧道等对外暴露通道。局域网共享时建议设
`AML_WEB_TOKEN` 环境变量启用令牌认证（`/ask` 与 `/api/*` 需 `?token=` 或
`Authorization: Bearer`），查询接口限流 10 次/分钟/IP（防 LLM 额度被刷）；报告页 `/` 公开。

---

## 研究支线：codegraph（仓库级分层代码索引原型）

目标：验证"GraphRAG 式分层摘要 + 类 HNSW 分层导航索引"在大型代码库上的可行性（论文方向）。
代码在 `src/codegraph/`，零依赖（TF-IDF + ast + 纯 Python 聚类）。

数据通道（本机网络实测）：huggingface.co 不可达 → `hf-mirror.com` 可用；
github.com 间歇重置 → `codeload.github.com` 稳定。RepoBench-R 已下载至 `data/repobench/`。

**v0 实测发现**（这正是原型的价值——先证伪再投入）：

| 发现 | 证据 | 推论 |
|---|---|---|
| RepoBench-R 检索池极小（easy≈7/hard≈18 条） | test/easy+hard 各 400 样本实测 | 它只能评检索核心质量，证明不了分层价值；分层价值必须在完整仓库上证明 |
| TF-IDF 平面基线在仓库级 recall@5=50%（603 单元全评分） | Flask 主仓实测 | 基线可复现、可当对照 |
| 朴素 beam 下潜随 TF-IDF 质心导航，金标准文件落入子树率仅 7% | 同上，逐查询追踪 | 词袋相似度对"短查询 vs 子树聚合"无区分力（蛇形标识符不分词加剧词汇错配） |
| 质心均值稀释独特词元 → 换 max-pooling 收益甚微 | beam 扫描曲线 | 瓶颈在相似度底座（词袋），不在导航结构 |
| 文件系统层级浅而平，纯路径分层无引导力 | Flask 结构分析 | 需"结构分层 + 过宽处内容聚类"混合（已实现 `_densify`） |

**v0.1 决定性实测（Flask 603 单元，bge-small-en 嵌入，fastembed/onnxruntime 本地推理）**：

| 配置 | 下潜覆盖率 | 分层 recall@5 | 平面 recall@5 |
|---|---|---|---|
| TF-IDF 原始 | 7% | 6.7% | 50.0% |
| TF-IDF + 子词切分 | 13% | 13.3% | 83.3% |
| 稠密嵌入（beam=2 / 8） | **0% / 3%** | 0% / 3.3% | **100%** |

**机制诊断（证伪的证据链闭合）**：单元两两余弦 p50=0.654（同仓库代码语义高度均匀），
查询-金标准余弦均值 0.833（叶子级信号清晰可分）。**叶子级判别优秀、子树聚合判别失灵**——
同包文件的语义邻域本就重叠，聚合向量把"该文件"和"隔壁文件"压成同一团。
这解释了 HNSW 式"摘要高速层"在仓库内为何失效：不是嵌入不行，是**仓库内语义均匀性
使任何聚合路由都失去区分度**（瓶颈在路由，不在排序）。

**对论文方向的修正**：放弃"摘要节点当 HNSW 高速层"的设想。可行架构反转为——
**叶子级 ANN 检索（HNSW 的正确用法）+ 分层摘要只做理解与压缩（GraphRAG 的本来定位），
摘要参与上下文构造，不参与路由**。这个"先证伪再立论"的过程本身就是论文里
有价值的一节（intra-repo semantic uniformity defeats aggregate routing）。

嵌入缓存于 `data/flask_embed_cache.pkl`（重测秒级）；数据通道：HF 模型须
`HF_ENDPOINT=https://hf-mirror.com` + `HF_HUB_DISABLE_XET=1`（本机网络）。

接入真实 LLM（OpenAI 兼容接口，可选）：

```bash
export AML_LLM_API_KEY=sk-...
export AML_LLM_BASE_URL=https://api.moonshot.cn/v1   # 默认值
export AML_LLM_MODEL=moonshot-v1-8k                  # 默认值
python run_demo.py
```

未配置时使用确定性 MockLLM：抽取表现为"合格的信息抽取器"，自由判断列
刻意复现纯 LLM 的典型失败模式（无依据结论、幻觉关联、漏判、误判），
保证离线状态下对比演示依然成立。

## 架构（Palantir 三层本体）

```
┌─ 动态层  AuditLog（不可篡改）+ FileSAR 角色校验(aml_analyst)
│          审计哈希链（audit_chain.py）：每条记录带序号+前向校验和，
│          verify_chain() 检出并定位篡改；/api/audit/verify 在线验证
├─ 动力层  ActionType: FlagTransaction / FlagAccount / FileSAR / ReviewSAR
│          FileSAR 强制校验：rule_ids 非空 —— 禁止无依据上报
├─ 语义层  ObjectType: Person Company Customer Account Transaction
│                     Address Device SARReport
│          LinkType:  person_controls / company_owns_account /
│                     account_registered_at / account_uses_device / ...
└─ 推理层  AML 规则 R1–R4 在图谱上求值，命中即带完整证据链
```

| 规则 | 名称 | 判定逻辑 |
|---|---|---|
| R1 | 大额交易 | 央行〔2016〕3号令分档：非自然人 ≥ 200 万 / 自然人境内 ≥ 50 万 / 自然人跨境 ≥ 20 万（交易级监测，不单独令账户可疑） |
| R2 | 快进快出 | 大额流入后 2 小时内转出 ≥ 80% |
| R3 | 关联账户集中交易 | 共用地址/设备的 ≥2 账户 4 小时内向同一目标转账合计 ≥ ¥1,000,000（识别化整为零） |
| R4 | 空壳企业特征 | 注册资本 ≤ 10 万 + 虚拟/挂靠地址 + 转出规模 ≥ ¥1,000,000 + 附言与经营范围不符 |
| R5 | 循环转账 | 资金经 3–4 户按时间序回流原点，72h 内总额 ≥ 60 万，逐跳保留 ≥ 70%（资金回流/过账） |

## 基准评测（企业运营对比）

`run_benchmark.py` 在 24 个带标签账户（14 正常 / 10 洗钱，含双向难点样本）
上对比三种方案的企业运营指标：

```
方案                 告警量  误报  漏报  误报复核工时  证据完整度  精确率/召回率
传统大额规则(现状)     2      2    10      2.0h        0%      0% / 0%
纯 LLM 判定           7      5    8       5.0h        0%     29% / 20%
本系统(本体+规则)      9      0    1       0.0h      100%   100% / 90%
```

传统方案的 2 条告警全部误伤正常客户（供应链大额付款、家庭集资购房），
10 个洗钱账户全部漏报——这正是多数机构规则引擎的真实痛点。
离线时"纯 LLM"列为朴素阈值直觉模拟；设 `AML_LLM_API_KEY` 后同一评测器
直接给真实模型输出打分。

## 真实公开数据对比：纯 LLM vs LLM+本体

`run_sanctions_eval.py` 在**真实、每日更新的公开数据**上对比：
UN 安理会 + EU FSF 制裁名单（[OpenSanctions](https://www.opensanctions.org)，
快照见 `data/sanctions/`，共 5,136 自然人 + 1,995 实体 + 2,519 地址 +
2,776 条地址链接）。35 道制裁穿透问题，地面真值由图谱确定性推导：

```
题型                     纯 LLM(RAG式)   LLM+本体
T1 名单归属(单记录)           100%         100%
T2 共用地址(实体消解)            0%         100%
T3 关联路径(多跳)               50%         100%
T4 地址计数(聚合)                0%         100%
总体                           43%         100%
```

成本对比同样关键：LLM+本体每题提示词仅 ~341 字符（工具说明+问题+一次
工具调用 JSON），纯 LLM 即使只做检索式回答也需 ~2,694 字符；若要在上下文中
看全相关记录则需全量 1,720 万字符（≈430 万 token）入场——不可行。
**结论：结构穿透类问题上，LLM+本体 更准且更便宜；单记录事实题两者打平。**

离线时双臂为确定性模拟（纯 LLM 侧 = RAG 检索式字面回答）；设
`AML_LLM_API_KEY` 后同一评测器对真实模型输出打分。
数据来源：© OpenSanctions contributors，按条款署名使用；商用需其授权。

**真实模型实测（moonshot-v1-8k，2026-08-27 跑批）**：总体准确率
纯 LLM 57% vs LLM+本体 100%；真实计费 token（API usage）
纯 LLM 45,320 vs LLM+本体 6,822（**6.6 倍成本差**）。T2/T4 上真模型
同样崩塌（0%/20%），且其 T2 答案普遍存在编造实体名现象。
首轮实测还暴露并修复了一个工具接地问题：题目未含实体 ID 时模型只能
猜测标识——这本身就是"Schema 接地"价值的实证。

**真实模型基准实测（24 账户，moonshot-v1-8k）**：

```
方案                 告警量  误报  漏报  误报复核工时  证据完整度  精确率/召回率
传统大额规则(现状)     2      2    10      2.0h        0%      0% / 0%
纯 LLM 判定          17      9    2       9.0h        0%     47% / 80%
本系统(LLM+本体)      9      0    1       0.0h      100%   100% / 90%
```

真模型的失败形态极具说服力：9 个误报中 6 个来自同一户**正常家庭集资购房**
（购房者+四位家人+开发商被整体误判为"资金归集"）；2 个漏报恰好是需要
结构合成的模式（空壳走账、循环回流环成员）。同时它也抓到 1 个规则未覆盖
的跑分账户——证明正确定位是 **LLM 做模糊模式提示（辅助），本体+规则做
判定与审计（主责）**。

## LLM 的边界（只辅助，不决断）

1. **抽取**：从工商登记文本（非结构化）抽出 Company/Address 实体与
   `is_virtual` 语义属性，经 ObjectType Schema 校验后入库；
2. **解释**：把规则命中的结构化事实转写成报告正文（提示词明确禁止
   添加事实之外的任何内容）；
3. **查询**：NL 查询时 LLM 只生成结构化查询规格（JSON DSL），
   规格必须通过本体 Schema 校验才能执行（见下）；
4. **对照组**：同一批账户档案交给 LLM 自由判断，作为 demo 左列展示——
   系统自身的判定完全不参考它。

## 图谱推理能力

- **隐藏链接发现**（`graph_analysis.py`）：借鉴 AEGIS 的 allShortestPaths，
  在实体对之间搜索**不经过交易对象**的最短路径——直接资金往来是显性
  证据，共用地址/设备与实控链条才是图谱独有的发现。注册为本体函数
  `find_hidden_links`，供 Agent 作为一等能力调用。例：A1001 与 A8888
  无直接交易，但 `A1001 ←持有- 恒信贸易 ←实控- 王某 -持有→ A8888`。
- **图可视化**（`svg_graph.py`）：自包含 SVG（零 JS 依赖），分层布局
  展示全量图谱，可疑账户/被标记交易高亮，悬停查看详情；每条隐藏链路
  另有路径小图。
- **NL 查询接口**（`nl_query.py`，借鉴 AEGIS 的 NL→Cypher 防幻觉设计）：
  LLM 先读 Schema"说明书"，再产出 JSON 查询规格；`validate_spec` 对照
  本体逐字校验——编造的对象类型、属性、关系、运算符在执行前全部被拦截。

## 目录

```
third_party/foundry-ontology-open/   # Palantir Foundry Ontology 开源复刻（基座）
src/aml/
  ontology_def.py   # 语义层+动力层定义（对象/关系/动作）
  dataset.py        # 合成数据集：两个洗钱环 + 正常对照组
  rules.py          # R1–R5 规则引擎（证据链内嵌于每次命中）
  benchmark.py      # 带标签基准数据集 + 混淆矩阵评测器
  graph_analysis.py # 隐藏链接发现（allShortestPaths BFS + 本体函数）
  svg_graph.py      # 自包含 SVG 图谱渲染
  nl_query.py       # NL→结构化查询 DSL（Schema 校验防幻觉）
  llm.py            # 可插拔 LLM（真实 API / 离线 Mock）
  agent.py          # 流水线：抽取→装载→规则→审计动作→对比
  report.py         # demo/index.html 生成器
run_demo.py         # 一键入口
ask.py              # NL 查询 CLI
tests/              # unittest，36 例
demo/index.html     # 生成的对比页面（图谱/判定对比/隐藏链接/SAR/NL查询/审计）
outputs/            # audit.csv + audit_chain.json（哈希链审计）+ sar.json（可疑交易报告）
```

## 场景设定

- **环 A（快进快出+大额）**：恒信贸易 A1001 收 ¥2,000,000 后 100 分钟内
  转 85% 至境外账户 → 命中 R2、R4（R1 交易级标记留痕）；
- **环 B（关联账户集中转账+化整为零）**：三家共用集群注册地址与同一设备
  的空壳公司，各转 49 万（均低于大额阈值）至同一个人账户 A8888 →
  命中 R3，归集目标 A8888 一并标记；
- **对照组**：进出口公司、餐饮企业、工资账户，正常经营流水 → 零误报。
