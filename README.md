# Vandalizer

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![React](https://img.shields.io/badge/React-19-61dafb.svg)](https://react.dev/)
[![NSF Award #2427549](https://img.shields.io/badge/NSF-2427549-blue.svg)](https://www.nsf.gov/awardsearch/showAward?AWD_ID=2427549)

**AI-powered document intelligence for research administration.**

Vandalizer is an open-source, self-hosted platform for AI-powered document review and data extraction, purpose-built for research administration offices at universities. It gives offices of sponsored programs, grants offices, compliance teams, and other university units a single tool for processing the large volumes of grant proposals, award documents, and regulatory filings that flow through every funding cycle.

These offices typically review hundreds of documents per cycle to extract deadlines, budgets, compliance requirements, PI information, and sponsor-specific terms. Much of this work is manual, repetitive, and error-prone. Vandalizer automates it with configurable LLM-powered extraction workflows that pull structured data from uploaded documents, chain tasks into repeatable pipelines, and let staff ask natural-language questions against their document collections with citation-backed answers.

The project was developed at the University of Idaho under the NSF GRANTED program (Award [#2427549](https://www.nsf.gov/awardsearch/showAward?AWD_ID=2427549)) and is designed to be adopted by other institutions. It is fully self-hosted, runs on commodity infrastructure, and supports any OpenAI-compatible LLM provider including local models via Ollama.

## Agentic chat

As of v5.0, chat drives the platform. A pydantic-ai agent with **49 tools** can search documents, query knowledge bases, run and author extractions and workflows, set up automations, manage projects, and run validation — from plain-English prompts. The dedicated editors are all still there; chat is a second way into the same machinery, not a replacement for it.

Three properties separate it from generic AI chat:

- **Validated answers.** Results carry a quality score, accuracy, consistency, and the number of test cases behind them. The score is computed from stored `ValidationRun` records and stripped from the payload before the model sees it, so the agent cannot inflate its own grade.
- **Cited sources.** Knowledge-base answers show the passages they used, with click-through to the source document and page.
- **Confirmation on writes.** All 19 state-changing tools preview first and execute only after the user approves. Every tool call runs as the calling user, against that user's team scope — the agent holds no privileges of its own.

See the [Agentic Chat User Guide](docs/AGENTIC_CHAT_USER_GUIDE.md) to get started, or the [Tools Reference](docs/AGENTIC_CHAT_TOOLS_REFERENCE.md) for the full catalog.

## Features

- **Agentic Chat** - Drive the whole platform by conversation: find and read documents, build and run extractions and workflows, manage projects, and validate results, with quality badges and cited sources inline
- **Structured Extraction** - Pull dates, budgets, requirements, and more from PDFs into clean structured data, with per-field source tracking: click any extracted value to jump to the passage and page it came from, or see an explicit "no source found" when it can't be traced
- **Workflow Engine** - Chain extraction tasks into repeatable pipelines with dependency resolution, built in the visual editor or described in chat
- **RAG Chat** - Ask questions against your document collection with citation-backed answers
- **Projects** - Gather the files, knowledge base, pinned tools, and chat for one grant or effort in a single scoped workspace, sharable to a team or via invite link. Files added to a project are auto-indexed, so project-wide chat works with no knowledge base to build
- **Validate & Improve** - Score and automatically tune your extractions, workflows, and knowledge bases against a test set, with certified results
- **Automations** - Run a workflow on every new upload, on a schedule, via API, or from Microsoft 365 intake
- **Certification** - AI Literacy is one module on checking AI answers against sources. Workflow Architect covers extraction, workflow design, validation, batch processing, and governance in ten. Each awards its own certificate.
- **Team Collaboration** - Multi-tenant workspaces with role-based access and shared libraries
- **Custom Branding** - White-label the deployment with your institution's name, logo, icon, brand color, and branded email — set in the admin UI, applied at runtime with no redeploy
- **Self-Hosted** - Run on your own infrastructure with full control over your data. A single server with 16 GB of RAM is sufficient; see the [Deployment Guide](DEPLOY.md) for details on local LLM/OCR hosting options for fully air-gapped installations, and for deploying to Kubernetes with the bundled [Helm chart](charts/vandalizer/README.md).

## Prerequisites

| Tool | Version | Install |
|------|---------|---------|
| Docker & Docker Compose (or podman + podman-compose) | Recent | [docs.docker.com/get-docker](https://docs.docker.com/get-docker/) · [podman.io](https://podman.io/docs/installation) |
| Python | >= 3.11, < 3.13 | [python.org](https://www.python.org/downloads/) (local dev only) |
| Node.js | >= 24.22.1, < 25 (see `.nvmrc`) | [nodejs.org](https://nodejs.org/) (local dev only) |
| `uv` | Latest | [docs.astral.sh/uv](https://docs.astral.sh/uv/) (local dev only) |

A container engine is required for both paths below — Docker, or podman with podman-compose (the scripts detect which is installed; see [DEPLOY.md](DEPLOY.md#container-engine-docker-or-podman)). Python, Node.js, and `uv` are only needed for local development (Option B).

## Quickstart

### Interactive setup (recommended)

The setup wizard handles everything — environment configuration, secret generation, Docker builds, service startup, admin account creation, and database seeding — in a single interactive session:

```bash
git clone https://github.com/ui-insight/vandalizer.git
cd vandalizer
./setup.sh
```

The frontend is available at `http://localhost` and the API at `http://localhost:8001` when setup completes.

After initial setup, `./setup.sh` is the single entry point for all deployment operations:

| Command | What it does |
|---------|-------------|
| `./setup.sh` | First-time install, or re-run to choose repair/upgrade/redeploy |
| `./setup.sh --repair` | Diagnose and fix a broken deployment (restart crashed services, rebuild missing images, re-run bootstrap) |
| `./setup.sh --upgrade` | Pull latest code, take a backup, rebuild images, and redeploy |
| `./setup.sh --redeploy` | Rebuild and restart from current code (after local edits, no git pull) |
| `./status.sh` | Read-only health check and system status report |

### Manual setup: Docker Compose

If you prefer to run each step yourself:

```bash
git clone https://github.com/ui-insight/vandalizer.git
cd vandalizer

# Configure environment
cp backend/.env.example backend/.env
# Edit backend/.env — at minimum, set JWT_SECRET_KEY:
#   python -c "import secrets; print(secrets.token_urlsafe(64))"
# LLM API keys are configured later in the admin UI, not in .env.

# Build and start everything
docker compose up --build -d

# Bootstrap the first admin account and optional shared default team
docker compose exec \
  -e ADMIN_EMAIL=admin@example.edu \
  -e ADMIN_PASSWORD='change-me-now' \
  -e ADMIN_NAME='Initial Admin' \
  -e DEFAULT_TEAM_NAME='Research Administration' \
  api python bootstrap_install.py

# Verify everything is set up correctly
./status.sh
```

The status script checks Docker services, API health, environment config, admin accounts, the seeded catalog, and storage volumes — and gives actionable recommendations for anything that's missing or misconfigured.

Log in at `http://localhost` with the admin credentials you provided to the bootstrap command.

Bootstrap notes:

- The bootstrap script also seeds the catalog's **Starter examples** — pre-built workflows and extraction templates for common grant types (NSF, NIH, DOD, DOE) — so they're available immediately under the **Everyone** tab in the Library and Knowledge Bases.
- If `CONFIG_ENCRYPTION_KEY` is not set in `.env`, the bootstrap script auto-generates one and prints it. Copy it into your `.env` to persist it across restarts — it is used to encrypt LLM API keys stored in MongoDB.
- `DEFAULT_TEAM_NAME` is optional. If omitted, users will start in their personal team only.
- New users always get a personal team. When a default team is configured, they also auto-join it on first registration or SSO login.
- The bootstrap admin also keeps a personal team. After the first login, switch to the shared default team in the UI if that should be the primary workspace.
- Persistent Docker volumes in the default compose setup:
  - `mongo-data`: MongoDB application data
  - `uploads`: uploaded source documents
  - `chroma-data`: ChromaDB embeddings and vector index
- Common operator commands:
  - `docker compose restart api celery frontend`
  - `docker compose logs -f api`
  - `docker compose down`

### Option B: Local development

```bash
git clone https://github.com/ui-insight/vandalizer.git
cd vandalizer

# Start infrastructure (Redis, MongoDB, ChromaDB)
docker compose up -d redis mongo chromadb

# Configure environment
cp backend/.env.example backend/.env
# Edit backend/.env — at minimum, set JWT_SECRET_KEY:
#   python -c "import secrets; print(secrets.token_urlsafe(64))"

# Install and run the backend (terminal 1)
make backend-install
cd backend
uv run uvicorn app.main:app --reload --port 8001

# Start the frontend (terminal 2)
make frontend-install
cd frontend
npm run dev

# Start Celery workers (terminal 3)
cd backend
./run_celery.sh start

# Bootstrap the first admin account (terminal 4, from repo root)
cd backend
uv run python bootstrap_install.py
# Requires ADMIN_EMAIL and ADMIN_PASSWORD env vars. Example:
#   ADMIN_EMAIL=admin@example.edu ADMIN_PASSWORD=secret \
#     ADMIN_NAME='Initial Admin' DEFAULT_TEAM_NAME='Research Administration' \
#     uv run python bootstrap_install.py
```

The frontend dev server runs at `http://localhost:5173` and proxies API requests to the backend on port 8001.

> **Note:** MongoDB is mapped to host port **27018** (not the default 27017) to avoid conflicts with any local MongoDB instance. The `.env.example` defaults already account for this.

### Verification commands

```bash
make backend-install frontend-install
make ci

# Optional non-gating backend static analysis backlog
make backend-backlog

# Release-grade validation, including both Docker builds
make release-check
```

Before tagging an operator-facing release, walk through [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).

## Environment Variables

Copy `backend/.env.example` to `backend/.env`. Key variables:

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `JWT_SECRET_KEY` | **Yes** | *(none — must set)* | Secret key for JWT authentication. Generate with `python -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `MONGO_HOST` | No | `mongodb://localhost:27018/` | MongoDB connection URI |
| `MONGO_DB` | No | `vandalizer` | MongoDB database name |
| `REDIS_HOST` | No | `localhost` | Redis host |
| `CONFIG_ENCRYPTION_KEY` | No | *(auto-generated by bootstrap)* | Fernet key for encrypting LLM API keys in MongoDB. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. If omitted, `bootstrap_install.py` generates one — copy it into `.env` to persist across restarts. |
| `OUTBOUND_URL_ALLOWED_HOSTS` | No | *(empty)* | Comma-separated exact hostnames that workflow API/Fetch steps and callbacks may reach even though they resolve to a private address (e.g. an on-campus API). Admins can also manage this list in Admin → System Config → Endpoints → Allowed private hosts; the two are merged. Everything else keeps the SSRF block. |

See `.env.example` for the full list including SMTP, ChromaDB, and upload directory settings.

## LLM Configuration

LLM models are configured at runtime through the admin UI — no environment variables or server restarts required.

Navigate to **Admin → System Config → Models** to add LLM providers. Each model entry includes:

- **Name** — model identifier (e.g., `gpt-4o`, `claude-sonnet-4-20250514`, `llama3.1:70b`)
- **API Key** — provider API key (stored encrypted in the database)
- **Endpoint** — API URL (leave empty for OpenAI-hosted models)
- **Protocol** — `openai`, `anthropic`, `openrouter`, `ollama`, or `vllm` (or leave blank for auto-detect)

Vandalizer works with any provider that exposes an OpenAI-compatible API — including OpenAI, Azure OpenAI, Anthropic (Claude), OpenRouter, Google Gemini (via its OpenAI-compatibility endpoint), Ollama (local models), and vLLM. It does **not** integrate with Microsoft 365 Copilot, which is an end-user product rather than a developer API. See the [provider compatibility table in `DEPLOY.md`](DEPLOY.md#provider-compatibility) for endpoint URLs and per-provider notes.

## Web Search (optional)

The agentic chat can search the public web when an answer isn't in the user's own documents. This is **off until an administrator configures a provider** — with none set, the tool reports that web search is unavailable rather than failing the request.

Navigate to **Admin → System Config → Endpoints** and set:

| Field | Description |
|-------|-------------|
| **Web Search Provider** | `mindrouter` (campus search proxy), `tavily`, `searxng` (self-hosted) or `brave`. Any other value is rejected on save |
| **Web Search Endpoint** | The provider's search API URL. Optional for `mindrouter` and `tavily`, which have defaults. A SearXNG on a private address needs its host in **Outbound URL allowed hosts** |
| **Web Search API Key** | Provider API key (stored encrypted, same Fernet key as LLM credentials) |

**Test Search** runs a real query with the values on screen, before you save, and fails if the provider returns no results. The same provider serves workflow **Web Search** steps and a knowledge base's **Find pages from a topic**. Each query leaves the deployment for the provider; every search is recorded (who, from which feature, provider, the first 200 characters of the query, result count) and listed under **Admin → Audit → Web searches**, with a CSV export.

Reading a URL a user pastes into chat (`fetch_url`) needs no provider and works whenever the backend has outbound network access. Both tools make **server-side** outbound requests; see [Agentic chat web access](DEPLOY.md#agentic-chat-web-access) for the egress and air-gap considerations.

## PDF Processing & OCR

Vandalizer offers two approaches for extracting text from PDF documents. Both are configured in the admin UI — no environment variables or restarts required.

### Option 1: OCR endpoint (recommended for scanned documents)

Navigate to **Admin → System Config → Endpoints**, pick an **OCR Service Type**, and set the **OCR Endpoint** URL.

**Docling-Serve** — point the endpoint at a [docling-serve](https://github.com/docling-project/docling-serve) deployment (the service root is enough) and set its conversion options — `do_ocr`, `ocr_engine`, `ocr_lang`, `table_mode`, `picture_description_api`, and the rest — as JSON in the same panel.

**Plain text response** — any HTTP service that accepts a multipart PDF upload on the field `file` and returns the extracted text as the response body. Common choices include:

- A self-hosted [Marker](https://github.com/VikParuchuri/marker) instance
- A self-hosted [Surya](https://github.com/VikParuchuri/surya) instance
- A wrapper around [Tesseract](https://github.com/tesseract-ocr/tesseract)
- A wrapper around a cloud OCR API (Azure Document Intelligence, AWS Textract, Google Document AI)

When the OCR endpoint is configured, Vandalizer sends PDFs to it first and falls back to basic text extraction (PyPDF2) if the endpoint is unreachable or returns insufficient text.

When no OCR endpoint is configured, Vandalizer uses PyPDF2 for direct text extraction. This works well for digitally-created PDFs but will produce poor results on scanned documents.

### Option 2: Multimodal LLM (vision-based extraction)

For models that support vision (e.g., GPT-4o, Claude Sonnet), Vandalizer can bypass OCR entirely and send PDF pages as images directly to the LLM. Enable this under **Admin → System Config → Extraction** by toggling **Use Document Images (Multimodal)**.

This approach works well for visually complex documents (tables, forms, mixed layouts) but uses more LLM tokens than text-based extraction.

## Architecture

```
React Frontend  -->  FastAPI Backend  -->  MongoDB
                         |
                    Celery Workers
                         |
              Redis / ChromaDB / LLM APIs
```

- **Backend**: FastAPI with Beanie ODM, pydantic-ai agents (`backend/`)
- **Frontend**: React 19, Vite, Tailwind CSS v4, TanStack Router (`frontend/`)
- **Task Queues**: Celery with named queues (uploads, documents, workflows, etc.)
- **Vector Store**: ChromaDB for document embeddings and RAG
- **Package Manager**: `uv` (Python), `npm` (frontend)
- **Canonical checks**: root `make` targets (`make backend-ci`, `make frontend-ci`, `make backend-static`, `make release-check`)

## Documentation

- [Agentic Chat User Guide](docs/AGENTIC_CHAT_USER_GUIDE.md) — what the chat can do, for end users
- [Agentic Chat Tools Reference](docs/AGENTIC_CHAT_TOOLS_REFERENCE.md) — all 49 tools, parameters, and authorization rules
- [Quality Signals Explained](docs/QUALITY_SIGNALS_EXPLAINED.md) — how scores, tiers, and badges are computed
- [External API Reference](docs/api.md)
- [Management API Reference](docs/mgmt-api.md)
- [Anonymous Telemetry](docs/telemetry.md)
- [Long-Document Model Routing](docs/long-document-model-routing.md)
- [Authorization Matrix](AUTHORIZATION_MATRIX.md)
- [Deployment Guide](DEPLOY.md)
- [Helm Chart](charts/vandalizer/README.md) — Kubernetes deployment
- [Operations Guide](OPERATIONS.md)
- [Release Checklist](RELEASE_CHECKLIST.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Code Review Graph](docs/review-graph.md) — optional local code graph for reviewers
- [Security Policy](SECURITY.md)
- [Changelog](CHANGELOG.md)

## License

This project is licensed under the GNU General Public License v3.0. See [LICENSE.MD](LICENSE.MD) for details.

## Acknowledgments

This material is based upon work supported by the **National Science Foundation** under Award No. **2427549**. Any opinions, findings, and conclusions or recommendations expressed in this material are those of the author(s) and do not necessarily reflect the views of the National Science Foundation.

Developed by the [Artificial Intelligence for Research Administration (AI4RA)](https://ai4ra.uidaho.edu) team at the **University of Idaho**.
