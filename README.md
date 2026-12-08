# Nova Chat

[![CI](https://github.com/Ishan-gulkotwar/nova-chat/actions/workflows/ci.yml/badge.svg)](https://github.com/Ishan-gulkotwar/nova-chat/actions/workflows/ci.yml)

**Live demo: [nova-chat-sigma-ten.vercel.app](https://nova-chat-sigma-ten.vercel.app)**. The API runs on free hosting,
so the first request after a quiet spell takes up to a minute while the server wakes up.

A self-hosted AI chat app: a ChatGPT-style interface for local models through
[Ollama](https://ollama.com) and cloud models through OpenAI-compatible APIs (Groq, OpenAI,
OpenRouter, ...) and Anthropic's Claude API.

> **Status:** v1.0. Deployed with Vercel (frontend), Render (API), Neon (Postgres + pgvector) and Groq.

## Features (so far)

- Chat with local models through Ollama, with replies **streamed token by token** (Server-Sent Events)
- **Stop** button that cancels generation all the way through to the model
- Markdown rendering with syntax-highlighted code blocks and a copy button
- Model selector populated from the models installed in Ollama
- **Saved chat history** (SQLite): a sidebar of past chats with new, rename, delete and search
  (matches titles and message text); every chat has its own URL
- Partial replies are saved too, when you press Stop or the model fails
- **Per-chat system prompt** (e.g. "You are a concise Python tutor")
- **Multiple providers**: Ollama plus any OpenAI-compatible API (Groq, OpenAI, OpenRouter, LM Studio...)
  and Anthropic Claude, all in one model picker; **switch models mid-conversation**
- **Settings page** to add, test, enable/disable and remove providers; API keys are **encrypted at
  rest** (Fernet, key derived from `SECRET_KEY`) and never sent back to the browser
- **Accounts**: sign-up/login with Argon2id-hashed passwords and JWT access tokens; every chat is
  private to its owner (other users get a 404, not a 403)
- **Admin role**: the first account becomes admin; admins manage providers and users
  (promote, deactivate), regular users just chat
- **Chat with your documents (RAG)**: attach PDF, TXT or Markdown files to a chat; they're chunked
  and embedded in the background, the most relevant passages are retrieved for each question,
  and answers **cite their sources** (file + page) with expandable excerpts; only the sources an
  answer actually cites are kept
- Vector search with **pgvector** on PostgreSQL, and a numpy fallback on SQLite for local development
- **Tool calling** with a bounded agent loop (max 5 rounds), implemented for all three provider
  formats (Ollama, OpenAI-compatible, Anthropic). Tools: a safe AST-based **calculator**, the
  **current time** in any time zone, a **web page reader** hardened against SSRF (blocks private
  and internal addresses, re-checks every redirect and the connected IP), and **web search**
  via Tavily with numbered, linked citations. Each tool call is shown live in the chat and saved
- **One-command deployment** with Docker Compose (nginx + FastAPI + PostgreSQL/pgvector, optional
  Ollama container); database schema managed by **Alembic** migrations that run on startup
- **Demo-ready**: per-user daily message limit (admins exempt), invite-only mode, and a
  "waking up the server" notice for free hosting's cold starts
- **CI** on every push (GitHub Actions): Ruff, ESLint, Prettier, type-checking, the full test suite
  on both SQLite and PostgreSQL, a migrations-vs-models drift check, and a Docker build + health check

## Tech stack

| Layer    | Tech                                                                 |
| -------- | -------------------------------------------------------------------- |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS v4, TanStack Query, React Router, react-markdown |
| Backend  | Python 3.11+, FastAPI, SQLModel (async SQLAlchemy), SQLite / PostgreSQL + pgvector, httpx, SSE, Fernet, Argon2, PyJWT, pypdf, numpy, BeautifulSoup |
| Testing  | pytest (backend), Vitest + Testing Library (frontend)                |
| Tooling  | Alembic, Docker Compose, nginx, GitHub Actions, Ruff, ESLint, Prettier |

## Project structure

```
nova-chat/
├── .github/workflows/ci.yml   lint, test and build on every push
├── docker-compose.yml         the whole stack: db, backend, frontend (+ optional ollama)
├── backend/    FastAPI app (app/), migrations (alembic/), tests (tests/), Dockerfile
└── frontend/   React + Vite app (src/), nginx config, Dockerfile
```

## Getting started (local development)

**Prerequisites:** Python 3.11+, Node.js 20+, Git, and [Ollama](https://ollama.com/download)
with a chat model and the embedding model used for documents:

```powershell
ollama pull llama3.2
ollama pull nomic-embed-text
```

### 1. Backend (Windows PowerShell)

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8000
```

On macOS/Linux, activate with `source .venv/bin/activate` and copy with `cp`.
Using `python -m <tool>` also works on Windows machines where Application Control
blocks the `.exe` launchers inside `.venv\Scripts`.

API docs: http://localhost:8000/api/docs

Chats are stored in `backend/nova_chat.db` (SQLite, created on first start). To start
fresh, stop the backend and delete that file.

Set `SECRET_KEY` in `backend/.env` to a random value (it encrypts saved API keys):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Open the app and **create an account: the first one becomes the admin**. Then add cloud
providers (e.g. a free [Groq](https://console.groq.com/keys) key) under **Settings**.
Set `ALLOW_REGISTRATION=false` in `backend/.env` to stop new sign-ups.

For the web search tool, add a free [Tavily](https://app.tavily.com) key to `backend/.env`:
`TAVILY_API_KEY=tvly-...` (the other tools work without it). Toggle tools per message with
the **🔧 Tools** button in the chat header.

### 2. Frontend (second terminal)

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. In development, Vite proxies `/api/*` to the backend.

### Running tests

```powershell
cd backend;  python -m pytest
cd frontend; npm test
```

The backend suite can also run against PostgreSQL + pgvector:
`TEST_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/nova_test python -m pytest`
(install the driver with `python -m pip install -e ".[dev,postgres]"`).

### Lint and format

```powershell
cd backend;  ruff check . ; ruff format .
cd frontend; npm run lint ; npm run format
```

### Database migrations (Alembic)

Migrations run automatically when the backend starts. A database created before migrations
existed is detected and adopted without losing data. After changing a model in `app/models.py`:

```powershell
cd backend
python -m alembic revision --autogenerate -m "describe the change"   # then review the new file
python -m alembic upgrade head
```

CI fails if the models and migrations ever drift apart (`alembic check`).

## Run everything with Docker

Needs [Docker Desktop](https://www.docker.com/products/docker-desktop/). Settings (including
`SECRET_KEY`, which must be at least 32 random characters) come from `backend/.env`.

```powershell
docker compose up --build -d     # then open http://localhost:8080
docker compose logs -f backend   # follow the logs
docker compose down              # stop; data stays in the "pgdata" volume
```

| Service    | What it is                                                              |
| ---------- | ----------------------------------------------------------------------- |
| `frontend` | nginx serving the built React app, proxying `/api` (streaming-friendly) |
| `backend`  | FastAPI + uvicorn as a non-root user; runs migrations at startup        |
| `db`       | PostgreSQL 16 + pgvector, not exposed outside Docker                    |
| `ollama`   | optional (`--profile ollama`); by default the Ollama on your computer is used |

## Deployment (free tier)

```
Browser ──> Vercel (React static build) ──HTTPS + CORS──> Render (FastAPI in Docker)
                                                              ├──> Neon (Postgres + pgvector)
                                                              ├──> Groq (chat models)
                                                              ├──> Gemini API (document embeddings)
                                                              └──> Tavily (web search, optional)
```

| Piece    | Host   | Config                                                                      |
| -------- | ------ | --------------------------------------------------------------------------- |
| Database | Neon   | Free plan, pgvector; migrations create the schema on first start             |
| API      | Render | [`render.yaml`](render.yaml) Blueprint: free Docker service, deploys after CI passes |
| Frontend | Vercel | Root directory `frontend`, `VITE_API_BASE_URL` = the Render URL; [`vercel.json`](frontend/vercel.json) |

1. **Neon:** create a project and copy its connection string (it can be pasted as-is).
2. **Render:** New → Blueprint → this repo. Fill in `DATABASE_URL`, `EMBEDDING_API_KEY`
   (Gemini) and, optionally, `TAVILY_API_KEY`. Set `CORS_ORIGINS` once the frontend URL is known.
3. **Vercel:** import the repo, root directory `frontend`, and set `VITE_API_BASE_URL`.
4. Open the site and register: the first account is the admin (registration starts closed, so
   nobody can claim it first). Add Groq under Settings, then set `ALLOW_REGISTRATION=true` on
   Render to open the demo.

The free API sleeps after 15 idle minutes; the first request then takes about a minute, and the
app says so while it waits.

## Roadmap

- [x] Phase 1: Monorepo setup, FastAPI + React hello world
- [x] Phase 2: Streaming chat with Ollama (SSE), Markdown rendering, model selector
- [x] Phase 3: Persistent chat history
- [x] Phase 4: Multiple providers (Ollama, OpenAI-compatible, Anthropic), encrypted API keys
- [x] Phase 5: Authentication (JWT), per-user chats, admin role
- [x] Phase 6: RAG: chat with your documents
- [x] Phase 7: Tool calling (calculator, time, web reader, web search)
- [x] Phase 8: Docker Compose, migrations, linting, GitHub Actions CI
- [x] Phase 9: Live demo deployment and polish

## Credits

Inspired by [Open WebUI](https://github.com/open-webui/open-webui). This is an
independent implementation and shares no code with it.

## License

[MIT](LICENSE)
