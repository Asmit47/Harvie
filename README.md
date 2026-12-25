<div align="center">

<img src="docs/assets/harvie-banner.svg" alt="Harvie — a proactive personal AI agent with persistent memory and tool integrations" width="100%" />

<br />

<p>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white&labelColor=18181B" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-API-009688?style=flat-square&logo=fastapi&logoColor=white&labelColor=18181B" />
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-agent-A3E635?style=flat-square&logo=langchain&logoColor=white&labelColor=18181B" />
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-memory-4169E1?style=flat-square&logo=postgresql&logoColor=white&labelColor=18181B" />
  <img alt="Next.js 15" src="https://img.shields.io/badge/Next.js-15-FFFFFF?style=flat-square&logo=nextdotjs&logoColor=white&labelColor=18181B" />
  <img alt="React 19" src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=61DAFB&labelColor=18181B" />
  <img alt="TypeScript 5" src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&logo=typescript&logoColor=white&labelColor=18181B" />
  <img alt="Tailwind CSS 4" src="https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white&labelColor=18181B" />
</p>
<p>
  <img alt="Groq" src="https://img.shields.io/badge/LLM-Groq-F55036?style=flat-square&labelColor=18181B" />
  <img alt="Cloudflare Workers AI" src="https://img.shields.io/badge/LLM-Cloudflare-F38020?style=flat-square&logo=cloudflare&logoColor=white&labelColor=18181B" />
  <img alt="Clerk auth" src="https://img.shields.io/badge/Auth-Clerk-6C47FF?style=flat-square&logo=clerk&logoColor=white&labelColor=18181B" />
  <img alt="Composio tools" src="https://img.shields.io/badge/Tools-Composio-A3E635?style=flat-square&labelColor=18181B" />
  <img alt="Supermemory" src="https://img.shields.io/badge/Knowledge-Supermemory-F4C98A?style=flat-square&labelColor=18181B" />
  <img alt="LangSmith tracing" src="https://img.shields.io/badge/Tracing-LangSmith-1C3C3C?style=flat-square&logo=langchain&logoColor=white&labelColor=18181B" />
</p>

<p>
  <a href="#overview"><b>Overview</b></a> ·
  <a href="#quickstart"><b>Quickstart</b></a> ·
  <a href="#architecture"><b>Architecture</b></a> ·
  <a href="#how-the-agent-works"><b>Agent loop</b></a> ·
  <a href="#memory-model"><b>Memory</b></a> ·
  <a href="#tools-and-integrations"><b>Tools</b></a> ·
  <a href="#api-reference"><b>API</b></a> ·
  <a href="#testing"><b>Testing</b></a> ·
  <a href="#deployment"><b>Deploy</b></a>
</p>

</div>

---

## Overview

