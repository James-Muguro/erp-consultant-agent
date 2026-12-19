# Tarzyna

Tarzyna is a FastAPI and React application for ERP implementation teams. It combines a six-phase consulting workflow with user authentication, project workspaces, structured deliverables, document review, testing, training, and role-specific views for functional consultants, developers, business-development users, and ERP users.

The project is intended to reduce the manual work of turning stakeholder information into ERP requirements, process maps, solution designs, test coverage, and training material while keeping project decisions and deliverables in a persistent, reviewable workspace.

**Live deployment:** https://erpconsultant-ai-piyd.onrender.com

![Tarzyna project workspace](docs/tarzyna-workspace.png)

## Problem

ERP consulting work repeats across projects but requires structured, project-specific documentation. Requirements, as-is and to-be processes, configuration decisions, QA and UAT cases, and end-user guidance are commonly assembled in separate documents and tools. Context also changes hands between consultants, developers, stakeholders, and ERP users.

The project addresses that coordination problem by:

- Generating drafts from a shared project context.
- Recording requirements, process steps, solution decisions, test cases, and training steps as structured data.
- Persisting project progress and document revisions in a database.
- Providing role-based and artifact-grant-based views for the people involved.
- Keeping chat, project status, issues, uploads, and generated documents in one application.

## What it does

### Consulting workflow and artifacts

- **Six-phase ERP workflow:** An orchestrator runs requirements gathering, process mapping, solution design, QA testing, UAT testing, and training. Each phase checks for required upstream output before it runs.
- **Structured consulting artifacts:** Agents produce requirements, process maps, solution designs, QA test cases, UAT scenarios, and training materials. The project-intelligence layer syncs these outputs into versioned database records.
- **Generated Word documents:** The document generator creates `.docx` deliverables for requirements, process maps, QA and UAT specifications, user manuals, solution designs, and tender responses.
- **ERP knowledge and web research:** Agents can use registered ERP-specific knowledge modules and SerpAPI-backed web search when search is enabled.

### Project workspace

- **Project workspace:** The React UI lists projects and exposes chat, requirements, process steps, solution decisions, testing, training, uploads, issues, health, consistency checks, and deliverable panels.
- **Document uploads and extraction:** Project users can upload supported documents; the backend extracts text for later use and stores uploads in configured S3-compatible object storage.
- **Project chat:** Chat can run outside a project or within a project session. Project chat retains the project context and streams agent activity and responses with server-sent events.
- **Tender and opportunity workflow:** Business-development users can maintain opportunities, requirements, terms of reference, generated tender responses, and finalized organizational knowledge.
- **Project intelligence and review:** Requirements and process steps can be revised with history, solution decisions can record actual outcomes, test cases can be marked or reopened, and issues can move through completion/review states.
- **Attention inbox:** Project-related attention items and ERP-user requests appear in a unified inbox with resolution and source navigation.

### Users and access

- **Authentication and authorization:** Accounts support email/password login, email verification, MFA via email OTP, password reset, refresh-token rotation, organization membership, application roles, and CSRF protection.
- **Roles and organizations:** The application distinguishes organization owner/admin/member roles from application roles such as functional consultant, developer, ERP user, and business development.
- **Artifact grants:** Functional consultants can grant ERP users access to a requirements questionnaire, FRD, UAT scenarios, or training materials for a specific project.
- **ERP-user workspace:** Granted users can view allowed artifacts, submit questionnaire answers, review FRD information and sign-offs, inspect UAT scenarios and training materials, and submit support requests.

### Technology and operations

- **Multi-provider LLM routing:** The shared LLM client supports Gemini, Groq, OpenAI, Anthropic, and NVIDIA NIM providers with provider fallback and model selection.
- **Observability:** The backend includes structured logging, metrics, request IDs, health and readiness endpoints, and bounded timeout/retry behavior for LLM calls.

## How it works

```text
React/Vite UI
      |
      | JWT/CSRF-authenticated HTTP and SSE
      v
FastAPI API + static frontend server
      |
      +--> Authentication, organizations, RBAC, uploads
      +--> ERP orchestrator
      |       |
      |       +--> Requirements agent
      |       +--> Process-mapping agent
      |       +--> Solution-design agent
      |       +--> QA testing agent
      |       +--> UAT testing agent
      |       +--> Training agent
      |
      +--> ERP knowledge / web search / document tools
      |
      +--> SQL database (SQLite locally, PostgreSQL in production)
      +--> S3-compatible object storage (optional uploads)
```

The orchestrator creates or loads a project session, executes each phase in sequence, and passes upstream phase output to dependent agents. Session state, document records, structured project intelligence, user roles, grants, opportunities, and review history are stored by SQLAlchemy models. The React application calls the API and consumes streamed chat events rather than invoking agents directly.

The CLI entry point exposes the same orchestrator for an interactive full workflow or individual phase execution. It does not create an authenticated organization context.

## What it delivers

A complete workflow can produce:

