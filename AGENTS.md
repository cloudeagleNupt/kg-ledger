# AGENTS.md — KG-Ledger 项目指南

> 本文件面向 AI 编码代理，假设读者对本项目一无所知。内容以仓库实际代码为准，
> 发现与本文不一致时以代码为准并更新本文。

## 项目概览

KG-Ledger 是一个**面向企业合规场景的反洗钱/可疑交易监测系统**，以 Palantir
Foundry Ontology 三层架构（语义层 / 动力层 / 动态层）为蓝本。核心设计原则：

- **可疑判定完全由确定性规则（R1–R5）在本体图谱上推理完成**，命中即带完整
  证据链（规则条款、交易明细、关系链）。
- **LLM 只辅助、不决断**：仅用于工商文本抽取、报告撰写、NL 查询规格生成；
  自由判断仅作对照组展示。
- **审计不可篡改**：每条决策经哈希链（`src/aml/audit_chain.py`）记录，
  `verify_chain()` 可检出并定位篡改。

基座为 vendored 的开源库 `third_party/foundry-ontology-open`（Palantir Foundry
Ontology 的社区复刻，Apache/MIT 系许可）。根项目许可证为 Apache-2.0。

仓库内还包含两个相对独立的部分：

- `src/codegraph/` —— 研究支线：仓库级分层代码索引原型（GraphRAG 式分层摘要 +
  类 HNSW 导航的可行性证伪实验，详见 README「研究支线」一节）。
- `industry_chain/` —— **独立子项目**（产业链图谱投研系统 ICG），有自己的
  `README.md`、`src/icg/`、`tests/`（186 个测试）与多个 `serve_*.py` 服务。
  改动前先读 `industry_chain/README.md`。

## 技术栈与依赖

- **Python 3.10+**（本机实测 3.10.10），主系统（`src/aml` + 入口脚本）**零第三方
  依赖，纯标准库**；没有根级 `pyproject.toml` / `requirements.txt`。
- `foundry_ontology` 包不通过 pip 安装：`src/aml/__init__.py` 在导入时把
  `third_party/foundry-ontology-open/`（扁平布局）注入 `sys.path`。
  因此**必须经由 `import aml...`（或直接插入 `src/` 路径）使用**，不能脱离
  本机制单独 import `foundry_ontology`。
- `.venv/` 中的可选依赖只服务于支线：`fastembed`/`onnxruntime`（codegraph 稠密
  嵌入实验）、`akshare` 等（industry_chain 真实行情抓取）。主流程不需要它们。
- codegraph 用 HF 模型时需 `HF_ENDPOINT=https://hf-mirror.com` 与
  `HF_HUB_DISABLE_XET=1`（本机网络环境）。

## 构建与运行命令

无需构建。常用入口（均在仓库根目录执行）：

```bash
python run_demo.py              # 完整流水线 → demo/index.html + outputs/（audit.csv/sar.json/audit_chain.json）
python run_benchmark.py         # 24 个带标签账户的规则 vs LLM 混淆矩阵基准
python run_sanctions_eval.py    # OpenSanctions 真实制裁名单上的穿透问答评测
python run_amlsim_eval.py       # IBM AMLSim 大规模样本（2 万账户）三方对比
python ask.py "哪些账户被标记为可疑？"   # NL 查询 CLI（无参数进入交互模式）
python serve.py                 # Web 服务，默认 http://127.0.0.1:8000/
```

Web 路由：`/` 报告页 · `/ask` NL 查询页 · `/api/ask?q=` · `/api/objects/<类型>` ·
`/api/audit` · `/api/audit/verify`。局域网共享用 `--host 0.0.0.0`；
公网暴露须设 `AML_WEB_TOKEN`（见「安全注意事项」）。

## 测试

```bash
cd tests && python -m unittest discover -v    # 95 个测试，全部离线可跑（约 70 秒）
cd industry_chain/tests && python -m unittest discover -v   # 子项目 186 个测试
```

- 框架为标准库 `unittest`（无 pytest）；`tests/_bootstrap.py` 负责把 `src/`
  加入 `sys.path`，因此**必须在 `tests/` 目录内运行 discover**。
- 测试全部确定性离线运行：未配置 LLM 时使用 `MockLLM`（`src/aml/llm.py`），
  评测类测试中"纯 LLM"臂为确定性模拟。
- 新增功能应配套 unittest 用例；rules 变更须更新 `tests/test_rules.py`。

## 代码组织

```
src/aml/                  主系统（AML 本体 + 规则引擎）
  ontology_def.py         语义层+动力层定义（8 种 ObjectType、LinkType、ActionType）
  dataset.py              合成数据集（两个洗钱环 + 正常对照组）
  rules.py                R1–R5 确定性规则引擎（证据链内嵌于每次命中）
  benchmark.py            带标签基准 + 混淆矩阵评测器
  graph_analysis.py       隐藏链接发现（allShortestPaths BFS）
  svg_graph.py            自包含 SVG 图谱渲染（零 JS 依赖）
  nl_query.py             NL→JSON 查询 DSL，Schema 校验防幻觉
  llm.py                  可插拔 LLM（OpenAI 兼容 API / 离线 MockLLM）
  audit_chain.py          审计哈希链（seq + 前向 checksum）
  agent.py                流水线编排：抽取→装载→规则→审计动作→对比
  report.py               demo/index.html 生成器
  sanctions.py, amlsim_eval.py   两个真实数据评测臂
src/codegraph/            研究支线：分层代码索引（index/repo_index/repobench/eval_retrieval）
industry_chain/           独立子项目（src/icg/，自有 README 与测试）
third_party/              vendored 基座 foundry-ontology-open 与 IBM AMLSim
data/                     数据快照（sanctions/amlsim/repobench，gitignore 不入库）
outputs/                  运行产物（gitignore）
demo/index.html           生成的演示报告页
docs/                     测试报告（PDF/HTML）及生成脚本
tools/                    cloudflared 隧道、打包脚本等
```

