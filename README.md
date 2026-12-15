<p align="center">
  <a href="https://www.tencentcloud.com/act/pro/cps?intl_cps_key=2f4a8cf72cac09dbb3628515d50f836e" target="_blank" rel="sponsored noopener noreferrer">
    <img src="https://lvsir18.github.io/assets/img/tencent-cloud-promo.svg?v=2" width="100%" alt="腾讯云国际站限时特惠：Lighthouse、CVM 云服务器、云数据库低至 $1.68/月起（推广）">
  </a>
</p>
<p align="center"><sub>推广</sub> · <strong><a href="https://www.tencentcloud.com/act/pro/cps?intl_cps_key=2f4a8cf72cac09dbb3628515d50f836e" target="_blank" rel="sponsored noopener noreferrer">腾讯云国际站热门云产品限时特惠，低至 $1.68/月起 →</a></strong></p>

<div align="center">

# GoldAgent

### 面向黄金市场研究的全栈、可观测、可评测 AI Agent

让大模型自主选择行情、技术指标、实时新闻、预测、持仓、回测与个人知识库工具，  
再经过来源核验与金融安全护栏，生成有数据依据的研究结论。

[English](README_EN.md) · [快速开始](#快速开始) · [系统架构](#系统架构) · [技术实现](#技术栈与实现落点) · [测试与评测](#测试与评测)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.116+-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/Agent-LangGraph-1C3C3C)
![Next.js](https://img.shields.io/badge/Next.js-15-black?logo=next.js)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Delivery-Docker-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

</div>

> [!IMPORTANT]
> GoldAgent 是研究与决策辅助系统，不连接券商、不执行交易、不承诺收益。外部数据不可用时返回明确错误，不用虚构行情或新闻掩盖失败。

## Agent 对话工作台

模型根据问题动态选择工具；右侧 `Agent Activity` 展示当前阶段和真实工具执行事实，不暴露隐藏推理。

<p align="center">
  <img src="docs/assets/goldagent-agent-chat.png" alt="GoldAgent Agent 对话与工具活动界面" width="100%" />
</p>

## 为什么做 GoldAgent

### 本轮产品迭代

从“问完即走”的聊天工具，向可核查、可保存、可复访的黄金研究流程演进：

- 今日市场与持仓参考影响 → 研究模板 / 新闻一键研究 → 工具证据 → 任务记录 → 报告预览与认证下载。
- 修复回测账本对账、预测评估周期、旧上下文残留和流式尾部等待；提供回归测试。
- 快速 / 深入研究有明确轮数、输出与超时预算；只读工具限并发、同 Run 重复请求合并。

设计取舍、改造原因、验证证据和面试讲解见 [产品迭代记录](docs/PRODUCT_ITERATION.md)。尚未实现的定时监控、持久化任务队列等仍列在 [路线图](ROADMAP.md)，不作为当前功能宣传。

金融 Agent 的难点并不是让模型“谈论市场”，而是让它在实时性、确定性计算、数据来源、用户隔离和风险表达之间建立可靠边界。

GoldAgent 将这些问题拆成一套可落地的工程方案：

- **模型负责决策，工具负责事实**：LLM 根据问题动态选择工具；价格、指标、盈亏、回测等结果由确定性服务计算。
- **数据可追溯**：行情携带来源、直接/推导类型、更新时间和陈旧状态；Agent 回答前统一核验工具结果。
- **实时新闻有明确时间策略**：优先最近 72 小时，结果不足时扩展到 14 天，并保留媒体来源与发布时间。
- **金融风险有显式护栏**：过滤保证收益式表达，缺少持仓上下文时拒绝给出伪精确仓位，并统一追加风险说明。
- **持仓与个性化设置进入 Agent 上下文**：保存一次持仓、风险偏好、回答语言和风格，后续对话自动使用，无需重复输入。
- **从 Demo 到可部署系统**：包含认证、多用户数据、异步 API、SSE 进度、PostgreSQL/pgvector、CI、Docker Compose、测试与离线评测。

## 项目一览

| 维度 | 已实现内容 |
|---|---|
| Agent | LangGraph 循环编排、自动工具选择、最大步数、超时重试、结果核验、金融护栏、Checkpointer |
| 工具 | 最多 **13 个**类型化工具：现价、历史行情、技术指标、黄金因子、新闻、预测、持仓、回测、三类研究计算、受限财务算术、知识库（按用户注册） |
| 产品 | Dashboard、Market Analysis、Agent Chat、Forecast、Backtest、Portfolio、News、Knowledge、Reports、Research Tasks、Settings |
| API | FastAPI 路由覆盖认证、会话、市场、Agent、资产与知识库 |
| 质量 | **63 条 / 12 类** Agent 评测场景，离线工作流回归 + 真实模型测评，pytest / Vitest / Playwright / GitHub Actions |
| 交付 | Python 3.12、Node.js 22、PostgreSQL 16 + pgvector、Docker Compose |

## 产品界面

### 黄金市场仪表盘

实时展示 AU0 最新成交、周期涨跌、数据来源、交易时间、K 线和关键技术指标。

<p align="center">
  <img src="docs/assets/goldagent-dashboard.png" alt="GoldAgent 黄金市场仪表盘" width="100%" />
</p>

### 实时黄金新闻

优先展示最近 72 小时新闻，数量不足时扩展到 14 天，并保留媒体来源与发布时间。

<p align="center">
  <img src="docs/assets/goldagent-market-news.png" alt="GoldAgent 实时黄金新闻" width="100%" />
</p>

## 核心能力

### 1. 动态工具调用 Agent

所有工具通过 Pydantic Schema 和 LangChain `StructuredTool` 暴露给模型，Gateway 使用 `tool_choice=auto`。Supervisor 只执行模型实际选择的工具，并把结果作为观察值返回模型继续规划。

例如问题：

```text
结合当前 AU0 行情、技术指标和最近美联储新闻，分析黄金短期风险，并说明数据来源。
```

可能形成如下执行链：

```mermaid
sequenceDiagram
    participant U as User
    participant A as LangGraph Supervisor
    participant T as Typed Tools
    participant V as Verification & Guardrail

    U->>A: 提交研究问题
    A->>T: get_gold_spot_price
    A->>T: calculate_technical_indicators
    A->>T: search_financial_news
    T-->>A: 结构化结果 + 来源元数据
    A->>V: 候选回答 + 工具轨迹
    V-->>U: 经来源核验与金融护栏的结论
```

前端 `Agent Activity` 通过 SSE 只显示阶段与真实工具执行事实，不暴露隐藏思维链。

### 2. 可信行情与实时新闻

- AkShare 兼容 Provider 提供 AU0 国内黄金行情，并区分直接报价、推导数据、缓存和模拟数据。
- Tavily 新闻采用两级时间窗口：**72 小时优先，少于请求数量时补充 14 天内结果**。
- 新闻按 URL 去重，超过 14 天或缺少发布时间的内容不会进入 Agent 上下文。
- Provider 失败会显式传播错误，不制造“看起来合理”的假数据。

### 3. 确定性金融计算

- 技术分析：MA、RSI、MACD、ATR、波动率、趋势、支撑位与阻力位。
- 预测：线性、移动平均、指数平滑与价格不变基准；可选本地 Kronos-mini / Chronos-Bolt Tiny，页面与 Agent 共用固定窗口对比、历史误差和失败状态。新模型默认关闭，当前 AU0 实测尚未击败价格不变基准，见 [接入与面试说明](docs/FORECAST_MODELS.md)、[真实模型对比](docs/FORECAST_BENCHMARK.md)。
- 黄金因子：独立 GC 期货参考、实际利率、广义美元指数（非 ICE DXY）和人民币汇率；区分当前快照与历史版本，API / Agent / 页面共用服务。严格研究需配置 FRED 访问；首轮 GC/AU0 真实评测中宏观 Ridge 尚未胜过价格不变基准，不替换默认预测，见 [研究协议](docs/GOLD_FACTOR_RESEARCH.md)及[真实结果](docs/GOLD_FACTOR_BENCHMARK.md)。
- 回测：信号执行使用 `shift(1)` 防止前视偏差，计入交易成本，并输出基准收益、最大回撤、夏普率、换手率与交易明细。
- 持仓：市值、盈亏、盈亏率、盈亏平衡点和计划加仓后的成本变化均由服务层计算。

### 4. 多用户知识库与持久化

- PDF/文本上传、切块、Embedding、余弦相似度检索。
- 文档和 Chunk 按 `user_id` 隔离，避免跨用户召回。
- PostgreSQL + pgvector 用于生产；SQLite + local hash embedding 只作为本地 Demo。
- 会话、消息、Agent Run、工具轨迹、预测、回测、报告和知识资产统一持久化。

### 5. 可观测、安全与可评测

- JWT Access Token + Refresh Token、PBKDF2 密码哈希、CORS 与端点限流。
- Request ID、结构化 HTTP 日志、`/health` 与 `/ready` 探针。
- 评测覆盖工具选择、参数、执行成功率、来源、幻觉代理、安全、延迟、Token 与成本。
- CI 执行 Python 编译、pytest、TypeScript、Vitest 和 Next.js 生产构建。

## 系统架构

```mermaid
flowchart LR
    USER[Browser / User] --> UI[Next.js 15 Workbench]
    UI -->|REST + SSE| API[FastAPI /api/v1]
    API --> GRAPH[LangGraph Supervisor]
    GRAPH -->|tool_choice=auto| LLM[OpenAI-compatible LLM]
    GRAPH --> TOOLS[Structured Tool Registry]
    TOOLS --> MARKET[Market & Technical Services]
    TOOLS --> NEWS[Tavily News Provider]
    TOOLS --> QUANT[Forecast / Backtest / Portfolio]
    TOOLS --> RAG[User-scoped Knowledge RAG]
    MARKET --> AK[AkShare-compatible Provider]
    API --> DB[(PostgreSQL + pgvector)]
    GRAPH --> DB
    MCP[Gold Market MCP Server] --> MARKET
```

项目遵循 `API → Agent / Service → Provider` 分层：

- Router 负责协议和权限，不承载金融算法。
- Agent 负责工具选择与编排，不直接抓取数据。
- Service 负责确定性业务逻辑，便于单测和复用。
- Provider 隔离第三方数据与模型差异，失败语义保持一致。

## 技术栈与实现落点

| 层 | 技术 | 在项目中的体现 |
|---|---|---|
| Agent Runtime | LangGraph、LangChain Core | `backend/app/agent/graph.py` 状态图、循环工具调用、核验与护栏节点 |
| Tool Calling | StructuredTool、Pydantic | `backend/app/tools/` 中最多 13 个类型化工具与输入约束 |
| LLM Adapter | OpenAI-compatible API、httpx | `backend/app/llm/` 统一 MiMo/OpenAI-compatible 请求与 Tool Call 解析 |
| Backend | Python 3.12、FastAPI、Pydantic v2 | 异步 `/api/v1`、依赖注入、SSE、错误模型与 OpenAPI |
| Data & Quant | pandas、NumPy、pandas-ta、AkShare | `services/technical.py`、`forecast.py`、`backtest.py`、行情 Provider |
| Realtime News | Tavily、httpx、Tenacity | 72 小时优先/14 天补足、来源与发布时间、超时重试 |
| Persistence | SQLAlchemy 2 Async、Alembic | Repository 分层、用户/会话/运行/工具轨迹/研究资产模型 |
| Vector Search | PostgreSQL 16、pgvector | 用户隔离的文档 Chunk 与 Embedding 检索 |
| Frontend | Next.js 15、React 19、TypeScript | App Router、双语界面、Markdown 回答、响应式工作台、SSE Agent Chat |
| Client State | TanStack Query、Zustand | 服务端状态缓存、认证状态和 API 边界 |
| Visualization | ECharts、lightweight-charts | K 线、技术分析、预测与回测可视化 |
| Quality | pytest、Vitest、RTL、Playwright | Unit / Integration / Agent / API / E2E 与离线评测回归 |
| Delivery | Docker、Compose、GitHub Actions | 非 root 镜像、健康检查、三服务编排与 CI |

## 项目结构

```text
GoldAgent/
├── backend/app/
│   ├── agent/          # LangGraph、verification、financial guardrail
│   ├── api/            # FastAPI factory、middleware、routes
│   ├── core/           # dependency container、auth/security
│   ├── db/             # SQLAlchemy models、repositories、async sessions
│   ├── llm/            # provider-neutral LLM gateway
│   ├── providers/      # market、news、embedding adapters
│   ├── rag/            # parsing、chunking、tenant-scoped retrieval
│   ├── services/       # deterministic finance/domain logic
│   └── tools/          # Pydantic schemas + StructuredTool registry
├── frontend/           # Next.js financial research workbench
├── mcp_servers/        # reusable Gold Market MCP server
├── evals/              # datasets、evaluators、regression runners
├── tests/              # unit、integration、agent、API tests
├── docs/               # 当前系统架构与关键运行链路
├── scripts/            # legacy data migration utilities
└── docker-compose.yml  # PostgreSQL + Backend + Frontend
```

## 快速开始

### 方式一：Docker Compose（推荐）

要求：Docker Desktop 已启动。

```powershell
Copy-Item .env.example .env
# 编辑 .env，至少填写一个 OpenAI-compatible LLM Key
docker compose up --build -d
docker compose ps
```

启动后访问：

- Web：`http://localhost:3000`
- API：`http://localhost:8080`
- OpenAPI：`http://localhost:8080/docs`

停止服务：

```powershell
docker compose down
```

> `docker compose down` 不删除 PostgreSQL 数据卷；只有显式添加 `-v` 才会删除本地数据库数据。

### 方式二：本地开发

要求：Python 3.12+、Node.js 22+。

```powershell
# Backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
python run_backend.py

# Frontend（新终端）
Set-Location frontend
npm ci
npm run dev
```

## 配置

`.env.example` 是可公开的配置模板；请复制为不会被 Git 跟踪的 `.env` 后填写真实密钥。

```dotenv
LLM_PROVIDER=mimo
MIMO_MODEL=mimo-v2.6-pro
MIMO_API_KEY=your-key
TAVILY_API_KEY=your-key
DEMO_MODE=true
JWT_SECRET_KEY=replace-in-production
```

| 配置 | 是否必需 | 说明 |
|---|---|---|
| `MIMO_API_KEY` 或兼容模型 Key | 是 | Agent 规划与回答生成 |
| `TAVILY_API_KEY` | 新闻功能需要 | 实时金融新闻搜索 |
| `FRED_API_KEY` | 严格宏观历史评测需要 | 缺省仅展示当前宏观快照，不能回填历史 |
| `JWT_SECRET_KEY` | 生产必需 | JWT 签名，部署时必须替换 |
| `DATABASE_URL` | Compose 自动配置 | 本地可用 SQLite，生产使用 PostgreSQL |
| `EMBEDDING_*` | 生产语义检索需要 | Demo 默认使用明确标记的 local hash embedding |

不要提交 `.env`。任何曾经出现在仓库、日志或截图中的 Key 都应在服务商控制台轮换。

## 主要 API

| Domain | Endpoints |
|---|---|
| Auth | `POST /auth/register`、`/login`、`/refresh`、`/logout` |
| Market | `GET /market/summary`、`/history`、`/indicators`、`/factors` |
| Agent | `POST /chat/stream`、`GET /agent/runs/{id}/tools` |
| Sessions | 创建、重命名、消息历史、删除 |
| Research | Forecast、Backtest、Portfolio、News、Reports |
| Knowledge | 文档上传/列表/删除、`POST /knowledge/search` |

`GET /health` 表示进程存活；`GET /ready` 进一步检查数据库、模型配置与 vector extension。

## 测试与评测

```powershell
# Backend / Agent / API / RAG
.\.venv\Scripts\python.exe -m pytest

# Frontend
Set-Location frontend
npm run typecheck
npm test

# E2E
npx playwright install chromium
npm run test:e2e

# Offline Agent evaluation（不调用付费 API）
Set-Location ..
python -m evals.runners.benchmark --engine replay --suite full

# 重新评分已有运行记录（不调用模型）
python -m evals.runners.run_evals --runs path/to/recorded-runs.jsonl
python -m evals.runners.compare baseline.json candidate.json
```

评测检查工具选择与顺序、真实参数 Schema、计算数值、引用来源与时间、故障降级、协议泄漏、金融安全规则及延迟与 Token。离线回放验证工具链，**不能代表模型能力**；真实模型需要显式 `--engine model --allow-paid`，使用合成上下文并限制预算。费用未知时标记 N/A，不猜测定价。详见[运行说明](evals/README.md)、[首轮测评](docs/AGENT_EVALUATION.md)与[评测驱动优化及同题对比](docs/AGENT_OPTIMIZATION.md)。

另有 [同证据 LLM / 通用 Agent / GoldAgent 对照](docs/AGENT_COMPARISON.md)，按最终回答评分，不奖励内部工具或图结构。MiMo 的 8 道合成开发题真实试测中，统一修正评分误判后三组均 8/8；人工盲审仍待完成，不能宣称已优于普通 Agent 或 LLM。

[高难度8题试测](docs/AGENT_CHALLENGES.md)中，LLM / 通用 Agent / GoldAgent 分别通过5 / 5 / 4题。[后续优化与真实复测](docs/AGENT_CHALLENGE_OPTIMIZATION.md)的首版为5 / 3 / 2题，出现参数调用回归；第二版改用三个直接传参的工具，本轮三组全部完成8题，严格通过4 / 6 / 3题。GoldAgent的新计算工具5次调用全部成功，但标签、引用及生成公式仍有问题，尚不能宣称整体优于基准；两版均未部署。

后续加入[有界答案核验](docs/ANSWER_VERIFICATION.md)：检查有限数值等式和可对应的工具值，在原预算内纠正明确矛盾，并修复Chat结果整理及异常终态。11月9日同8题真实复测，LLM / 通用Agent / GoldAgent严格通过5 / 4 / 4题，全部完成；无参数校验失败，GoldAgent拦截并纠正一次错误等式。标签与评分提取仍有局限，原始分数保留；未证明整体优于基准，未部署。

11月12日补充[深度模式失败恢复](docs/DEEP_MODE_RECOVERY.md)：严格校验规划结束信号，最终综合截断或协议失败时，在现有纠正额度内关闭推理、直接生成简明正文；持续失败保持未完成。已验证合成HTTP及同一历史会话连续三轮的API/SSE路径，未做新的真实MiMo复测，未更新运行容器。

11月16日扩展[研究任务评测](docs/AGENT_BENCHMARK_V2.md)：参考FinQA、ConvFinQA、FinanceBench、FinSearchComp及τ-bench方法，新增50个原创合成任务实例、12个题族，分开报告同资料回答和自主取证，支持quick/deep及按各组真实回答推进的多轮任务。新增受限财务算术工具，通用Agent获得同一工具。[10题真实MiMo试测](docs/AGENT_BENCHMARK_V2_PILOT.md)完成后修复了跨组评分误判；[统一重评分与解释纠错](docs/SCORER_AND_ANSWER_REPAIR.md)保留原始回答、零新增付费调用重算6轮150份记录，最新10题为普通LLM 4/10、通用Agent 10/10、GoldAgent 9/10。评分变化不代表新代码能力提升，仍有事实漏检且尚无GoldAgent优于同工具基线的证据；解释纠错优化已通过离线回归，待真实复测。

## 关键工程取舍

| 取舍 | 原因 |
|---|---|
| LLM 不直接计算技术指标和持仓盈亏 | 避免不可复现的语言模型算术，保证结果可测试 |
| Prompt 不承担业务算法 | 规则进入 Service 层，获得类型约束、单测和复用能力 |
| 新闻采用硬时间窗而非只写“最新”关键词 | 时间约束比自然语言提示更可靠，避免旧闻影响判断 |
| 不提供伪造 fallback 数据 | 显式失败比“稳定但错误”的金融结论更安全 |
| 展示工具事实但不展示隐藏推理 | 兼顾可观测性、用户体验与模型推理隐私 |
| SQLite/local hash 仅用于 Demo | 明确演示能力与生产能力的边界，不夸大基础设施 |

## Roadmap

- [ ] 完善上线基础、数据口径和可验证结果
- [ ] 打通今日概览、研究对话、持仓、新闻与报告流程
- [ ] 增强结构化结果、引用、任务历史和移动端体验
- [ ] 接入生产级 Embedding/Reranker，完善知识库相关性判断
- [ ] 支持深入研究、任务中心与持续跟踪

分阶段目标与验收重点见 [`ROADMAP.md`](ROADMAP.md)。

## 文档

- [`docs/architecture.md`](docs/architecture.md)：当前系统架构、Agent 状态图、工具选择与数据链路
- [`mcp_servers/gold_market/README.md`](mcp_servers/gold_market/README.md)：Gold Market MCP 使用说明
- [`CONTRIBUTING.md`](CONTRIBUTING.md)：开发与贡献流程
- [`SECURITY.md`](SECURITY.md)：安全问题与密钥处理

## License

[MIT License](LICENSE)
