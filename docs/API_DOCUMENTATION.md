# TOKENFUSE API Documentation

Base URL (local development): `http://127.0.0.1:8000`

Interactive Swagger UI: `/docs` | ReDoc: `/redoc`

All endpoints accept and return JSON. Request models enforce `extra: "forbid"`. No prompt text, code snippets, or API credentials are persisted or returned by analytics endpoints.

---

## Health & Discovery

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service liveness (`status`, `version`, `environment`). |
| `GET` | `/api/v1/models` | Configured models from the gateway provider registry with availability and pricing metadata. |
| `GET` | `/api/v1/languages` | All 13 supported programming languages with aliases, file extensions, detection methods, and live usage counts. |
| `POST` | `/api/v1/languages/detect` | Stateless language detection (`text`, optional `language_hint`). Never persists input text. |

---

## Chat Gateway (Multi-Language Metadata)

### `POST /api/v1/chat`

Routes a chat request through the TOKENFUSE gateway with runtime protection, budget reservation, loop observation, and automatic language detection.

**Request Body**
```json
{
  "model": "mock-v1",
  "messages": [
    { "role": "user", "content": "```typescript\nconst count: number = 1;\n```" }
  ],
  "max_tokens": 256,
  "language": "typescript"
}
```
- `language` *(optional)*: Normalized canonical id or alias (`python`, `py`, `javascript`, `js`, `typescript`, `ts`, `java`, `c`, `cpp`, `c++`, `csharp`, `c#`, `go`, `golang`, `rust`, `rs`, `php`, `ruby`, `rb`, `kotlin`, `kt`, `swift`). Invalid values return `422 Unprocessable Entity`. When omitted, TOKENFUSE auto-detects from fenced code blocks and syntax heuristics, falling back to `"unknown"`.

**Response Body**
```json
{
  "request_id": "uuid",
  "model": "mock-v1",
  "message": { "role": "assistant", "content": "..." },
  "estimated_usage": {
    "prompt_tokens": 5,
    "completion_tokens": 27,
    "total_tokens": 32
  },
  "provider": "mock-provider",
  "language": "typescript"
}
```

### Multi-Language Detection Example (`curl`, language-agnostic HTTP)

```bash
curl -X POST http://127.0.0.1:8000/api/v1/languages/detect \
  -H "Content-Type: application/json" \
  -d '{"text": "package main\nfunc main() { fmt.Println(\"hello\") }"}'
```

---

## Analytics & Cost Management

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/usage` | Paginated usage records. Supports `?provider=`, `?model=`, `?status=`, **`?language=`**. |
| `GET` | `/api/v1/usage/summary` | Aggregate request/token totals and cost summary. Supports `?provider=`, `?model=`, `?status=`, **`?language=`**. |
| `GET` | `/api/v1/usage/providers` | Usage grouped by `(provider, model)`. |
| `GET` | `/api/v1/analytics/tokens` | Daily, monthly, provider-wise, and model-wise token breakdowns. |
| `GET` | `/api/v1/analytics/languages` | Request and token usage grouped by programming language (with `share_pct`). |
| `GET` | `/api/v1/analytics/costs` | Calculated `Decimal` cost estimates (`simulated` vs `estimated`), daily/monthly/provider/model. |
| `GET` | `/api/v1/analytics/pricing` | List configured per-1M-token pricing entries. |
| `POST` | `/api/v1/analytics/pricing` | Persist configurable model pricing (`model`, `provider`, `input_per_million_usd`, `output_per_million_usd`, `label`). |

---

## Budget, Loops, Protection, Alerts & Comparison

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/budget` | Token Budget Guardian status (`global`, `tasks`, `agents`, `request_token_limit`). |
| `POST` | `/api/v1/budget/config` | Persist token limits without resetting consumed totals. |
| `GET` | `/api/v1/budget/history` | Historical config updates, warnings, and blocked requests. |
| `GET` | `/api/v1/loops` | Detected confirmed loops and suspected repeated patterns. |
| `POST` | `/api/v1/loops/config` | Persist loop detection thresholds (`threshold`, `window_seconds`, `failure_threshold`). |
| `POST` | `/api/v1/loops/{event_id}/status` | Update triage status (`active`, `investigating`, `resolved`). |
| `POST` | `/api/v1/loops/analyze` | Submit a structural action event for loop analysis. |
| `GET` | `/api/v1/protection` | Live verified runtime protection status, policies, and enforcement events. |
| `POST` | `/api/v1/protection/config` | Update and enforce runtime protection policies. |
| `POST` | `/api/v1/protection/reset-breaker` | Reset the provider circuit breaker to `CLOSED`. |
| `GET` | `/api/v1/alerts` | Persisted deduplicated alerts (`?severity=`, `?category=`, `?unread_only=`). |
| `POST` | `/api/v1/alerts/mark-all-read` | Mark all unread alerts as read. |
| `POST` | `/api/v1/alerts/{alert_id}` | Update `read` / `acknowledged` flags on an alert. |
| `GET` | `/api/v1/comparison` | Real recorded optimization runs (`has_real_data: false` when none recorded). |