## 代码风格与约定

- 语言：注释、文档、演示输出主要为**中文**；模块 docstring 多为英文，中英文
  并存是现状，保持所在文件既有风格。
- 主系统坚持**纯标准库**——新增第三方依赖前先确认确有必要并在讨论中说明；
  codegraph / industry_chain 的可选依赖不得渗漏进 `src/aml` 主流程。
- 广泛使用类型注解；模块顶部 docstring 说明用途与运行方式；入口脚本用
  `sys.path.insert(0, str(ROOT / "src"))` 模式引导导入。
- LLM 相关代码必须保持"辅助不决断"边界：任何由 LLM 生成的结构化内容
  （实体、查询规格）入库/执行前必须经过本体 Schema 校验（`validate_spec` 等）。
- 新增 AML 规则遵循既有模式：命名规则 → 图谱上求值 → 命中携带完整证据链；
  约 70 行确定性代码可接入一条新 typology。
- ActionType 写操作（FlagTransaction/FlagAccount/FileSAR）强制 `rule_ids`
  非空——禁止无依据判定，改动时不得绕过该校验。

## 环境变量

| 变量 | 作用 | 默认 |
|---|---|---|
| `AML_LLM_API_KEY` | 接入真实 OpenAI 兼容 LLM；不设则用确定性 MockLLM | 未设（离线） |
| `AML_LLM_BASE_URL` | LLM 端点 | `https://api.moonshot.cn/v1` |
| `AML_LLM_MODEL` | 模型名 | `moonshot-v1-8k` |
| `AML_WEB_TOKEN` | Web 公网模式令牌（见下） | 未设（内网模式） |
| `HF_ENDPOINT` / `HF_HUB_DISABLE_XET` | codegraph 下载 HF 模型的镜像通道 | — |

`.env.local`（gitignore）存放本机密钥，**不得读取、复制或外发其内容**。

## 安全注意事项

- `serve.py` 默认绑定 `127.0.0.1`。对外暴露前必须设 `AML_WEB_TOKEN`：
  `/ask` 与 `/api/*` 需 `?token=` 或 `Authorization: Bearer`，查询接口限流
  10 次/分钟/IP（防 LLM 额度被刷）；报告页 `/` 公开。
- **公网隧道代码仅限本地、禁止提交**（2026-12 约定）：cloudflared 隧道、
  `serve_portal.py` 的公网视图 / `/svc/*` 反向代理 / 外网令牌鉴权
  （`KG_PORTAL_TOKEN`）以**未提交的工作区修改**形式保留在以下文件中，仅供
  本机演示使用，不得进入任何 commit：
  `README.md`（公网访问段落）、`industry_chain/serve_portal.py`、
  `industry_chain/run_all_services.ps1`、`stop_all_services.ps1`、
  `watch_services.ps1`、`industry_chain/tests/test_run_pool.py`（TestTokenAuth）。
  提交前用 `git status` 核对，**禁止 `git add -A` 或 `git commit -a`**，
  只按路径显式 add；若误提交，需重写历史清除。
- **锚点真实标识仅限本地、禁止提交**（2026-12 约定）：发布版中锚点
  替换为合成标识（示例新材 999806 / S999806 / kb_anchor）；本地以未提交修改
  保留真实锚点标识（真实公司名/代码/kb 目录名——不写进本文档，也禁止写入
  任何 commit、issue、PR 描述），涉及约 27 个文件
  （`industry_chain/src/icg/anchor_data.py`、其余 icg 模块、serve_*、
  tests/、tools_*、industry_chain/README.md、index.html、.gitignore），
  以 `git status` 中这些文件的 modified 状态为准；同业公司与算力链标的
  （seed_data.py 等）为公开成分，发布版保留原样。
- `data/`、`outputs/`、`Ref/`、`Students/` 等被 .gitignore 排除（闭源数据与
  个人材料），不要提交；`outputs/` 与 `demo/index.html` 是运行产物，可被重新生成。
- 评测数据来自 OpenSanctions（署名使用，商用需其授权）与 IBM AMLSim。

## 常见坑

- `import foundry_ontology` 失败 → 没有先 import `aml`（路径注入在
  `src/aml/__init__.py`），或没把 `src/` 加进 `sys.path`。
- 测试报模块找不到 → 必须在 `tests/` 目录内运行 `python -m unittest discover`。
- README 中"60 个测试 / 36 例"已过时，当前根测试为 **95 个**（2026-12 实测通过）。
- Windows 控制台输出中文：入口脚本已 `sys.stdout.reconfigure(encoding="utf-8")`，
  新增入口脚本请沿用。
