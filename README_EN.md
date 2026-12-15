<p align="center">
  <a href="https://www.tencentcloud.com/act/pro/cps?intl_cps_key=2f4a8cf72cac09dbb3628515d50f836e" target="_blank" rel="sponsored noopener noreferrer">
    <img src="https://lvsir18.github.io/assets/img/tencent-cloud-promo-en.svg?v=2" width="100%" alt="Sponsored: Tencent Cloud International limited-time offer — Lighthouse, CVM cloud servers and databases from $1.68/mo">
  </a>
</p>
<p align="center"><sub>Sponsored</sub> · <strong><a href="https://www.tencentcloud.com/act/pro/cps?intl_cps_key=2f4a8cf72cac09dbb3628515d50f836e" target="_blank" rel="sponsored noopener noreferrer">Tencent Cloud International: Lighthouse, CVM and cloud databases from $1.68/mo →</a></strong></p>

<div align="center">

# GoldAgent

### A full-stack, observable and evaluable AI Agent for gold-market research

GoldAgent lets an LLM dynamically select typed tools for live prices, technical indicators, timely news, forecasting, portfolio analysis, backtesting and private knowledge retrieval—then verifies sources and applies financial guardrails before answering.

[中文文档](README.md) · [Quick Start](#quick-start) · [Architecture](#architecture) · [Architecture Deep Dive](docs/architecture.md) · [Engineering Highlights](#engineering-highlights)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.116+-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/Agent-LangGraph-1C3C3C)
![Next.js](https://img.shields.io/badge/Next.js-15-black?logo=next.js)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

</div>

> GoldAgent is a research assistant. It does not connect to brokers, place trades, guarantee returns, or fabricate fallback market/news data.

## Agent Workbench

The model selects tools dynamically for each question. `Agent Activity` exposes current stages and real tool-execution facts without revealing hidden reasoning.

<p align="center">
  <img src="docs/assets/goldagent-agent-chat.png" alt="GoldAgent Agent chat and tool activity workbench" width="100%" />
</p>

## Why GoldAgent

The hard part of a financial Agent is not generating market commentary. It is building reliable boundaries between LLM decisions, deterministic calculations, real-time data, source provenance, tenant isolation and safe financial communication.

- **The model decides; tools establish facts.** The supervisor uses `tool_choice=auto`, while prices, indicators, PnL and backtests come from typed domain services.
- **Every important data point is traceable.** Market results carry source type, retrieval time and freshness metadata.
- **News freshness is enforced in code.** Results from the last 72 hours are prioritized; a 14-day window fills any shortage.
- **Safety is an explicit graph stage.** Tool results are verified and guaranteed-return language is removed before a response is returned.
- **Saved context carries across chats.** Holdings, risk preferences, response language and style are loaded automatically for each Agent run.
- **It is more than a chat UI.** The repository includes auth, multi-user persistence, SSE execution events, RAG, evals, CI and Docker delivery.

## At a Glance

| Area | Implementation |
|---|---|
| Agent | LangGraph loop, autonomous typed-tool selection, retries, timeouts, verification, guardrails, checkpoints |
| Tools | Up to **12** typed tools for price, history, indicators, gold factors, news, forecast, portfolio, backtest, three research calculations and tenant-scoped knowledge |
| API | FastAPI routes for authentication, sessions, market data, Agent runs and research assets |
| Quality | **63 scenarios / 12 categories**, offline workflow regression and opt-in real-model evaluation; pytest, Vitest, Playwright and CI |
| Product | Dashboard, Analysis, Agent Chat, Forecast, Backtest, Portfolio, News, Knowledge and Reports |

## Product Screens

Gold macro factors now share one service across the API, Agent and Analysis page: real-yield reference, broad dollar (not ICE DXY), and USD/CNY. International history uses independent GC futures, not a domestic-price conversion or XAUUSD spot. Current snapshots cannot establish past availability; strict macro evaluation requires FRED/ALFRED access. The first real GC/AU0 experiment did not beat the unchanged-price baseline, so the default forecast remains unchanged. See the [research protocol](docs/GOLD_FACTOR_RESEARCH.md) and [real benchmark](docs/GOLD_FACTOR_BENCHMARK.md) (Chinese).

An [evidence-matched comparison](docs/AGENT_COMPARISON.md) (Chinese) now supports a plain LLM, a generic tool agent and GoldAgent with identical evidence. A live MiMo pilot on eight synthetic development cases tied at 8/8 for every arm after correcting a scoring false positive across all frozen answers. Independent blinded review remains pending; the pilot does not establish superiority.

A separate [harder eight-case pilot](docs/AGENT_CHALLENGES.md) scored 5/8, 5/8 and 4/8 respectively. The first [follow-up candidate](docs/AGENT_CHALLENGE_OPTIMIZATION.md) scored 5/8, 3/8 and 2/8 after tool-argument failures. The revised candidate uses three tools with direct arguments: all arms completed eight cases, with strict scores of 4/8, 6/8 and 3/8. GoldAgent successfully executed all five calculation calls, while labels, citations and a generated formula still had issues. Overall superiority is not established; neither candidate was deployed.

The [bounded answer-verification candidate](docs/ANSWER_VERIFICATION.md) checks numeric equalities and unambiguous tool values, repairs detected contradictions within the existing budget, and fixes Chat result assembly and failure persistence. The November 9 live retest on the same eight cases scored 5/8, 4/8 and 4/8 for the LLM, generic agent and GoldAgent. All answers completed without argument-validation failures; GoldAgent caught and corrected one erroneous equation. Label and scorer-extraction limitations remain, with original scores preserved. Overall superiority is not established; this candidate was not deployed.

The November 12 [deep-mode recovery fix](docs/DEEP_MODE_RECOVERY.md) (Chinese) validates planning completion signals. If final synthesis truncates or violates the protocol, its existing repair allowance switches off thinking to generate concise prose; persistent failure remains incomplete. Synthetic HTTP and API/SSE tests cover three consecutive turns in one session. No new live MiMo evaluation or running-container update was performed.

The November 16 [research-task evaluation](docs/AGENT_BENCHMARK_V2.md) (Chinese) adds 50 original synthetic task instances across 12 families, informed by FinQA, ConvFinQA, FinanceBench, FinSearchComp and the tau-bench family. Evidence-matched answering and tool acquisition are reported separately, with quick/deep modes and multi-turn histories generated independently by each arm. A bounded financial arithmetic tool is shared by both agents. After the [10-task live MiMo pilot](docs/AGENT_BENCHMARK_V2_PILOT.md), [uniform scoring fixes and explanation recovery](docs/SCORER_AND_ANSWER_REPAIR.md) (Chinese) preserved all originals and rescored 150 frozen answers from six runs without new paid calls. The latest ten tasks score 4/10 for the no-tool LLM, 10/10 for the generic agent and 9/10 for GoldAgent. Rescoring is not evidence of improved generation; factual-check gaps remain and superiority over the same-tool baseline is unproven. Explanation recovery passed offline regression but awaits live-model retesting.

### Gold Market Dashboard

AU0 price, period returns, source and trading-time metadata, candlesticks and key technical indicators in one view.

<p align="center">
  <img src="docs/assets/goldagent-dashboard.png" alt="GoldAgent gold market dashboard" width="100%" />
</p>

### Real-time Gold News

News from the latest 72 hours is prioritized, with a 14-day fallback window when necessary; every card retains its publisher and publication time.

<p align="center">
  <img src="docs/assets/goldagent-market-news.png" alt="GoldAgent real-time gold news" width="100%" />
</p>

## Architecture

```mermaid
flowchart LR
    UI[Next.js Workbench] -->|REST + SSE| API[FastAPI /api/v1]
    API --> AGENT[LangGraph Supervisor]
    AGENT --> LLM[OpenAI-compatible LLM]
    AGENT --> TOOLS[Structured Tool Registry]
    TOOLS --> DATA[Market / News Providers]
    TOOLS --> QUANT[Technical / Forecast / Backtest / Portfolio]
    TOOLS --> RAG[Tenant-scoped RAG]
    API --> DB[(PostgreSQL + pgvector)]
    AGENT --> DB
    MCP[Gold Market MCP] --> DATA
```

## Engineering Highlights

- **Agent runtime:** LangGraph state graph with iterative tool execution, source verification and a financial guardrail stage.
- **Backend:** Python 3.12, FastAPI, Pydantic v2, async httpx and provider-neutral OpenAI-compatible LLM adapters.
- **Quant:** pandas, NumPy, pandas-ta, walk-forward evaluation and cost-aware backtests. Optional local Kronos-mini / Chronos-Bolt Tiny share a comparison service with the Agent and forecast page, including an unchanged-price baseline. Disabled by default; current AU0 results do not beat that baseline. See [setup and design](docs/FORECAST_MODELS.md) and [measured comparison](docs/FORECAST_BENCHMARK.md) (Chinese).
- **Persistence:** SQLAlchemy 2 Async, Alembic, PostgreSQL 16 and pgvector; SQLite is explicitly demo-only.
- **RAG:** document parsing, chunking, embedding and user-scoped retrieval.
- **Frontend:** Next.js 15, React 19, TypeScript, Tailwind, TanStack Query, Zustand, ECharts and SSE Agent Activity.
- **Security & operations:** JWT/refresh tokens, PBKDF2, CORS, rate limits, request IDs, structured logs, health/readiness probes and non-root containers.
- **Quality:** pytest, Vitest, React Testing Library, Playwright, deterministic Agent evals and GitHub Actions.

The evaluation harness distinguishes oracle-driven workflow replay from real-model capability. It uses synthetic holdings and frozen evidence, checks typed arguments, numeric results, citations, failure handling and safety proxies, and records latency, tokens and coverage. Replay never calls paid APIs. See the [evaluation guide](evals/README.md), [first evaluation findings](docs/AGENT_EVALUATION.md), and [evaluation-driven improvements](docs/AGENT_OPTIMIZATION.md) (Chinese); rule acceptance is not an investment-performance or expert-quality score.

## Quick Start

### Docker Compose

```powershell
Copy-Item .env.example .env
# Add an OpenAI-compatible LLM key to .env
docker compose up --build -d
```

- Web: `http://localhost:3000`
- API: `http://localhost:8080`
- OpenAPI: `http://localhost:8080/docs`

### Local Development

Requirements: Python 3.12+ and Node.js 22+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
python run_backend.py

Set-Location frontend
npm ci
npm run dev
```

Use `.env.example` as the public template and keep real credentials only in `.env`. Tavily is optional unless real-time news is used.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest
Set-Location frontend
npm run typecheck
npm test
npm run test:e2e
```

See the [architecture deep dive](docs/architecture.md) for the Agent state graph, tool-selection mechanism, streaming protocol and persistence boundaries. The [Chinese README](README.md) covers the complete source layout, API surface, design decisions, configuration, MCP and evaluation workflow.

## Product Roadmap

The latest iteration connects dashboard/news research starters, budgeted Agent runs, tool evidence, persistent task history, and authenticated report previews/downloads. It also fixes ledger reconciliation, forecast-horizon evaluation, stale system context, and avoidable SSE tail waiting. See the [iteration notes](docs/PRODUCT_ITERATION.md) (Chinese) for rationale, regression evidence, limitations, and interview talking points. Scheduled monitoring and durable offline queues remain planned, not shipped.

Upcoming work focuses on verifiable results, connected research workflows, structured outputs, task history, mobile usability, production retrieval, and ongoing monitoring. See the [product roadmap](ROADMAP.md) for planned milestones and acceptance goals. Planned features are not claims of current functionality.

## License

[MIT](LICENSE)
