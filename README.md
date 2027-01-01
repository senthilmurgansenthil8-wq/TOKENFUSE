# TOKENFUSE

**Progress-aware runtime protection and FinOps for autonomous AI agents. Detect. Optimize. Protect. Recover.**

---

## Architecture & Tech Stack

- **Backend Gateway API**: FastAPI (Python 3.12+) + SQLite (`backend/`)
- **Frontend Dashboard**: React 19 + TypeScript + Vite + Tailwind CSS v4 + Recharts (`frontend/`)
- **Supported Programming Languages (Request Detection & Token Analytics)**: **13 languages**

> **Why the backend code is Python**: The HTTP gateway service itself is implemented in FastAPI/Python and the dashboard UI is implemented in TypeScript/React. However, TOKENFUSE **detects, meters, filters, and groups AI traffic across all 13 programming languages below** regardless of the client application's language.

---

## Supported Programming Languages (13)

| Language | Canonical ID | Accepted Aliases | File Extensions | Detection Methods |
| --- | --- | --- | --- | --- |
| Python | `python` | `py`, `python3`, `py3` | `.py` | Explicit hint, code fence, syntax heuristic |
| JavaScript | `javascript` | `js`, `mjs`, `cjs`, `jsx`, `node`, `ecmascript` | `.js`, `.mjs`, `.cjs`, `.jsx` | Explicit hint, code fence, syntax heuristic |
| TypeScript | `typescript` | `ts`, `mts`, `cts`, `tsx` | `.ts`, `.mts`, `.cts`, `.tsx` | Explicit hint, code fence, syntax heuristic |
| Java | `java` | — | `.java` | Explicit hint, code fence, syntax heuristic |
| C | `c` | `h` | `.c`, `.h` | Explicit hint, code fence, syntax heuristic |
| C++ | `cpp` | `c++`, `cxx`, `cc`, `hpp`, `hxx` | `.cpp`, `.cxx`, `.cc`, `.hpp` | Explicit hint, code fence, syntax heuristic |
| C# | `csharp` | `c#`, `cs`, `dotnet` | `.cs` | Explicit hint, code fence, syntax heuristic |
| Go | `go` | `golang` | `.go` | Explicit hint, code fence, syntax heuristic |
| Rust | `rust` | `rs` | `.rs` | Explicit hint, code fence, syntax heuristic |
| PHP | `php` | — | `.php` | Explicit hint, code fence, syntax heuristic |
| Ruby | `ruby` | `rb` | `.rb` | Explicit hint, code fence, syntax heuristic |
| Kotlin | `kotlin` | `kt`, `kts` | `.kt`, `.kts` | Explicit hint, code fence, syntax heuristic |
| Swift | `swift` | — | `.swift` | Explicit hint, code fence, syntax heuristic |

Plain prose or unsupported languages honestly resolve to `unknown` (`Unspecified / Prose`) — TOKENFUSE never stores prompt text or code snippets.

---

## Key Features

- **Multi-Language Gateway Metadata**: Optional `language` field on `POST /api/v1/chat` with automatic detection from fenced code blocks and syntax heuristics.
- **Model Discovery**: `GET /api/v1/models` exposes configured models and availability without leaking credentials.
- **Token & Cost Analytics**: Input/output/total tokens, daily/monthly aggregates, configurable USD/1M-token pricing estimates (`simulated` vs `estimated`), and language-grouped breakdowns.
- **Agent Loop Detection**: Structural repetition & failure-loop detection persisted in SQLite (`GET /api/v1/loops`, `POST /api/v1/loops/config`).
- **Runtime Protection**: Active request-rate, per-request token-cap, budget-limit, spike-detection, and circuit-breaker enforcement (`GET /api/v1/protection`).
- **Persistent Budget Management**: Global, agent, task, and request token limits persisted across restarts (`GET /api/v1/budget`, `POST /api/v1/budget/config`).
- **System Alerts**: Deduplicated SQLite alert store with severity/read/acknowledge tracking (`GET /api/v1/alerts`).
- **Before vs After Comparison**: Reports real recorded optimization runs (`GET /api/v1/comparison`), plus clearly labeled demo/manual calculator views in the UI.

---

## Quick Start

### Backend
```bash
cd backend
python -m venv .venv
.venv/Scripts/activate   # Windows (or source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

### Frontend
```bash
cd frontend
npm install
npm run dev
```

Dashboard: `http://127.0.0.1:5173`

### Tests
```bash
# Backend
cd backend && DB_PATH=:memory: pytest -q

# Frontend
cd frontend && npm run typecheck && npm run build
```

See [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) for the complete REST API contract and [docs/DEPLOYMENT_AND_SECURITY.md](docs/DEPLOYMENT_AND_SECURITY.md) for the non-AWS production deployment, authentication (`AUTH_MODE=local`), PostgreSQL, security, testing, and rollback guide.
