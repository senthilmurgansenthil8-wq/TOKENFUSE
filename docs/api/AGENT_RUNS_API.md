# Autonomous Agent API — Integration & Handover Guide

Scope: the in-process Autonomous AI Agent (`backend/app/agent/`) exposed over HTTP as
`POST /api/v1/agent/runs`. LLM steps use the existing TOKENFUSE gateway with the
**mock provider only (`mock-v1`)** — there is no real vendor LLM integration and no
measured token/cost figures in this contract (usage remains the mock provider's
estimates, visible via `/api/v1/usage` and `/api/v1/budget`, not in this response).

## 1. Endpoint

```text
POST /api/v1/agent/runs
Content-Type: application/json
```

Synchronous: the response is returned only when the run finishes (the endpoint runs
the synchronous agent in FastAPI's threadpool). There is no streaming/SSE and no
mid-run progress events — render a loading state, then render the final result.
A run that completes, fails steps, or is stopped by backend protection
(TRIP / RECOVER-exhausted / max-steps) returns **HTTP 200** with the outcome in the
body (`status`/`reason`). Execution outcomes are data, not HTTP errors.

### Request (`AgentRunRequest`, `backend/app/models.py`, strict: unknown fields rejected)

| Field | Type | Required | Rules / default |
|---|---|---|---|
| `task` | string | yes | 1–32768 chars, not blank. Split into subtasks by lines, `;`, or ` then `; bullets/`1.` numbering stripped. A leading `<tool>:` registered-tool prefix routes that step to the tool; any other prefix/colons stay plain text. |
| `agent_id` | string \| null | no | ≤64 chars, no whitespace. Default `agent-1`. Scopes loop detection + budget accounting. |
| `task_id` | string \| null | no | ≤64 chars, no whitespace. Default generated `task-<random>`. |
| `model` | string | no | Default `mock-v1`, 1–64 chars. Only `mock-v1` exists; an unknown model fails LLM steps (structured `failed` run, bounded retries), it is not a 4xx. |
| `max_tokens` | int | no | Default 256, range 1–4096 (per LLM step, mirrors chat). |
| `max_steps` | int \| null | no | 1–100. Default 10 (agent config). |
| `max_retries` | int \| null | no | 0–10 retries after the first attempt. Default 2. |
| `default_tool` | string \| null | no | Single tool name (no whitespace) applied to steps without a prefix; omit for LLM steps. Unknown names fail those steps structurally. |

There is deliberately **no `signals`/`loop_result` field**: loop detection is computed
server-side from the live execution context and caller-supplied loop signals are
rejected (422, strict model). Extra/unknown JSON fields are rejected (422).

Registered tools shipped today (deterministic mocks): `echo`, `upper`,
`always_fail`, `flaky`. `llm:` as a prefix explicitly forces an LLM step.

Example request:

```json
{
  "task": "echo: hello\nupper: abc\nExplain TOKENFUSE routing",
  "agent_id": "demo-agent",
  "task_id": "demo-task",
  "model": "mock-v1",
  "max_tokens": 256,
  "max_steps": 10,
  "max_retries": 2
}
```

### Response (`AgentRunResponse`) — HTTP 200

Top-level: `agent_id`, `task_id`, `status` (`completed`\|`failed`\|`stopped`),
`progress` (0.0–1.0, completed subtasks / total), `outputs[]` (successful step
outputs in order), `warnings[]` (human-readable strings: NUDGE, THROTTLE delays,
RECOVER clears, loop warnings), `reason` (empty on success; first failure or stop
cause otherwise), `history[]`, `steps[]`, `plan{task, progress, subtasks[]}`.

- `history[]` (`AgentStepOut`, one final record per *executed* subtask):
  `subtask_id`, `description`, `tool_name` (null = LLM step), `attempts`,
  `success`, `output`, `error`, `decision` (`allow|optimize|nudge|throttle|recover|trip`
  or null for tool steps), `decision_source` (`gateway_blocked` | `derived_from_signals`
  | null), `attempt_errors[]` (every failed attempt, including intermediate retries).
- `steps[]` / `plan.subtasks[]` (`AgentSubTaskOut`, plan state at end of run):
  `id`, `description`, `tool_name`, `status` (`pending|running|completed|failed` —
  `running` never persists in a returned response), `attempts`, `result`, `error`.
  Steps never executed (e.g. after a stop) remain `pending` with `attempts: 0`.

Successful response (actual output, trimmed `plan` repetition):

```json
{
  "agent_id": "demo-agent",
  "task_id": "demo-task",
  "status": "completed",
  "progress": 1.0,
  "outputs": ["hello"],
  "warnings": [],
  "reason": "",
  "history": [
    {"subtask_id": "step-1", "description": "hello", "tool_name": "echo",
     "attempts": 1, "success": true, "output": "hello", "error": null,
     "decision": null, "decision_source": null, "attempt_errors": []}
  ],
  "steps": [
    {"id": "step-1", "description": "hello", "tool_name": "echo",
     "status": "completed", "attempts": 1, "result": "hello", "error": null}
  ],
  "plan": {"task": "echo: hello", "progress": 1.0, "subtasks": ["…same as steps…"]}
}
```

Stopped response excerpt (actual shape; `max_steps=1` on a 3-step task):

```json
{
  "status_code": 200,
  "body": {
    "status": "stopped",
    "progress": 0.3333333333333333,
    "outputs": ["a"],
    "reason": "max_steps_exceeded: stopped after 1 steps (max_steps=1)",
    "history": ["…1 executed step…"],
    "steps": [
      {"id": "step-1", "status": "completed", "attempts": 1, "result": "a"},
      {"id": "step-2", "status": "pending", "attempts": 0, "result": null},
      {"id": "step-3", "status": "pending", "attempts": 0, "result": null}
    ]
  }
}
```

### Status codes & errors

| Code | Meaning |
|---|---|
| 200 | Run executed. Inspect `status`/`reason` — `failed`/`stopped` are still 200. |
| 422 | Request validation failed (missing/blank `task`, out-of-range limits, unknown fields incl. `signals`). Body is FastAPI's `detail` array (`loc`/`msg`/`type`) — render per-field messages. |
| 500 | Unexpected server error. Body is the app catch-all `{"detail": "An internal error occurred. Check server logs."}` — show a generic message, do not expect fields. |

Runtime `status` values: `completed` = every subtask completed; `failed` = run
finished with ≥1 failed subtask (`reason` = first failure); `stopped` = backend
intervention (TRIP / RECOVER exhausted at the gate / loop ABORT) or `max_steps`
halted the run with steps left `pending`.

## 2. Frontend guide

1. Base URL: configure the backend origin in frontend env; CORS on the backend
   allows `localhost:3000`/`5173` by default (`CORS_ORIGINS` server-side).
2. Call: `fetch(`${API_BASE}/api/v1/agent/runs`, {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({task, agent_id, task_id, ...})})`.
   Generate a stable `task_id` per user task if you want budget/loop scoping continuity.
3. While pending: show a spinner — progress is only available in the final response.
4. Progress: render `progress` as a bar after completion; per-step state from `steps[]`.
5. History: render `history[]` as the execution log — description, tool/LLM badge
   (`tool_name`), attempts, success/failure, expandable `attempt_errors[]`.
6. Warnings: list `warnings[]` as notices (NUDGE = "approaching limits", THROTTLE =
   "delayed before retry", RECOVER = "loop history cleared", loop_* = detector notes).
7. Decisions: `decision_source: "gateway_blocked"` is authoritative (backend stopped
   that call); `"derived_from_signals"` is advisory (computed from request signals on
   a successful call — display neutrally, e.g. "allow (estimated)"). Null = tool step.
8. Errors: 422 → show field errors from `detail[].loc/msg`; 500 → generic failure
   message + retry button; 200 with `status:"stopped"` → show `reason` prominently
   and mark remaining steps pending.

## 3. Backend integration notes

Call chain: `routers/agent.py:run_agent` → `AutonomousAgent.run`
(`app/agent/autonomous_agent.py:161`) → `TaskPlanner.plan` →
per-subtask pre-step gate (`_pre_step_gate:415`, backend `decide()` on live signals)
→ tool steps via `ToolRegistry.dispatch` (`tool_registry.py:72`, outcomes recorded on
the backend context) or LLM steps via `AgentGatewayAdapter.execute_llm_with_effect`
(`gateway_adapter.py:190`) → `AgentExecutionAdapter.execute`
(`app/engines/agent_session.py:279`) → gateway `dispatch()` (`app/gateway/__init__.py:135`).

- Identity: `(agent_id, task_id)` key the in-process `AgentExecutionContext`
  registry (`agent_session.py:create_context` returns the existing context for repeat
  IDs — loop/budget history intentionally carries over) and the Budget Guardian scopes.
- Loop detection: per-context backend `LoopDetector`; detected live loops override
  any caller signal (the API accepts none); checked pre-step, between retries, and
  post-step. Productive repetition is exempt via advancing `task_progress` recorded
  on successful actions.
- Decisions: ALLOW/OPTIMIZE proceed; NUDGE proceeds with warning; THROTTLE blocks at
  the gateway, agent sleeps the backend `throttle_delay_seconds` (injected sleeper;
  HTTP uses real sleep, default 1.0s) and retries bounded; RECOVER applies
  `clear_loop_history` (detector reset, audit history kept) and retries bounded;
  TRIP stops the run immediately. No protection engine is duplicated in `app/agent`.
- Budgets: enforced inside `dispatch()` (predict/reserve/commit) under agent/task
  scopes; inspect via `GET /api/v1/budget`. The agent response carries no usage totals.
- Module inventory: `config.py` (AgentConfig bounds), `runtime_decisions.py`
  (RuntimeEffect mapping, decision_source), `tool_registry.py` (explicit tools +
  mocks), `task_planner.py` (deterministic splitting/statuses), `gateway_adapter.py`
  (signals merge, per-call effects, context mgmt), `autonomous_agent.py` (orchestration,
  gate, retries, history), `__init__.py` (exports); plus `app/routers/agent.py`,
  agent models in `app/models.py`, and signal/progress/clear support in
  `app/engines/agent_session.py`.

## 4. Limitations & merge notes

Mock provider only; no auth; synchronous single-response runs (no streaming);
in-memory contexts (no persistence/eviction — long-running processes accumulate
contexts); successful-call decisions are derived, not gateway-confirmed; tool
execution itself is local (only outcomes/decisions are backend-gated).
Merge as one logical PR (agent package + `agent_session` + router/models/main +
tests + this doc); no migrations or env changes required; rollback = revert that PR
(existing chat/usage/budget/health endpoints are untouched). Review first:
`app/main.py` diff (registration), `app/models.py` agent section, `app/routers/agent.py`.
