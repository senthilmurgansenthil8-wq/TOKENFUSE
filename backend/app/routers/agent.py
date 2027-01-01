"""
POST /api/v1/agent/runs – autonomous agent execution endpoint (Phase 6).

Responsibilities
----------------
1. Accept and validate an AgentRunRequest via Pydantic.
2. Invoke the existing in-process AutonomousAgent (app/agent/) with an
   AgentConfig built from the request over the agent defaults.
3. Return the structured AgentRunResponse (plan, per-step history,
   outputs, warnings, reason).  Internal Python objects (TaskPlan,
   SubTask, RuntimeEffect) are mapped to plain response models here —
   never exposed directly.

Protection is not duplicated here: LLM steps route through the
existing gateway dispatch (budgets, circuit breaker, interventions,
context optimization, usage tracking), loop detection runs on the
backend execution context, and runtime decisions come from the
backend decision engine.  No caller-supplied signals are accepted —
loop results are computed server-side from live context.

Dependency shape: a single module-level AgentGatewayAdapter is shared
across requests (its underlying dispatch is the gateway's, with the
process-wide circuit-breaker/budget-guardian singletons), so
(agent_id, task_id) execution contexts persist across calls exactly
as the in-process adapter defines.  A fresh AutonomousAgent is built
per request to honour per-request model/limits; the tool registry
defaults to the deterministic mock set unless replaced.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from app.agent.autonomous_agent import (
    AgentRunResult,
    AgentStepRecord,
    AutonomousAgent,
)
from app.agent.config import AgentConfig
from app.agent.gateway_adapter import AgentGatewayAdapter
from app.agent.task_planner import SubTask
from app.gateway import tracker as _tracker
from app.logging_config import get_logger
from app.models import (
    AgentPlanOut,
    AgentRunRequest,
    AgentRunResponse,
    AgentStepOut,
    AgentSubTaskOut,
)
from app.security.auth import AuthenticatedUser, require_authenticated_user

router = APIRouter()
logger = get_logger(__name__)

# Shared gateway-facing adapter for all agent runs in this process.
# Tests may replace this module attribute with a stub-backed adapter;
# the endpoint reads it at call time.
_gateway_adapter = AgentGatewayAdapter()


def _enum_value(value) -> Optional[str]:
    return value.value if value is not None else None


def _step_out(record: AgentStepRecord) -> AgentStepOut:
    return AgentStepOut(
        subtask_id=record.subtask_id,
        description=record.description,
        tool_name=record.tool_name,
        attempts=record.attempts,
        success=record.success,
        output=record.output,
        error=record.error,
        decision=_enum_value(record.decision),
        decision_source=record.decision_source,
        attempt_errors=list(record.attempt_errors),
    )


def _subtask_out(subtask: SubTask) -> AgentSubTaskOut:
    return AgentSubTaskOut(
        id=subtask.id,
        description=subtask.description,
        tool_name=subtask.tool_name,
        status=_enum_value(subtask.status) or subtask.status.value,
        attempts=subtask.attempts,
        result=subtask.result,
        error=subtask.error,
    )


def _to_response(result: AgentRunResult) -> AgentRunResponse:
    steps = [_subtask_out(s) for s in result.plan.subtasks]
    return AgentRunResponse(
        agent_id=result.agent_id,
        task_id=result.task_id,
        status=_enum_value(result.status) or str(result.status),
        progress=result.progress,
        outputs=list(result.outputs),
        warnings=list(result.warnings),
        reason=result.reason,
        history=[_step_out(h) for h in result.history],
        steps=steps,
        plan=AgentPlanOut(
            task=result.plan.task,
            progress=result.plan.progress,
            subtasks=steps,
        ),
    )


def _build_config(request: AgentRunRequest) -> AgentConfig:
    """AgentConfig from request overrides over existing defaults."""
    kwargs = {}
    if request.agent_id is not None:
        kwargs["agent_id"] = request.agent_id
    kwargs["model"] = request.model
    kwargs["max_tokens"] = request.max_tokens
    if request.max_steps is not None:
        kwargs["max_steps"] = request.max_steps
    if request.max_retries is not None:
        kwargs["max_retries"] = request.max_retries
    return AgentConfig(**kwargs)


@router.post(
    "/agent/runs",
    response_model=AgentRunResponse,
    summary="Plan and execute an autonomous agent task.",
    response_description="Structured result of the agent run.",
)
def run_agent(
    request: AgentRunRequest,
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> AgentRunResponse:
    """
    Execute *task* through the autonomous agent.

    Synchronous endpoint (FastAPI runs it in a threadpool): the agent
    and gateway are synchronous.  LLM steps reuse the full gateway
    protection path; tool steps execute registered tools with backend
    loop gating.  A run that is stopped by the backend (TRIP/max
    steps) or fails steps still returns 200 with
    ``status != "completed"`` and the reason in the body — execution
    outcomes are data, not HTTP errors.  Only malformed requests
    (422, via Pydantic) or unexpected value errors become HTTP errors.
    """
    config = _build_config(request)
    scoped_agent_id = (
        f"user:{user.user_id}"
        if (user is not None and not user.is_admin)
        else request.agent_id
    )
    agent = AutonomousAgent(
        config=config,
        gateway_adapter=_gateway_adapter,
    )
    logger.info(
        "agent_run_start agent_id=%s task_id=%s model=%s max_steps=%s "
        "max_retries=%s task_chars=%d",
        scoped_agent_id or config.agent_id,
        request.task_id or "<generated>",
        request.model,
        config.max_steps,
        config.max_retries,
        len(request.task),
    )
    try:
        result = agent.run(
            request.task,
            agent_id=scoped_agent_id,
            task_id=request.task_id,
            default_tool=request.default_tool,
        )
    except ValueError as exc:
        # Pydantic validation normally catches blank tasks first; this
        # guards any residual agent-side validation without leaking
        # a 500 for a client error.
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    logger.info(
        "agent_run_done agent_id=%s task_id=%s status=%s progress=%.3f "
        "history_steps=%d warnings=%d",
        result.agent_id,
        result.task_id,
        result.status.value,
        result.progress,
        len(result.history),
        len(result.warnings),
    )
    response = _to_response(result)
    ledger = _tracker.store._ledger
    if ledger is not None and hasattr(ledger, "save_agent_run"):
        try:
            ledger.save_agent_run(
                {
                    "run_id": str(uuid.uuid4()),
                    "agent_id": response.agent_id,
                    "task_id": response.task_id,
                    "user_id": user.user_id if user is not None else None,
                    "model": config.model,
                    "status": response.status,
                    "progress": response.progress,
                    "task_summary": request.task[:120],
                    "result": response.model_dump(),
                    "created_at": datetime.now(tz=timezone.utc).isoformat(),
                }
            )
        except Exception:
            logger.warning("agent_run_persist_failed task_id=%s", response.task_id)
    return response


@router.get(
    "/agent/runs",
    summary="List persisted autonomous agent runs (scoped to authenticated user).",
    tags=["Agent"],
)
def list_agent_runs(
    limit: int = Query(default=50, ge=1, le=200),
    user: Optional[AuthenticatedUser] = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    ledger = _tracker.store._ledger
    if ledger is None or not hasattr(ledger, "list_agent_runs"):
        return {"total": 0, "runs": []}
    uid = user.user_id if (user is not None and not user.is_admin) else None
    runs = ledger.list_agent_runs(user_id=uid, limit=limit)
    if user is not None and not user.is_admin:
        runs = [r for r in runs if r.get("user_id") == user.user_id]
    return {"total": len(runs), "runs": runs}