- A requirements register and requirements discovery workbook.
- AS-IS/TO-BE process maps.
- A solution-design document with configuration, integration, and decision information.
- QA test-case specifications.
- UAT test specifications.
- ERP user manuals or training material.
- A project report and per-phase diagnostic information.
- Structured requirements, process steps, solution decisions, test cases, training steps, issues, baselines, and trace links in the workspace.
- Tender responses for opportunities when that workflow is used.

Documents are Word `.docx` files. Project state and generated-document metadata are persisted in the configured database.

## How it differs from general chat and template tools

General chat assistants can draft an ERP document, but do not by themselves maintain the project lifecycle, phase prerequisites, database-backed revision history, or role boundaries. Static template sets provide format but require a consultant to supply and coordinate all content.

Tarzyna keeps the workflow in executable agents and shared project state. It uses upstream output as downstream context, converts agent output into structured records, and provides separate views for consultants and ERP users.

The more specific differentiators are trace links from requirements through process, design, test, and training records; version history for requirements, process steps, and solution decisions; and consultant review actions that revise, record actual outcomes, report failures, mark work complete, confirm completion, or reopen items. Generated documents and project state remain tied to the same database-backed workspace instead of each prompt response existing as an isolated artifact.

## Technology stack

| Area | Technology | Role |
| --- | --- | --- |
| API | Python, FastAPI, Uvicorn | HTTP API, streaming chat, static frontend serving |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS | Project and ERP-user workspaces |
| LLM | Gemini, Groq, OpenAI, Anthropic, NVIDIA NIM | Configurable provider fallback and structured generation |
| Data | SQLAlchemy, Alembic | Database models and migrations |
| Databases | SQLite, PostgreSQL | Local persistence and production persistence |
| Storage | boto3 with S3-compatible services | Project upload storage |
| Documents | python-docx, ReportLab, PyPDF | Word document generation and document-related processing |
| Authentication | JWT, bcrypt, CSRF cookies | Account login and state-changing request protection |
| Search | SerpAPI | Optional web research |
| Logging | structlog, OpenTelemetry libraries | Structured logs and tracing support |
| Testing | pytest, Vitest, Testing Library | Backend and frontend test suites |
| Deployment | Docker, Render configuration | Multi-stage build and web-service deployment |

## Getting started

### Prerequisites

- Python 3.12 for the Docker build; Python 3.10 or newer is the documented source compatibility target.
- Node.js 22 for the frontend Docker build and for frontend development.
- One fully configured LLM provider: API key plus model identifier.
- A JWT signing secret of at least 32 characters.
- PostgreSQL is optional for local development; SQLite is the default.
- Object storage is optional; upload endpoints remain unavailable unless it is configured.

### Install the backend

Windows:

```bash
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

Unix-style shell:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Configure the environment

Copy the repository template on Windows:

```bash
copy .env.example .env
```

Copy it on Unix-style shells:

```bash
cp .env.example .env
```

Use the `.env.example` template as the source of names and defaults. No real credentials are included here or in the repository README.

**Minimum to run:** set `JWT_SECRET_KEY`, set `DATABASE_URL` if you are not using the SQLite default, and fully configure at least one LLM provider with both its API-key variable and model variable. Email delivery and S3-compatible object storage are optional.

Core groups of environment variables:

| Names | Purpose |
| --- | --- |
| `JWT_SECRET_KEY` | Required secret for signing HS256 access tokens. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini provider credentials and model. |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq provider credentials and model. |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI provider credentials and model. |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Anthropic provider credentials and model. |
| `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `NVIDIA_MODEL` | NVIDIA NIM provider credentials and model routing. |
| `LLM_PROVIDER_ORDER` | Ordered provider fallback list. |
| `SERPAPI_API_KEY`, `ENABLE_GOOGLE_SEARCH` | SerpAPI credential and web-search feature gate. |
| `DATABASE_URL` | SQLAlchemy database URL; SQLite is the default. |
| `S3_BUCKET_NAME`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION`, `S3_ENDPOINT_URL`, `MAX_UPLOAD_SIZE_MB` | S3-compatible object storage and upload limit. |
| `ALLOWED_ORIGINS`, `TRUSTED_PROXY_HOPS`, `FRONTEND_BASE_URL` | CORS, proxy, and deployed frontend-link configuration. |
| `EMAIL_DELIVERY_ENABLED`, `EMAIL_PROVIDER` | Enables email and selects `smtp` or `http_api`. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_ADDRESS`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | SMTP email transport. |
| `EMAIL_HTTP_API_URL`, `EMAIL_HTTP_API_KEY`, `EMAIL_HTTP_FROM_ADDRESS`, `EMAIL_HTTP_FROM_NAME`, `EMAIL_HTTP_BODY_TEMPLATE`, `EMAIL_HTTP_EXTRA_HEADERS`, `EMAIL_HTTP_AUTH_HEADER_NAME`, `EMAIL_HTTP_AUTH_HEADER_PREFIX` | HTTP email transport. |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`, `PENDING_AUTH_EXPIRE_MINUTES` | Authentication token lifetimes. |
| `OTP_LENGTH`, `OTP_EXPIRE_MINUTES`, `OTP_MAX_ATTEMPTS`, `OTP_RESEND_INTERVAL_SECONDS` | Email MFA behavior. |
| `EMAIL_VERIFICATION_EXPIRE_HOURS`, `PASSWORD_RESET_EXPIRE_MINUTES` | Verification and reset-token lifetimes. |
| `LOGIN_MAX_FAILED_ATTEMPTS`, `LOGIN_LOCKOUT_DURATION_MINUTES` | Progressive login lockout. |
| `AUTH_COOKIE_*` | Refresh/CSRF cookie configuration. |
| `OUTPUT_DIR`, `LOGS_DIR`, `LOG_LEVEL`, `LOG_FORMAT` | Generated-file locations and logging. |

The settings loader also accepts generation, timeout, memory, and request-size controls defined in `src/config/settings.py`.

### Run locally

Apply migrations, then start the API:

```bash
alembic upgrade head
uvicorn src.orchestrator_api:app --reload --host 127.0.0.1 --port 8000
```

The combined application is available at `http://127.0.0.1:8000`. API documentation is at `/docs`.

