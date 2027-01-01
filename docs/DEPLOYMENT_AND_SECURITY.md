# TOKENFUSE – Deployment, Security & Operations Guide (No-AWS Architecture)

This document consolidates deployment, authentication, database, AI provider, security, testing, rollback, and known-limitation guidance for TOKENFUSE using **zero-cost / non-AWS infrastructure** (GitHub Pages + Render + PostgreSQL).

---

## 1. Architecture Overview (No-AWS)

- **Frontend**: React 19 + TypeScript + Vite (`frontend/`), deployed to **GitHub Pages** (`/TOKENFUSE/` base path, `404.html` SPA fallback).
- **Backend**: FastAPI (`backend/app/main.py`), deployed to **Render** (`render.yaml`).
- **Authentication**:
  - `AUTH_MODE=local` (recommended non-AWS production mode): Application-managed registration/login (`POST /api/v1/auth/register`, `POST /api/v1/auth/login`) using `PBKDF2-HMAC-SHA256` (210,000 iterations, random 16-byte salt) and signed HS256 access tokens (`AUTH_SECRET`).
  - `AUTH_MODE=dev` / `AUTH_MODE=none`: Local development/testing only — **strictly forbidden** when `ENVIRONMENT=production`.
  - `AUTH_MODE=cognito`: Optional legacy OAuth 2.0 / PKCE integration (not required; AWS is not integrated).
- **Database**:
  - `DATABASE_URL` set → PostgreSQL (`PostgresLedgerDB` with automatic `?sslmode=require` on non-localhost hosts).
  - `DATABASE_URL` empty → SQLite (`LedgerDB`, local dev/test only).
  - **Fail-closed in production**: `ENVIRONMENT=production` requires non-empty `DATABASE_URL` and aborts startup if PostgreSQL initialization fails.
- **AI Gateway**:
  - `mock-v1` (default when provider keys are unset; clearly labeled `is_mock: true`, `is_simulated: true`).
  - `openai` (Responses API), `anthropic` (Messages API), and `gemini` (Gemini Developer API `generateContent`) activate only when `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` are set on the backend.

---

## 2. Environment Variables Reference

| Variable | Required In Prod | Description |
| --- | --- | --- |
| `ENVIRONMENT` | Yes (`production`) | Enables strict fail-closed auth and database checks. |
| `AUTH_MODE` | Yes (`local`) | Use `local` (non-AWS) or `cognito`. `none`/`dev` fail startup in production. |
| `AUTH_SECRET` | Yes (if `AUTH_MODE=local`) | Signing secret (minimum 32 characters; never commit). |
| `AUTH_TOKEN_TTL_SECONDS` | No (`3600`) | Access token lifetime in seconds. |
| `DATABASE_URL` | Yes | PostgreSQL connection URI (non-localhost URIs automatically enforce `sslmode=require`). |
| `CORS_ORIGINS` | Yes | Comma-separated exact origins (wildcards `*` are dropped). |
| `OPENAI_API_KEY` | Optional | Server-side OpenAI API key. |
| `ANTHROPIC_API_KEY` | Optional | Server-side Anthropic API key. |
| `GEMINI_API_KEY` | Optional | Server-side Google Gemini API key (sent via `x-goog-api-key` header only). |
| `GEMINI_MODEL` | Optional | Default Gemini model ID for `gemini-default` (defaults to `gemini-3.5-flash-lite`). |
| `GEMINI_BASE_URL` | Optional | Gemini REST base URL (defaults to `https://generativelanguage.googleapis.com/v1beta`). |

---

## 3. Security Controls & Known Limitations

- **Access Control & Isolation**: All protected endpoints enforce `require_authenticated_user` and `assert_resource_owner`; `user_id` is derived strictly from verified token claims (`sub`), never from request bodies.
- **Brute-Force & Abuse Protection**: `PublicApiProtectionMiddleware` enforces request body size limits (`1 MiB`), security headers (`nosniff`, `DENY`, `no-store` on `/api/v1/auth/*`), per-IP rate limits, and per-username failed-login lockouts (`HTTP 429` after 5 failures / 5 min).
- **Token Storage**: Frontend keeps access tokens strictly in memory (`setSessionApiToken`), never in `localStorage`.
- **Known Limitations (Zero-Cost Mode)**:
  - No email verification or self-service password recovery (requires an external SMTP/email service).
  - Rate limiting is process-local in-memory (single Render instance).
  - Render Free tier spins down on inactivity; Render Free PostgreSQL expires after 30 days unless using an external/college-hosted PostgreSQL database.

---

## 4. Testing Guide

```bash
# Backend full suite
cd backend && DB_PATH=:memory: pytest -q

# Frontend typecheck, production build, and Vitest
cd frontend
VITE_BASE_PATH=/TOKENFUSE/ VITE_API_BASE_URL=https://tokenfuse-zign.onrender.com VITE_USE_MOCK_DATA=false npm run typecheck
npm run build
npx vitest run
```

---

## 5. Deployment & Rollback

1. **Pre-deploy**: Set `DATABASE_URL`, `AUTH_MODE=local`, `AUTH_SECRET` (>= 32 chars), and `CORS_ORIGINS` in the Render Dashboard *before* setting `ENVIRONMENT=production`.
2. **Verify**: Check `GET /health` (`status: ok`), `GET /api/v1/auth/config` (`auth_mode: local`, `auth_required: true`), and confirm unauthenticated `GET /api/v1/usage` returns `401`.
3. **Rollback**:
   - **Frontend**: Re-run GitHub Actions `deploy-pages.yml` on the previous known-good commit on `main`.
   - **Backend**: Use Render Dashboard → **Events / Deploys** → **Rollback to previous deploy**, and revert any newly added env vars if needed.

---

## 6. Production Readiness Checklist

- [ ] `ENVIRONMENT=production` set on Render
- [ ] `AUTH_MODE=local` and `AUTH_SECRET` (>= 32 chars) set on Render
- [ ] `DATABASE_URL` pointing to persistent PostgreSQL (verified across restart)
- [ ] `GET /api/v1/usage` returns `401` without a token
- [ ] Registration, login, and cross-user isolation verified on live Render
- [ ] `CORS_ORIGINS` restricted to `https://senthilmurgansenthil8-wq.github.io`
