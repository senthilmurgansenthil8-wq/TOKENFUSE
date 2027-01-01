"""
In-process autonomous agent built on the TOKENFUSE backend (Phase 2).

Responsibilities (agent-owned): task planning, tool/LLM step execution,
bounded retries, progress reporting, applying backend interventions.
Everything protective stays in the backend: budgets, circuit breaking,
loop detection and context optimization run inside the gateway/dispatch
path; this module never bypasses an intervention and never retries
indefinitely.

Decision handling
-----------------
* ALLOW / OPTIMIZE  -> proceed.
* NUDGE             -> proceed, warning recorded in the run result
                       (deliberately distinct from THROTTLE).
* THROTTLE          -> blocked by the gateway; sleep the backend's
                       ``throttle_delay_seconds`` via the injected
                       sleeper (tests pass a fake — no real delays),
                       then retry, bounded by ``max_retries``.
* RECOVER           -> apply the backend recovery action
                       (clear_loop_history) and retry, bounded by
                       max_retries; stop only when exhausted/still blocked.
* TRIP              -> blocked; stop the run immediately, mark the
                       current subtask failed, leave the rest pending.
                       A pre-step gate also stops TRIP/ABORT before any
                       subtask (tool or LLM) executes (Phase 4).
* Other errors      -> bounded retry per subtask; never converted to
                       ALLOW.  Exhausted retries fail that subtask and
                       the run continues with the next one, unless loop
                       detection escalates to a stop (see below).

Loop detection is consulted after every subtask (via the context's
backend LoopDetector).  ABORT/ESCALATE results stop the run; BACKOFF
and WARN only record warnings.

LLM steps route through the gateway's registered provider map (``mock-v1`` by
default, plus any configured Ollama, OpenAI, Anthropic, or Google Gemini models).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional

from app.agent.config import AgentConfig
from app.agent.gateway_adapter import AgentGatewayAdapter
from app.agent.runtime_decisions import effect_from_exception, effect_from_loop_result
from app.agent.task_planner import SubTask, TaskPlan, TaskPlanner
from app.agent.tool_registry import ToolRegistry
from app.engines.agent_session import AgentExecutionContext
from app.engines.decision import Decision, DecisionInput
from app.engines.loop_detector import Outcome
from app.models import Message, Role


class AgentRunStatus(str, Enum):
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True)
class AgentStepRecord:
    """History entry for one executed subtask."""

    subtask_id: str
    description: str
    tool_name: Optional[str]
    attempts: int
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    decision: Optional[Decision] = None
    # Phase 4: gateway_blocked vs derived_from_signals (Fix 4), and the
    # individual failed-attempt errors incl. intermediate retries (Fix 5).
    decision_source: Optional[str] = None
    attempt_errors: List[str] = field(default_factory=list)


@dataclass
class AgentRunResult:
    """Structured final result of one agent run."""

    task: str
    agent_id: str
    task_id: str
    status: AgentRunStatus
    plan: TaskPlan
    history: List[AgentStepRecord] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    outputs: List[str] = field(default_factory=list)
    reason: str = ""

    @property
    def progress(self) -> float:
        return self.plan.progress

    @property
    def completed(self) -> bool:
        return self.status == AgentRunStatus.COMPLETED


@dataclass
class _StepOutcome:
    success: bool
    output: Optional[str] = None
    error: Optional[str] = None
    decision: Optional[Decision] = None
    blocked_stop: bool = False
    note: Optional[str] = None
    decision_source: Optional[str] = None
    attempt_errors: List[str] = field(default_factory=list)


class AutonomousAgent:
    """Plans and executes a user task through tools and the gateway."""

    def __init__(
        self,
        config: Optional[AgentConfig] = None,
        *,
        gateway_adapter: Optional[AgentGatewayAdapter] = None,
        tool_registry: Optional[ToolRegistry] = None,
        planner: Optional[TaskPlanner] = None,
        sleeper: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._config = config or AgentConfig()
        self._gateway = gateway_adapter or AgentGatewayAdapter()
        self._tools = tool_registry or ToolRegistry.with_mock_tools()
        # Default planner recognises only currently-registered tool
        # prefixes (Phase 4, Fix 6); the callable keeps this live if
        # tools are registered after construction.
        if planner is None:
            planner = TaskPlanner(known_tools=lambda: self._tools.names())
        self._planner = planner
        self._sleeper = sleeper if sleeper is not None else time.sleep

    # ------------------------------------------------------------------
    # Read-only accessors (useful for tests / callers)
    # ------------------------------------------------------------------

    @property
    def config(self) -> AgentConfig:
        return self._config

    @property
    def gateway(self) -> AgentGatewayAdapter:
        return self._gateway

    @property
    def tools(self) -> ToolRegistry:
        return self._tools

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        task,
        *,
        agent_id: Optional[str] = None,
        task_id: Optional[str] = None,
        default_tool: Optional[str] = None,
        signals: Optional[DecisionInput] = None,
    ) -> AgentRunResult:
        """
        Plan and execute *task* (string or list of step strings).

        ``agent_id``/``task_id`` scope the backend execution context
        (loop detection, budget accounting); a fresh task_id is generated
        when omitted.  ``signals`` are forwarded to the gateway on every
        LLM step (the live loop result is merged in by the gateway
        adapter).  Raises ValueError for an empty task.
        """
        config = self._config
        resolved_agent_id = agent_id or config.agent_id
        resolved_task_id = task_id or f"task-{uuid.uuid4().hex[:8]}"
        plan = self._planner.plan(task, default_tool=default_tool)
        context = self._gateway.create_context(
            agent_id=resolved_agent_id, task_id=resolved_task_id
        )

        result = AgentRunResult(
            task=plan.task,
            agent_id=resolved_agent_id,
            task_id=resolved_task_id,
            status=AgentRunStatus.FAILED,
            plan=plan,
        )

        steps_done = 0
        while True:
            subtask = plan.next_pending()
            if subtask is None:
                break
            if steps_done >= config.max_steps:
                result.status = AgentRunStatus.STOPPED
                result.reason = (
                    f"max_steps_exceeded: stopped after {steps_done} steps "
                    f"(max_steps={config.max_steps})"
                )
                break
            steps_done += 1

            # Pre-step gate (Phase 4, Fix 3B): relevant backend decision
            # is evaluated before *any* subtask executes.  TRIP stops
            # here with zero attempts; RECOVER clears loop history and
            # re-evaluates; THROTTLE sleeps via the injected sleeper.
            try:
                gate_stop = self._pre_step_gate(subtask, context, signals, result)
            except Exception as exc:  # e.g. sleeper failure -> structured
                err = f"{type(exc).__name__}: {exc}"
                plan.mark_failed(subtask.id, err)
                result.history.append(
                    AgentStepRecord(
                        subtask_id=subtask.id,
                        description=subtask.description,
                        tool_name=subtask.tool_name,
                        attempts=0,
                        success=False,
                        error=err,
                        attempt_errors=[err],
                    )
                )
                continue
            if gate_stop is not None:
                gate_reason, gate_decision, gate_source = gate_stop
                plan.mark_failed(subtask.id, gate_reason)
                result.history.append(
                    AgentStepRecord(
                        subtask_id=subtask.id,
                        description=subtask.description,
                        tool_name=subtask.tool_name,
                        attempts=0,
                        success=False,
                        error=gate_reason,
                        decision=gate_decision,
                        decision_source=gate_source,
                    )
                )
                result.status = AgentRunStatus.STOPPED
                result.reason = gate_reason
                break

            plan.mark_running(subtask.id)
            try:
                outcome = self._execute_subtask(subtask, plan, context, signals)
            except Exception as exc:
                # Unexpected per-subtask failure (Phase 4, Fix 5):
                # structured FAILED step, never a stuck RUNNING task.
                err = f"{type(exc).__name__}: {exc}"
                outcome = _StepOutcome(
                    success=False, error=err, attempt_errors=[err]
                )

            if outcome.note:
                result.warnings.append(outcome.note)
            result.history.append(
                AgentStepRecord(
                    subtask_id=subtask.id,
                    description=subtask.description,
                    tool_name=subtask.tool_name,
                    attempts=subtask.attempts,
                    success=outcome.success,
                    output=outcome.output,
                    error=outcome.error,
                    decision=outcome.decision,
                    decision_source=outcome.decision_source,
                    attempt_errors=list(outcome.attempt_errors),
                )
            )

            if outcome.blocked_stop:
                plan.mark_failed(subtask.id, outcome.error or "blocked by backend")
                result.status = AgentRunStatus.STOPPED
                result.reason = outcome.error or "blocked by backend intervention"
                break

            if outcome.success:
                plan.mark_completed(subtask.id, outcome.output)
                if outcome.output:
                    result.outputs.append(outcome.output)
            else:
                plan.mark_failed(subtask.id, outcome.error or "step failed")

            loop_reason = self._loop_stop_reason(context, result)
            if loop_reason is not None:
                result.status = AgentRunStatus.STOPPED
                result.reason = loop_reason
                break

        self._gateway.set_progress(context, plan.progress)

        if result.status != AgentRunStatus.STOPPED:
            if plan.failed_count:
                result.status = AgentRunStatus.FAILED
                first_failed = next(
                    s for s in plan.subtasks if s.error and s.status.value == "failed"
                )
                result.reason = first_failed.error or "one or more subtasks failed"
            elif plan.progress >= 1.0:
                result.status = AgentRunStatus.COMPLETED
                result.reason = ""
            else:  # pragma: no cover - defensive; loop above always settles
                result.status = AgentRunStatus.STOPPED
                result.reason = "run ended with pending subtasks"
        return result

    def execute(self, task, **kwargs) -> AgentRunResult:
        """Alias for run()."""
        return self.run(task, **kwargs)

    # ------------------------------------------------------------------
    # Subtask execution with bounded retries
    # ------------------------------------------------------------------

    def _execute_subtask(
        self,
        subtask: SubTask,
        plan: TaskPlan,
        context: AgentExecutionContext,
        signals: Optional[DecisionInput],
    ) -> _StepOutcome:
        max_attempts = self._config.max_retries + 1
        last_error: Optional[str] = None
        last_decision: Optional[Decision] = None
        last_source: Optional[str] = None
        attempt_errors: List[str] = []
        notes: List[str] = []

        for attempt in range(1, max_attempts + 1):
            subtask.attempts = attempt

            if not subtask.is_llm_step:
                outcome = self._execute_tool_step(subtask, plan, context)
                if outcome.success:
                    outcome.attempt_errors = list(attempt_errors)
                    outcome.note = self._combine_notes(notes, outcome.note)
                    return outcome
                last_error = outcome.error
                if outcome.error:
                    attempt_errors.append(outcome.error)
            else:
                outcome = self._execute_llm_step(
                    subtask, plan, context, signals, attempt, max_attempts
                )
                if outcome.note:
                    notes.append(outcome.note)
                if outcome.success or outcome.blocked_stop:
                    if outcome.error and not outcome.success:
                        attempt_errors.append(outcome.error)
                    outcome.attempt_errors = list(attempt_errors)
                    outcome.note = self._combine_notes(notes, None)
                    return outcome
                last_error = outcome.error
                last_decision = outcome.decision
                last_source = outcome.decision_source
                if outcome.error:
                    attempt_errors.append(outcome.error)

            # Between retry attempts (Phase 4, Fix 3C): ABORT/TRIP stops
            # retrying immediately; RECOVER clears loop history and the
            # bounded retry continues.
            if attempt < max_attempts:
                stop = self._between_attempts_stop(context, notes)
                if stop is not None:
                    stop_reason, stop_decision, stop_source = stop
                    return _StepOutcome(
                        success=False,
                        error=stop_reason,
                        decision=stop_decision,
                        decision_source=stop_source,
                        blocked_stop=True,
                        note=self._combine_notes(notes, None),
                        attempt_errors=list(attempt_errors),
                    )

        return _StepOutcome(
            success=False,
            error=last_error,
            decision=last_decision,
            decision_source=last_source,
            note=self._combine_notes(notes, None),
            attempt_errors=list(attempt_errors),
        )

    @staticmethod
    def _combine_notes(notes: List[str], extra: Optional[str]) -> Optional[str]:
        parts = list(notes)
        if extra and extra not in parts:
            parts.append(extra)
        return "; ".join(parts) if parts else None

    def _between_attempts_stop(
        self, context: AgentExecutionContext, notes: List[str]
    ):
        """Loop check between retries: TRIP stops, RECOVER clears."""
        loop = self._gateway.detect_loop(context)
        if not loop.detected:
            return None
        effect = effect_from_loop_result(loop)
        if effect.decision == Decision.TRIP:
            return (f"loop_abort: {loop.reason}", Decision.TRIP, effect.decision_source)
        if effect.decision == Decision.RECOVER:
            self._gateway.clear_loop_history(context)
            notes.append(
                f"RECOVER between attempts: cleared loop history ({loop.reason})"
            )
        return None

    def _pre_step_gate(
        self,
        subtask: SubTask,
        context: AgentExecutionContext,
        signals: Optional[DecisionInput],
        result: "AgentRunResult",
    ):
        """
        Evaluate the relevant backend decision before execution.

        Returns ``(reason, decision, source)`` when the run must stop
        (zero attempts made), else None.  THROTTLE sleeps via the
        injected sleeper; RECOVER clears loop history and re-evaluates,
        stopping only if still RECOVER/TRIP (Phase 4, Fixes 2–3).
        """
        effect = self._gateway.decide_effect(context, signals=signals)
        if effect.decision == Decision.TRIP:
            return (effect.message, Decision.TRIP, effect.decision_source)
        if effect.decision == Decision.RECOVER:
            if effect.recovery_action != "clear_loop_history":
                return (effect.message, Decision.RECOVER, effect.decision_source)
            self._gateway.clear_loop_history(context)
            result.warnings.append(
                f"RECOVER on {subtask.id}: cleared loop history"
            )
            effect = self._gateway.decide_effect(context, signals=signals)
            if effect.decision in (Decision.TRIP, Decision.RECOVER):
                return (effect.message, effect.decision, effect.decision_source)
        if effect.decision == Decision.THROTTLE:
            delay = (
                effect.throttle_delay_seconds
                if effect.throttle_delay_seconds is not None
                else self._config.throttle_delay_seconds
            )
            self._sleeper(delay)
            result.warnings.append(
                f"THROTTLE on {subtask.id}: delayed {delay}s before execution"
            )
            return None
        if effect.is_nudge and not subtask.is_llm_step:
            result.warnings.append(f"NUDGE on {subtask.id}: {effect.message}")
        return None

    def _execute_tool_step(
        self, subtask: SubTask, plan: TaskPlan, context: AgentExecutionContext
    ) -> _StepOutcome:
        assert subtask.tool_name is not None
        tool_result = self._tools.dispatch(subtask.tool_name, subtask.arguments)
        if tool_result.success:
            text = tool_result.output_text
            # Empty output is a PARTIAL outcome (no meaningful progress)
            # for the loop detector, but still completes the subtask.
            outcome = Outcome.SUCCESS if text else Outcome.PARTIAL
            progress_after = (plan.completed_count + 1) / plan.total if plan.total else 0.0
            self._gateway.record_tool_outcome(
                context, subtask.tool_name, outcome, task_progress=progress_after
            )
            return _StepOutcome(success=True, output=text)
        self._gateway.record_tool_outcome(
            context,
            subtask.tool_name,
            Outcome.FAILURE,
            task_progress=plan.progress,
        )
        return _StepOutcome(success=False, error=tool_result.error)

    def _execute_llm_step(
        self,
        subtask: SubTask,
        plan: TaskPlan,
        context: AgentExecutionContext,
        signals: Optional[DecisionInput],
        attempt: int,
        max_attempts: int,
    ) -> _StepOutcome:
        messages = [Message(role=Role.user, content=subtask.description)]
        # Progress reported to the loop detector if (and only if) this
        # call succeeds: completing this subtask advances plan progress.
        # Failed attempts record no progress (adapter-side), so failures
        # cannot falsely appear productive (Phase 4, Fix 1).
        progress_after = (
            (plan.completed_count + 1) / plan.total if plan.total else None
        )
        try:
            # Per-call effect (Phase 4, Fix 4): never read shared
            # adapter-global last_effect for this call's outcome.
            response, effect = self._gateway.execute_llm_with_effect(
                context,
                messages=messages,
                model=self._config.model,
                max_tokens=self._config.max_tokens,
                signals=signals,
                task_progress=progress_after,
            )
        except Exception as exc:
            effect = effect_from_exception(exc)
            if effect.is_throttle and attempt < max_attempts:
                delay = (
                    effect.throttle_delay_seconds
                    if effect.throttle_delay_seconds is not None
                    else self._config.throttle_delay_seconds
                )
                self._sleeper(delay)
                return _StepOutcome(
                    success=False,
                    error=effect.message,
                    decision=effect.decision,
                    decision_source=effect.decision_source,
                    note=(
                        f"THROTTLE on {subtask.id}: delayed {delay}s "
                        f"before retry"
                    ),
                )
            if (
                effect.decision == Decision.RECOVER
                and effect.recovery_action == "clear_loop_history"
                and attempt < max_attempts
            ):
                # Actual RECOVER behaviour (Phase 4, Fix 2): apply the
                # backend's recovery action, then bounded retry.  The
                # audit action history is preserved; only detector
                # evidence is cleared.  TRIP is unaffected (below).
                self._gateway.clear_loop_history(context)
                return _StepOutcome(
                    success=False,
                    error=effect.message,
                    decision=effect.decision,
                    decision_source=effect.decision_source,
                    note=(
                        f"RECOVER on {subtask.id}: cleared loop history "
                        f"before retry"
                    ),
                )
            if effect.must_stop:
                return _StepOutcome(
                    success=False,
                    error=effect.message,
                    decision=effect.decision,
                    decision_source=effect.decision_source,
                    blocked_stop=True,
                )
            # THROTTLE with no retries left, or any other error: fail this
            # attempt (bounded by the caller's retry loop), never ALLOW.
            return _StepOutcome(
                success=False,
                error=effect.message,
                decision=effect.decision,
                decision_source=effect.decision_source,
            )

        note: Optional[str] = None
        if effect.is_nudge:
            note = f"NUDGE on {subtask.id}: {effect.message}"
        elif effect.decision == Decision.OPTIMIZE:
            note = f"OPTIMIZE on {subtask.id}: {effect.message}"
        return _StepOutcome(
            success=True,
            output=response.message.content,
            decision=effect.decision,
            decision_source=effect.decision_source,
            note=note,
        )

    # ------------------------------------------------------------------
    # Loop-detection stop check
    # ------------------------------------------------------------------

    def _loop_stop_reason(
        self, context: AgentExecutionContext, result: AgentRunResult
    ) -> Optional[str]:
        """Return a stop reason if backend loop detection escalates."""
        from app.engines.loop_detector import RecommendedAction

        loop = self._gateway.detect_loop(context)
        if loop.recommended_action == RecommendedAction.WARN and not loop.detected:
            result.warnings.append(f"loop_warn: {loop.reason}")
            return None
        if not loop.detected:
            return None
        effect = effect_from_loop_result(loop)
        if effect.decision == Decision.TRIP:
            return f"loop_abort: {loop.reason}"
        if effect.decision == Decision.RECOVER:
            # Recover (Phase 4, Fix 2): clear detector evidence (audit
            # history preserved) and continue; TRIP above still stops.
            self._gateway.clear_loop_history(context)
            result.warnings.append(
                f"loop_recover: cleared loop history ({loop.reason})"
            )
            return None
        if effect.decision == Decision.THROTTLE:
            # BACKOFF-level loop pressure: warn and continue with the next
            # subtask (throttling itself is enforced by the gateway on
            # LLM calls, where the injected sleeper is used).
            result.warnings.append(f"loop_backoff: {loop.reason}")
        return None