**Harvie** is a proactive personal AI agent that remembers what matters and helps you finish it across the tools you already use. It is a [LangGraph](https://github.com/langchain-ai/langgraph) agent served by FastAPI, backed by PostgreSQL, and fronted by a Next.js workspace with Clerk sign-in.

Chat handles simple progress questions from tracked Work and commitments. For other requests, **Jev** or deterministic fallback routing selects the execution path, context, tools and model tier. Harvie starts Work for complex jobs or when you request it. Between conversations, Harvie checks your connected sources on a schedule and posts what matters to an in-app feed. Anything that would send or change something outside Harvie waits for your approval.

### What it does

| | Capability | Where it lives |
|---|---|---|
| 🧠 | **Three-tier memory**: a per-user persona with provenance, session memory checkpointed by LangGraph, and optional long-term knowledge in Supermemory | `harvie/memory/` |
| 🚦 | **Jev gatekeeper**: one batched call to TypeSafe AI's System One model (`openjev-latest`, then `laya-1.0`) decides turn kind, intent, tool groups, context, and model tier. If Jev is unavailable, deterministic keyword routing takes over | `harvie/core/jev.py` |
| 🔁 | **Tool-calling agent loop**: a LangGraph `StateGraph` with a `generate_answer ⇄ tool_executor` loop. The model and executor use the same tool subset, with limits on results and calls | `harvie/core/graph.py`, `harvie/nodes/` |
| 🧵 | **Separate chat and work lanes**: delegated jobs become durable `task_runs` rows. A background worker runs them while you keep chatting | `harvie/tasks/` |
| ⏰ | **Proactive loops**: an APScheduler heartbeat diffs Calendar, Gmail, Google Tasks, and Stripe against stored snapshots, and Jev triages what to surface. A morning briefing is posted daily | `harvie/loops/` |
| ✅ | **Approve before acting**: external changes proposed in Chat or Work become `pending_actions` that you approve, edit, or reject on the Notices page | `harvie/memory/pending_actions.py` |
| 📚 | **Post-turn learning**: when Jev flags a preference or commitment, a background thread extracts persona fields, preferences, and commitments, and stores them with confidence and provenance | `harvie/memory/learning_worker.py` |
| 🔌 | **Integrations**: dedicated tools for Gmail, Google Calendar, Docs, Drive, Tasks, Slack, and read-only Stripe through Composio. Other Composio apps are reachable through generic find-then-run tools, and Tavily provides web search | `harvie/integrations/` |
| 🔑 | **Bring your own key**: Fernet-encrypted personal keys for Groq, Cloudflare Workers AI, Requesty, Gemini, OpenAI, Anthropic, OpenRouter, DeepSeek, xAI, Mistral, or a trusted OpenAI-compatible endpoint | `harvie/core/llm_keys.py`, `harvie/core/llm_providers.py` |
| 🔭 | **Observability**: every lane (chat, work, learning, heartbeat, briefing, cleanup) is a separately labeled LangSmith run | `harvie/core/tracing.py` |

---

## Quickstart

This walkthrough takes you from a fresh clone to the full app on `http://localhost:3000` in one pass. Commands run from the repository root unless a step says otherwise.

### 0. Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | **3.11+** | Production pins `3.11.9` in [`render.yaml`](render.yaml) |
| Node.js + npm | **20+** recommended | Required for Next.js 15 in `frontend/` |
| PostgreSQL | **16** (Homebrew steps below) | Any reachable PostgreSQL instance works through `DATABASE_URL` |
| `openssl` | any | Generates the shared proxy secret |

You also need **Clerk** for sign-in. Configure **Cloudflare Workers AI**, **Groq**, and **Requesty** to use the full [default model routing](#model-routing).

### 1. Clone

```bash
git clone https://github.com/Asmit47/Nexus.git Harvie
cd Harvie
```

### 2. Start PostgreSQL and create the database

```bash
brew install postgresql@16
brew services start postgresql@16
createdb harvie
```

> [!TIP]
> `postgresql@16` is keg-only. If you see `createdb: command not found`, run `export PATH="$(brew --prefix postgresql@16)/bin:$PATH"` and retry. You don't need migrations: the API creates every table, index, and the LangGraph checkpoint schema on startup (`init_db()` in `harvie/core/db.py`).

### 3. Install the backend

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 4. Configure the backend (`.env`)

Generate the shared secret that lets the Next.js proxy talk to the API:

```bash
openssl rand -hex 32
```

For the default backend routes, set these values in `.env`:

```dotenv
DATABASE_URL=postgresql://localhost:5432/harvie
HARVIE_API_PROXY_SECRET=<output of openssl rand -hex 32>
GROQ_API_KEY=<your Groq key>
CLOUDFLARE_ACCOUNT_ID=<your Cloudflare account ID>
CLOUDFLARE_API_TOKEN=<your Workers AI token>
REQUESTY_API_KEY=<your Requesty inference key>
```

The backend reads `.env` from the repository root (`harvie/core/config.py`, which passes `override=True` so file values win over stale shell exports). The frontend keys at the bottom of `.env.example` (`HARVIE_API_URL` and the Clerk keys) are not read by the backend. They go in `frontend/.env.local` in the next step. Every backend variable is listed in the [environment reference](#environment-variables).

### 5. Install and configure the frontend (`frontend/.env.local`)

```bash
cd frontend
npm install
```

Create `frontend/.env.local`. It is already gitignored by the root `.gitignore`.

```dotenv
NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_...
CLERK_SECRET_KEY=sk_test_...
# Must be identical to HARVIE_API_PROXY_SECRET in the backend .env
HARVIE_API_PROXY_SECRET=<same value as the backend>
# Optional in development; the proxy defaults to http://localhost:8000
# HARVIE_API_URL=http://localhost:8000
```

Return to the repository root:

```bash
cd ..
```

### 6. Run backend and frontend together

Use two terminals, both started from the repository root.

**Terminal 1: API on `:8000`**

```bash
source .venv/bin/activate
uvicorn harvie.api.main:app --reload --port 8000
```

On startup the API opens the connection pool and creates the schema. It then checks the Groq key, clears expired sessions, and starts the task worker, the scheduler (heartbeat, briefing, and hourly session cleanup), and the Composio environment check.

**Terminal 2: web app on `:3000`**

```bash
cd frontend
npm run dev
```

### 7. Verify

```bash
curl http://localhost:8000/health
# {"status":"ok"}
```

Open **http://localhost:3000**, select **Try Beta** to sign up with Clerk, or go straight to `http://localhost:3000/app`. Once you're on `/app`, where Harvie says hello first, asks your name, and offers Gmail and Calendar connection cards inside the conversation.

### 8. Optional: switch on the extras

| Feature | What to set | Effect when missing |
|---|---|---|
| App integrations | `COMPOSIO_API_KEY`, then connect apps from **Connections** in the UI | App tools return `Missing COMPOSIO_API_KEY` errors. Once the key is set, an unconnected app makes Harvie show a connection card |
| Long-term knowledge | `SUPERMEMORY_API_KEY` | Tier 3 is disabled. Persona and session memory still work |
| Smart routing | `TYPESAFE_API_KEY` | Deterministic keyword gating. Every turn stays in the chat lane |
| Web search | `TAVILY_API_KEY` | `web_search` and `read_page` return "not configured. Add TAVILY_API_KEY." |
| Personal model keys | `HARVIE_ENCRYPTION_KEY` (a Fernet key) | **Settings → API Keys** can't save keys. App defaults still work |
| Tracing | `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | No traces |

Generate a Fernet key for `HARVIE_ENCRYPTION_KEY` with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep this key stable. A replacement key can't decrypt keys that were saved earlier.

<details>
<summary><b>Troubleshooting</b></summary>

| Symptom | Cause and fix |
|---|---|
| `RuntimeError: DATABASE_URL is not configured` | `DATABASE_URL` is empty in `.env` |
| API returns `401 {"detail":"Invalid authenticated proxy."}` | `HARVIE_API_PROXY_SECRET` differs between `.env` and `frontend/.env.local`, or isn't set |
| Frontend returns `503 HARVIE_API_PROXY_SECRET is not configured.` | Add the secret to `frontend/.env.local` and restart `npm run dev` |
| Log line `Groq API key missing` or `Groq API key rejected` | Check `GROQ_API_KEY`. Chat can continue on the configured fallback |
| Port 8000 already in use | `lsof -ti :8000 \| xargs kill` |
| Stop or restart Postgres | `brew services stop postgresql@16` or `brew services restart postgresql@16` |

</details>

---

## Environment variables

### Backend: `.env` at the repository root

| Variable | Required | Default | Purpose and where to get it |
|---|:---:|---|---|
| `DATABASE_URL` | ✅ | (none) | PostgreSQL URL, e.g. `postgresql://localhost:5432/harvie`. A `postgres://` URL from Render is normalized automatically |
| `HARVIE_API_PROXY_SECRET` | ✅ | (none) | Shared secret checked on every request except `/health`. Generate it with `openssl rand -hex 32` |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | | (none) | Account ID and scoped API token for the default chat, research, and work model |
| `GROQ_API_KEY` | | (none) | Key for the quick model and the first fallback on the main route |
| `REQUESTY_API_KEY` | | (none) | Inference key for the default final fallback. Review the [NVIDIA endpoint data policy](#model-routing) before sending user data |
| `HARVIE_ALLOW_REQUESTY_NVIDIA_USER_DATA` | | `false` | Enables user traffic for Requesty's NVIDIA and managed Nemotron model IDs. Synthetic benchmarks and fixed connection probes run with this off |
| `GOOGLE_API_KEY` | | (none) | Key for an optional Gemini route |
| `GROQ_LLM_MODEL` | | `openai/gpt-oss-120b` | Model for a Groq deep primary or a personal Groq key on a deep turn |
| `GROQ_QUICK_LLM_MODEL` | | `openai/gpt-oss-20b` | Model for Groq quick turns and the default first fallback |
| `GOOGLE_LLM_MODEL` | | `gemini-3.5-flash` | Default Gemini model |
| `HARVIE_PRIMARY_PROVIDER`, `HARVIE_PRIMARY_MODEL` | | `cloudflare`, provider default | First provider and optional model override for chat, research, and work |
| `HARVIE_QUICK_PROVIDER`, `HARVIE_QUICK_MODEL` | | `groq`, provider default | First provider and optional model override for quick tasks |
| `HARVIE_DEEP_FALLBACK_PROVIDER`, `HARVIE_DEEP_FALLBACK_MODEL` | | `groq`, provider default | First fallback on the main route. Set the provider to `none` to skip this step |
| `HARVIE_FALLBACK_PROVIDER`, `HARVIE_FALLBACK_MODEL` | | `requesty`, provider default | Final fallback and optional model override for both routes |
| `HARVIE_FALLBACK_API_KEY` | | (none) | Override the server credential for the final fallback. Groq always uses `GROQ_API_KEY` |
| `COMPOSIO_API_KEY` | | (none) | Gmail, Calendar, Docs, Drive, Tasks, Slack, Stripe, and other connected apps. Get one from the [Composio dashboard](https://platform.composio.dev) |
| `COMPOSIO_USER_ID` | | (none) | Fallback identity for local CLI use only. Web requests use the Clerk user ID |
| `COMPOSIO_CACHE_DIR` | | `data/composio-cache` | Writable cache for the SDK and the app directory |
| `SUPERMEMORY_API_KEY` | | (none) | Tier 3 long-term knowledge. Get one at [console.supermemory.ai](https://console.supermemory.ai) |
| `TAVILY_API_KEY` | | (none) | `web_search` and `read_page`. Get one at [app.tavily.com](https://app.tavily.com) |
| `TYPESAFE_API_KEY` | | (none) | Turns on the Jev gatekeeper (TypeSafe AI System One) |
| `TYPESAFE_BASE_URL` | | `https://api.codiv.ai` | Jev API base URL |
| `JEV_MODEL` / `JEV_FALLBACK_MODEL` | | `openjev-latest` / `laya-1.0` | Jev models, tried in order |
| `JEV_ENABLED` | | `true` | `false` forces keyword gating |
| `JEV_TIMEOUT_SECONDS` | | `2` | Per-call Jev timeout |
| `HARVIE_ENCRYPTION_KEY` | | (none) | Fernet key needed to save personal model keys (BYOK) |
| `HARVIE_CUSTOM_LLM_BASE_URLS` | | (none) | Comma-separated trusted HTTPS OpenAI-compatible base URLs for the **Custom provider** |
| `HARVIE_ALLOWED_ORIGINS` | | (none) | Comma-separated CORS origins, only needed for direct browser access |
| `HARVIE_USER_ID` | | (none) | Local identity for the CLI. Web requests use the Clerk user ID |
| `SESSION_TTL_HOURS` | | `48` | Session threads older than this are deleted hourly. The welcome thread is kept |
| `SESSION_CONTEXT_MAX_CHARS` | | `12000` | Session-context budget in the prompt |
| `PERSONA_CONTEXT_MAX_CHARS` | | `3000` | Persona-context budget in the prompt |
| `SUPERMEMORY_CONTEXT_LIMIT` | | `5` | Knowledge hits loaded per turn |
| `OPEN_LOOP_CONTEXT_LIMIT` | | `5` | Open loops loaded per turn |
| `ATTENTION_LOOKAHEAD_HOURS` | | `48` | Window for "due soon" attention items |
| `TASK_WORKER_ENABLED` | | `true` | Background work lane |
| `TASK_WORKER_POLL_SECONDS` | | `5` | Queue poll interval |
| `TASK_MAX_CONCURRENT` | | `2` | Worker thread pool size |
| `LOOP_ENABLED` | | `true` | Heartbeat, briefing, and session-cleanup scheduler |
| `LOOP_HEARTBEAT_MINUTES` | | `30` | Heartbeat interval, with a minimum of 5 |
| `LOOP_BRIEFING_HOUR` | | `7` | Morning briefing hour. The scheduler runs in **UTC** |
| `LOOP_ACTIVE_USER_DAYS` | | `14` | Declared in config but not read yet. The heartbeat sweeps every user with a persona profile |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` / `LANGSMITH_PROJECT` | | (none) | LangSmith tracing, read by the LangSmith SDK. Get a key at [smith.langchain.com](https://smith.langchain.com) |
| `LOG_LEVEL` | | `INFO` | Python log level |

### Frontend: `frontend/.env.local`

| Variable | Required | Default | Purpose and where to get it |
|---|:---:|---|---|
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | ✅ | (none) | From [dashboard.clerk.com](https://dashboard.clerk.com) under **API Keys** |
| `CLERK_SECRET_KEY` | ✅ | (none) | Same location as the publishable key |
| `HARVIE_API_PROXY_SECRET` | ✅ | (none) | Must match the backend value |
| `HARVIE_API_URL` | production only | `http://localhost:8000` in dev | Public backend URL, with no trailing slash |

---

## Architecture

The browser never calls FastAPI directly. The Next.js route handler `app/api/harvie/[...path]` reads the Clerk session and forwards the request to the API. It adds the user ID and the shared secret as headers. FastAPI checks both before any route runs, then scopes every database row, checkpoint thread, Composio connection, and Supermemory container to that user.

```mermaid
flowchart LR
    you(["You"])

    subgraph FE["frontend/ · Next.js 15 + React 19"]
        direction TB
        pages["Pages<br/>/ landing · /app dashboard<br/>/sign-in · /sign-up"]
        proxy["api/harvie/[...path]/route.ts<br/>adds x-harvie-user-id<br/>and x-harvie-proxy-secret"]
        pages --> proxy
    end

    subgraph BE["harvie/ · FastAPI + LangGraph"]
        direction TB
        mw["api/main.py<br/>proxy-secret middleware"]
        routes["api/routes/<br/>chat · sessions · memory · open-loops<br/>integrations · feed · tasks · api-keys"]
        jev["core/jev.py<br/>Jev gate"]
        agent["core/graph.py<br/>LangGraph agent"]
        lanes["Background lanes<br/>tasks/runner.py · loops/scheduler.py<br/>memory/learning_worker.py"]
        mw --> routes --> jev --> agent
        routes --> lanes --> agent
    end

    subgraph DB["PostgreSQL"]
        direction TB
        ckpt[("LangGraph checkpoints<br/>Tier 2 session memory")]
        tables[("persona_profiles · open_loops<br/>task_runs · feed_items · pending_actions<br/>event_snapshots · user_llm_keys · agent_state")]
    end

    subgraph EXT["External services"]
        direction TB
        clerk["Clerk<br/>auth"]
        llms["Cloudflare · Groq · Requesty<br/>+ BYOK providers"]
        typesafe["TypeSafe AI<br/>Jev System One"]
        composio["Composio<br/>Gmail · Calendar · Docs · Drive<br/>Tasks · Slack · Stripe · more"]
        supermemory["Supermemory<br/>Tier 3 knowledge"]
        tavily["Tavily<br/>web search"]
        langsmith["LangSmith<br/>tracing"]
    end

    you --> pages
    pages -. session .-> clerk
    proxy --> mw
    agent --> ckpt
    routes --> tables
    lanes --> tables
    jev --> typesafe
    agent --> llms
    agent --> composio
    agent --> supermemory
    agent --> tavily
    agent -. traces .-> langsmith
```

### Project structure

```text
Harvie/
├── harvie/                         # Python backend package
│   ├── __main__.py                 # `python -m harvie` → CLI (chat + `auth <app>`)
│   ├── api/
│   │   ├── main.py                 # FastAPI app, lifespan (DB, task worker, scheduler), proxy auth
│   │   └── routes/                 # chat, greeting, session, memory, open_loops,
│   │                               # integrations, feed, tasks, api_keys, health (+ profile helpers)
│   ├── core/
│   │   ├── graph.py                # LangGraph StateGraph, compiled with the Postgres checkpointer
│   │   ├── state.py                # HarvieState (TypedDict)
│   │   ├── jev.py                  # Jev gate: gate_turn(), select_sources(), keyword fallback
│   │   ├── context.py              # Intent-led context assembly + attention items
│   │   ├── prompts.py              # System prompt builder
│   │   ├── llm.py                  # Main and quick routes, failover, and BYOK
│   │   ├── llm_providers.py        # BYOK provider catalog + error classification
│   │   ├── llm_keys.py             # Fernet-encrypted key storage
│   │   ├── onboarding.py           # Scripted welcome flow (name → connections)
│   │   ├── db.py                   # psycopg pool + schema creation
│   │   ├── tool_registry.py        # Central tool registration
│   │   ├── tracing.py              # LangSmith lane labels
│   │   └── config.py · identity.py · turns.py · greeting.py
│   ├── nodes/                      # One LangGraph node per file
│   │   ├── load_context.py · checkup.py · generate_answer.py
│   │   ├── tool_executor.py · persist.py
│   │   └── _routing.py             # Conditional edges
│   ├── memory/
│   │   ├── tier1_persona.py · persona.py            # Tier 1: persona profile
│   │   ├── tier2_session.py · conversation.py       # Tier 2: checkpointer, TTL cleanup, per-user lock
│   │   ├── tier3_knowledge.py                       # Tier 3: Supermemory + knowledge tools
│   │   ├── operational.py                           # Open loops store
│   │   ├── feed.py · pending_actions.py             # Notices feed + approval queue
│   │   └── learning_worker.py · persona_learning.py # Post-turn learning
│   ├── tools/                      # ALL_TOOLS, APP_GROUPS, tools_for_decision(), open-loop tools
│   ├── tasks/                      # Durable work lane: store.py (task_runs) + runner.py (TaskWorker)
│   ├── loops/                      # scheduler.py, heartbeat.py, briefing.py
│   ├── integrations/
│   │   ├── catalog.py              # Curated connectors + allowlisted Composio actions
│   │   ├── composio/               # Session manager + app directory
│   │   ├── gmail/ · google_calendar/ · google_docs/ · google_drive/ · google_tasks/
│   │   ├── slack/ · stripe/ · connected_apps/
│   │   └── websearch/              # Tavily
│   └── entrypoints/cli.py
├── frontend/                       # Next.js 15 app
│   ├── src/
│   │   ├── app/
│   │   │   ├── page.tsx            # Landing page (/)
│   │   │   ├── app/page.tsx        # Dashboard (/app), redirects to sign-in when signed out
│   │   │   ├── sign-in/ · sign-up/ # Clerk pages
│   │   │   ├── api/harvie/[...path]/route.ts   # Authenticated proxy → FastAPI
│   │   │   └── layout.tsx · providers.tsx      # ClerkProvider + React Query
│   │   ├── components/             # Dashboard, conversation, command bar, sidebar, panels
│   │   ├── lib/                    # api.ts client, side-navigation.ts (rail + settings order)
│   │   ├── stores/                 # Zustand workspace store
│   │   ├── types/
│   │   └── middleware.ts           # clerkMiddleware()
│   └── tests/                      # Node test runner via tsx
├── tests/                          # pytest suite (needs a real PostgreSQL)
├── docs/assets/                    # README artwork
├── design/design.md                # Visual design direction
├── render.yaml                     # Render blueprint (API + Postgres)
├── requirements.txt
└── .env.example
```

---

## How the agent works

### 1. A chat turn, end to end

`POST /chat` (`harvie/api/routes/chat.py`) holds a per-user PostgreSQL advisory lock for the whole turn. It loads the session from its checkpoint and appends your message idempotently, keyed by `request_id`. Then it picks one of four paths:

```mermaid
flowchart TD
    A["POST /chat<br/>via Next.js proxy"] --> B["conversation_lock()<br/>read checkpoint, append user turn"]
    B --> C{"Scripted onboarding reply?<br/>plan_reply()"}
    C -->|yes| R1["Welcome step reply<br/>name, connection cards"]
    C -->|no| D{"Onboarding complete?"}
    D -->|no| G
    D -->|yes| J["Jev gate_turn()<br/>turn_kind · mode · relevant_apps<br/>needs_* · model_tier · learning flags"]
    J -->|work| W["create_task() → task_runs<br/>instant 'On it' reply + task_id"]
    J -->|status_check| S["Deterministic status<br/>tasks + due open loops, no LLM"]
    J -->|chat| G["compiled_graph.invoke()<br/>LangGraph agent loop"]
    G --> F["Connection cards, attention items<br/>ChatResponse"]
    W --> L["spawn_learning()<br/>only if Jev flags a preference or commitment"]
    F --> L
```

### 2. The LangGraph agent loop

<p align="center">
  <img src="docs/assets/agent-loop.svg" alt="Harvie LangGraph state graph: START → load_context → (run_daily_checkup) → generate_answer ⇄ tool_executor → persist_memory → END" width="100%" />
</p>

The graph in `harvie/core/graph.py` is compiled with a `PostgresSaver` checkpointer, so every node transition is persisted under `thread_id = "{user_id}:{session_id}"`.

| Node | File | What it does |
|---|---|---|
| `load_context` | `nodes/load_context.py` | Reuses the route's Jev decision, or gates the turn itself. It builds context from the persona (Tier 1), the bounded session history (Tier 2), relevant open loops, and Supermemory hits (Tier 3) when `needs_knowledge` is set. Then it builds the system prompt and resets the tool loop state |
| `run_daily_checkup` | `nodes/checkup.py` | Runs only when Jev sets `checkup` or a daily-checkup phrase matches. It fetches today's Google Calendar events and unread Gmail from the last day into `tool_results` |
| `generate_answer` | `nodes/generate_answer.py` | Binds the quick-tier or deep-tier LLM to `tools_for_decision(jev_decision)`: Jev's relevant apps plus the always-on `knowledge` and `open_loops` groups, or every tool when Jev wasn't used. Then it invokes the model |
| `tool_executor` | `nodes/tool_executor.py` | A LangGraph `ToolNode(ALL_TOOLS)` that runs the requested tool calls and appends `ToolMessage`s |
| `persist_memory` | `nodes/persist.py` | Appends the assistant turn to `conversation_history`, linked to the user turn by `reply_to`, and stamps `session_updated_at` |

<details>
<summary><b>The same graph as Mermaid</b></summary>

```mermaid
flowchart TD
    S(("START")) --> LC["load_context"]
    LC -->|daily_checkup_needed| DC["run_daily_checkup"]
    LC -->|otherwise| GA["generate_answer"]
    DC --> GA
    GA -->|"last message has tool_calls"| TE["tool_executor"]
    TE --> GA
    GA -->|"no tool_calls"| PM["persist_memory"]
    PM --> E(("END"))
```

</details>

### 3. Memory reads and writes during a turn

```mermaid
sequenceDiagram
    autonumber
    actor U as You
    participant FE as Next.js proxy
    participant API as FastAPI /chat
    participant J as Jev gate
    participant G as LangGraph
    participant PG as PostgreSQL
    participant SM as Supermemory
    participant T as Tools
    participant L as LLM

    U->>FE: message
    FE->>API: POST /chat with user id and proxy secret
    API->>PG: advisory lock, read checkpoint, append user turn
    API->>J: gate_turn(message, recent turns, loop titles)
    J-->>API: turn_kind, mode, relevant_apps, model_tier
    alt turn_kind is work
        API->>PG: insert task_runs row
        API-->>U: instant reply with task_id
    else turn_kind is status_check
        API->>PG: list tasks and due open loops
        API-->>U: status summary, no LLM call
    else chat
        API->>G: invoke(user_input, jev_decision)
        G->>PG: load_context reads persona, session, open loops
        opt needs_knowledge
            G->>SM: search(user_input)
        end
        loop while the model returns tool_calls
            G->>L: generate_answer
            L-->>G: tool_calls
            G->>T: tool_executor runs Composio, Supermemory, open-loop, or Tavily tools
            T-->>G: ToolMessages
        end
        G->>L: generate_answer
        L-->>G: final answer
        G->>PG: persist_memory writes the checkpoint
        G-->>API: final state
        API-->>U: answer, attention items, cards
    end
    API--)PG: spawn_learning saves persona fields, preferences, commitments
```

Learning runs on a daemon thread after the response is sent, only in the chat and work lanes, and only when Jev sets `has_preference_signal` or `has_commitment`. A row in `agent_state` makes it run at most once per `(user, request_id)`. Facts below a confidence of 0.78 are dropped, and raw conversation text is never copied into the persona.

### 4. Background lanes

```mermaid
flowchart LR
    subgraph WORK["Work lane · tasks/runner.py"]
        direction TB
        Q[("task_runs<br/>queued")] --> TW["TaskWorker<br/>claims with SKIP LOCKED"]
        TW --> TG["Same LangGraph agent<br/>thread user:task-id"]
        TG --> PR{"proposed_actions<br/>JSON block?"}
        PR -->|no| DONE["completed"]
        PR -->|yes| WA["waiting_approval"]
    end

    subgraph LOOPS["Proactive loops · loops/scheduler.py"]
        direction TB
        HB["Heartbeat<br/>every LOOP_HEARTBEAT_MINUTES"] --> SRC["Jev select_sources()<br/>calendar · gmail · tasks · stripe"]
        SRC --> DIFF["Diff against event_snapshots<br/>+ due open loops"]
        DIFF --> TRI{"Jev triage"}
        BR["Morning briefing<br/>LOOP_BRIEFING_HOUR UTC"]
        CL["Session cleanup<br/>hourly"]
    end

    WA --> PA[("pending_actions")]
    TRI -->|draft| PA
    TRI -->|track| OL[("open_loops")]
    TRI -->|nudge| FEED[("feed_items")]
    DONE --> FEED
    WA --> FEED
    OL --> FEED
    BR --> FEED
    PA --> UI["Notices page<br/>approve · edit · reject"]
    FEED --> UI
```

- **Work lane.** Each task runs the standard graph on its own checkpoint thread with a background-task directive. Read-only tools run freely. Anything outbound is returned as a `proposed_actions` block and becomes a `pending_action`, and executing it requires approval of the reviewed version in Notices.
- **Heartbeat.** The heartbeat skips users who are in quiet hours (`proactive.quiet_hours`), who have disabled proactive nudges (`proactive.enabled`), or already have another heartbeat sweep running. Feed items are deduplicated per finding.
- **Briefing.** The briefing runs once a day at `LOOP_BRIEFING_HOUR` UTC. It is dated in the user's saved timezone and deduplicated per day. Turn it off with the `briefing.enabled` preference.

---

## Memory model

| Layer | Stores | Backed by | Read | Written |
|---|---|---|---|---|
| **Tier 1 · Persona** | Name, role, projects, goals, working and communication style, timezone, preferences. Each field carries `source`, `confidence`, and `status` (`confirmed` or `inferred`) | `persona_profiles` (JSONB) | `load_context`, when `needs_persona` | Onboarding, learning worker |
| **Tier 2 · Session** | `conversation_history`, the tool-loop `messages`, onboarding stage | LangGraph `PostgresSaver` checkpoints | `load_context`, newest turns within `SESSION_CONTEXT_MAX_CHARS` | `persist_memory`, chat route state writes |
| **Tier 3 · Knowledge** | Durable facts, decisions, lessons, session summaries | Supermemory (user ID scope) | `load_context` when `needs_knowledge`, and the `search_knowledge` tool | The `save_knowledge` tool and `POST /session/close` |
| **Open loops** | Tasks, commitments, follow-ups, waiting items, unresolved questions | `open_loops` | Relevant Chat turns, explicit progress and scheduled attention checks | Open-loop tools, learned commitments, heartbeat `track` |
| **Feed and approvals** | Nudges, briefings, task updates, proposed actions | `feed_items`, `pending_actions` | Notices page | Task worker, heartbeat, briefing |

Open loops are stored separately from chat sessions, so they outlive expired sessions.

---

## Tools and integrations

The executor registers every tool (`harvie/tools/__init__.py`). The model sees only the groups Jev selects for the turn.

| Jev group | Tools | Backed by |
|---|---|---|
| `knowledge` *(always on)* | `search_knowledge`, `save_knowledge` | Supermemory |
| `open_loops` *(always on)* | `list_open_loops_tool`, `create_open_loop_tool`, `update_open_loop_tool`, `complete_open_loop_tool`, `snooze_open_loop_tool` | PostgreSQL |
| `gmail` | `gmail_send_email`, `gmail_search_emails`, `gmail_list_recent_emails`, `gmail_read_email`, `gmail_draft_email`, `gmail_reply_to_email`, `gmail_modify_email` | Composio |
| `calendar` | `google_calendar_list_todays_events`, `google_calendar_list_events`, `google_calendar_get_event`, `google_calendar_create_event`, `google_calendar_update_event`, `google_calendar_delete_event`, `google_calendar_search_events` | Composio |
| `docs` | `google_docs_search_documents`, `google_docs_read_document`, `google_docs_create_document` | Composio |
| `drive` | `google_drive_find_files`, `google_drive_find_folders` | Composio |
| `tasks` | `google_tasks_list_tasks`, `google_tasks_list_task_lists`, `google_tasks_create_task`, `google_tasks_update_task` | Composio |
| `slack` | `slack_list_channels`, `slack_search_messages`, `slack_send_message` | Composio |
| `stripe` *(read-only)* | `stripe_list_invoices`, `stripe_get_invoice`, `stripe_list_customers` | Composio |
| `connected_apps` | `connected_apps_list`, `connected_app_find_tools`, `connected_app_run_tool` | Composio app directory |
| `websearch` | `web_search`, `read_page` | Tavily |

Composio actions are limited to the curated allowlist in `harvie/integrations/catalog.py`. Connections are scoped to the authenticated Clerk user. You can connect apps from **Connections** in the UI, or from the CLI:

```bash
python -m harvie auth gmail      # also: calendar | docs | drive | tasks | slack | stripe
```

### Model routing

| Tier | Default order | When it's used |
|---|---|---|
| Main | Cloudflare GLM-4.7 Flash → Groq GPT-OSS 20B → Requesty Nemotron 3.5 Lightning (opt-in) | Normal conversation, research, complex work, learning, and CLI summaries |
| Quick | Groq GPT-OSS 20B → Requesty Nemotron 3.5 Lightning (opt-in) | Simple greetings, classification, and other straightforward turns Jev marks quick |
| BYOK | The user's saved provider key | A selected key overrides app routing. Existing automatic Groq keys keep their precedence. A personal key failure is reported to its owner |

The Cloudflare model ID is `@cf/zai-org/glm-4.7-flash`. Cloudflare tokens entered in **Settings → API Keys** must be scoped to the backend's configured account. A saved fallback key takes precedence over that provider's server key in automatic routing. [Cloudflare model and tool support](https://developers.cloudflare.com/workers-ai/models/glm-4.7-flash/)

Requesty’s default model ID pins the free NVIDIA-hosted `nvidia/nemotron-3.5-lightning-30b-a3b`. The catalog lists tool calling, free input and output tokens, and free-tier request limits. [Pinned endpoint](https://www.requesty.ai/models/nvidia/nemotron-3.5-lightning-30b-a3b), [Free model catalog](https://www.requesty.ai/free-models)

Requesty lists 30 days of retention at NVIDIA and says NVIDIA may use the data for training. Requesty can also retain prompt and response content for up to 30 days when logging is enabled, and its free-plan terms permit certain uses of de-identified content from training-permitted models. Requesty’s logging and zero data retention settings govern its own processing. Harvie skips these Requesty endpoints for user traffic unless `HARVIE_ALLOW_REQUESTY_NVIDIA_USER_DATA=true`. Enable it only if those terms are acceptable for the data you send, or configure an endpoint with suitable data terms. [NVIDIA endpoint data policy](https://www.requesty.ai/models/nvidia/nemotron-3.5-lightning-30b-a3b), [Requesty privacy policy](https://www.requesty.ai/privacy)

Harvie retries rate-limited model calls up to twice per provider with a three-second wait budget per provider. Hard billing limits and retry delays above the remaining budget trigger failover. Exhausted server providers are skipped across both routes for 15 seconds or their longer `Retry-After`, within each running process. Failover uses the current model input, including completed tool results.

---

## API reference

Every route except `/health` requires the `x-harvie-user-id` and `x-harvie-proxy-secret` headers. The browser gets them from the Next.js proxy at `/api/harvie/*`.

| Area | Endpoints |
|---|---|
| Health | `GET /health` |
| Chat | `POST /chat/start` · `POST /chat` · `POST /chat/connections/complete` · `GET /greeting` |
| Sessions | `GET /sessions` · `POST /sessions` · `GET/PATCH/DELETE /sessions/{session_id}` · `POST /session/close` |
| Memory | `GET /memory` |
| Open loops | `GET/POST /open-loops` · `PATCH /open-loops/{loop_id}` · `POST /open-loops/{loop_id}/complete` · `POST /open-loops/{loop_id}/snooze` |
| Integrations | `GET /integrations` · `GET /integrations/directory` · `GET /integrations/connected` · `GET /integrations/{toolkit}/status` · `POST /integrations/connect` |
| Feed | `GET /feed` · `POST /feed/{item_id}/read` · `POST /feed/read-all` · `DELETE /feed/{item_id}` |
| Approvals | `GET /pending-actions` · `GET /pending-actions/{action_id}` · versioned approve, reject and edit requests |
| Tasks | `GET /tasks` · `GET /tasks/{task_id}` · `POST /tasks/{task_id}/cancel` |
| Model keys | `GET /api-keys` · `PUT/DELETE /api-keys/{provider}` · `POST /api-keys/{provider}/test` · `GET/PUT /llm` |

Call the API directly:

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -H "x-harvie-user-id: local_user" \
  -H "x-harvie-proxy-secret: $HARVIE_API_PROXY_SECRET" \
  -d '{"message":"hey harvie","session_id":null}'
```

Or chat in the terminal. Set `HARVIE_USER_ID`, plus `COMPOSIO_USER_ID` if you want connected tools, in `.env` first:

```bash
python -m harvie
```

---

## Testing

The backend suite runs against a real, disposable PostgreSQL database. `pytest` isn't in `requirements.txt`, so install it once inside the virtual environment:

```bash
source .venv/bin/activate
pip install pytest
createdb harvie_test

PYTHON_DOTENV_DISABLED=1 DATABASE_URL=postgresql://localhost:5432/harvie_test \
  HARVIE_API_PROXY_SECRET=test-secret python -m pytest tests/ -v
```

`PYTHON_DOTENV_DISABLED=1` keeps your development `.env` credentials and tracing settings out of the test process. The suite covers the Jev gate (fallback, parsing, and tool subsetting), the feed, pending-action, and task stores, API authentication and identity scoping, encrypted BYOK and provider error handling, preference-learning rules, the learning dedup guard, LLM fallback, and tracing labels.

Run `python -m benchmarks.model_routing` for matched mock responses through the three provider adapters. Add `--live` to run the same synthetic conversations against configured model endpoints. Tools read local fixtures in either mode. Only the live run measures model quality, latency, and token usage.

Frontend checks:

```bash
cd frontend
npm test && npm run lint && npm run typecheck
```

---

## Deployment

Harvie is set up to run the API on **Render** and the web app on **Vercel**.

**Backend on Render.** The [`render.yaml`](render.yaml) blueprint provisions the `harvie-backend` web service and the `harvie-db` PostgreSQL database.

- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn harvie.api.main:app --host 0.0.0.0 --port $PORT`
- `DATABASE_URL` is wired from the database, and `HARVIE_API_PROXY_SECRET` is generated for you.
- Set `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `GROQ_API_KEY`, and your [fallback settings](#model-routing) in the Render dashboard. Set `HARVIE_ENCRYPTION_KEY` to enable saved personal keys. For an existing service, add new credentials in the dashboard before deploying the model routes. [Render environment configuration](https://render.com/docs/configure-environment-variables)
- Set `SUPERMEMORY_API_KEY`, `COMPOSIO_API_KEY`, `TYPESAFE_API_KEY`, `TAVILY_API_KEY`, `HARVIE_ALLOWED_ORIGINS`, and the `LANGSMITH_*` values for the integrations you use.

**Frontend on Vercel.**

- Set the root directory to `frontend`.
- Set `HARVIE_API_URL` (required in production) to the Render URL, with no trailing slash.
- Set `HARVIE_API_PROXY_SECRET` to the same value Render generated.
- Set `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY`.

---

<div align="center">
<sub>Built with LangGraph, FastAPI, Next.js, and PostgreSQL · Side-page order lives in <code>frontend/src/lib/side-navigation.ts</code></sub>
</div>