For frontend development, install and start Vite in a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

The Vite server proxies `/api`, `/health`, and `/ready` to the FastAPI server.

The CLI workflow is also available:

```bash
python src/main.py workflow --project-name "Example Implementation" --module "FI" --input "Describe the stakeholder requirements"
```

The demo script:

```bash
python demo.py
```

### Run tests

Backend:

```bash
pytest -q tests/
```

Focused backend run without external-API or timing tests:

```bash
pytest -q -m "not api and not timing" tests/
```

Backend coverage:

```bash
pytest -q --cov=src --cov-report=html --cov-report=term-missing tests/
```

Frontend:

```bash
cd frontend
npm run test
npm run build
npm run lint
```

## Typical usage

1. Sign up and verify the account if email delivery is enabled.
2. Sign in and create or open a project workspace.
3. Enter the project name, ERP system, module, initial stakeholder input, process name, and user roles.
4. Run the requirements phase, then execute later phases as upstream prerequisites become available.
5. Review structured requirements, process steps, solution decisions, test cases, and training steps.
6. Download or review generated `.docx` documents.
7. Upload supporting PDF, DOCX, TXT, or Markdown documents; replace or remove them from the project workspace.
8. Assign ERP-user grants for generated artifacts or project uploads in Team Access. Recipients see only active grants and retrieve documents through short-lived download links.
9. Triage routed work in the consultant inbox: open details, follow the source workflow, mark items read or unread, and resolve completed hand-offs.

For the opportunity workflow, a business-development user creates an opportunity, records requirements, extracts or revises a terms-of-reference draft, generates a response, finalizes it, and can mark the opportunity won.

## Deployment

The Docker build has two stages:

- Node 22 builds `frontend/dist`.
- Python 3.12 installs `requirements.txt`, copies the application and frontend build, then runs Alembic and Uvicorn on `$PORT`.

Local container flow:

```bash
docker build -t tarzyna .
docker run --env-file .env -p 8000:8000 tarzyna
```

The repository includes `render.yaml` for deploying Tarzyna as a Docker web service. Render uses `/ready` as the health check so deployment waits for database readiness. Configure the deployment secrets and database URL through the host. The Docker startup command runs `alembic upgrade head` before Uvicorn.

## Project structure

```text
src/
  main.py                 CLI entry point
  orchestrator.py         Six-phase workflow coordinator
  orchestrator_api.py     FastAPI application and primary API routes
  agents/                 Requirements, process, design, testing, and training agents
  api/                    Opportunity, attention, grant, and ERP-user routers
  auth/                   Authentication, RBAC, permissions, and tenant access
  db/                     SQLAlchemy models and database engine
  memory/                 Session state and project memory
  models/                 Pydantic output schemas
  services/               Project intelligence, consistency, issues, and support workflows
  storage/                S3-compatible object storage
  tools/                  ERP knowledge, extraction, document generation, search, and test tools
  utils/                  LLM routing, prompts, logging, and resilience
frontend/src/             React routes, pages, components, API clients, and tests
tests/                    Backend pytest suites and evaluation tooling
migrations/               Alembic migration history
docs/                     Architecture and user documentation
output/                   Local session, document, log, and memory artifacts
templates/                Repository templates
```

## Vision and roadmap

Tarzyna is built to become a connected ERP consulting workspace that carries project context and decision history across requirements, design, testing, training, and stakeholder review. Its longer-term direction is to make ERP implementation knowledge reusable across projects while keeping consultant review and human approval in the workflow.

### Known gaps

The following items are not established as complete implementations and should not be treated as working features:

- Extend ERP-user questionnaire submissions into the structured requirements register. The current endpoint records the submitted answers and explicitly does not yet convert them into requirements.
- Complete broad multi-region deployment hardening. The Render configuration is a single Docker web service and uses `/ready` for database-dependent readiness.
- Move from IP-based rate limiting to a per-account quota that does not share one bucket across users behind the same NAT.
- Expand text-only process maps and static ERP knowledge with richer diagrams and maintained, broader ERP coverage.
- Expand browser-level UI verification beyond the existing component, API, and frontend unit tests.
- Complete broad multi-language support.

## Licence

This project is licensed under the MIT Licence. See [LICENSE](LICENSE).
