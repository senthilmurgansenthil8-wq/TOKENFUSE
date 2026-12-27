"""
Agent Execution Adapter for the TOKENFUSE Runtime Gateway.

Purpose
-------
Provide a small, model-agnostic execution context that an autonomous
AI agent harness can drive instead of calling provider modules or the
HTTP layer directly.  The adapter is the M11 Phase 2 foundation only:

* Every LLM request is routed through the existing gateway dispatch()
  function, so budgets, circuit breaking, interventions, context
  optimization and usage tracking all apply unchanged.
* Execution carries explicit agent_id / task_id identity for future
  per-agent / per-task scoping (budget guardian scopes, loop isolation).
* Tool action outcomes are recorded through the existing ActionEvent +
  LoopDetector interfaces from the Milestone 6 loop detector.
* Task progress (0.0–1.0) and full action history live on the context.

Design constraints
------------------
* Model-agnostic: no provider imports, no model names beyond pass-through
  defaults; the adapter never resolves providers itself.
* No automatic retries or recovery — an exception from dispatch() is
  recorded as a FAILED action and re-raised verbatim.  Retry policy is
  the caller's responsibility (deliberately deferred to a later phase).
* No external dependencies, no network calls, no sleeps.
* Backward compatible: GatewayRequest construction and the dispatch()
  call signature are exactly those already used by existing callers;
  nothing in Milestones 1–10 is modified.
* Deterministic apart from request-id generation (uuid4) and event
  timestamps, mirroring existing router behaviour.

M11 Phase 2 scope
-----------------
* AgentExecutionContext — identity + progress + action history + detector.
* AgentExecutionAdapter — create/run/lookup API over dispatch().
* Adapter.execute() — gateway round-trip with automatic action recording.

What is deliberately NOT here
------------------------------
* No HTTP endpoints (request/response contracts untouched this phase).
* No retries, backoff handling or recovery orchestration.
* No per-agent circuit breakers / budget scopes wired into dispatch().
* No persistence of contexts beyond the in-process registry.
* No tool schema/registry — action ids remain opaque strings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from app.engines.loop_detector import (
    ActionEvent,
    LoopDetectionResult,
    LoopDetector,
    Outcome,
)
from app.gateway.types import GatewayRequest, GatewayResponse


# ---------------------------------------------------------------------------
# Dispatch callable type
# ---------------------------------------------------------------------------

# Model-agnostic: the adapter only depends on the gateway's public shape.
DispatchFn = Callable[[GatewayRequest], GatewayResponse]


# ---------------------------------------------------------------------------
# Execution context
# ---------------------------------------------------------------------------

@dataclass
class AgentExecutionContext:
    """
    Per-(agent_id, task_id) execution state.

    Holds identity, the latest observed task progress, the append-only
    action history and a dedicated LoopDetector fed by record_action().

    The context is intentionally mutable (it accumulates history) but is
    owned exclusively by the adapter's registry; callers interact with
    it through AgentExecutionAdapter methods and read-only properties.
    """

    agent_id: str
    task_id: str
    _dispatch: DispatchFn = field(repr=False, default=None)  # type: ignore[assignment]
    _detector: LoopDetector = field(repr=False, default_factory=LoopDetector)
    _action_history: List[ActionEvent] = field(repr=False, default_factory=list)
    _task_progress: Optional[float] = field(default=None)

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------

    @property
    def identity(self) -> Tuple[str, str]:
        """Return (agent_id, task_id)."""
        return (self.agent_id, self.task_id)

    # ------------------------------------------------------------------
    # Task progress
    # ------------------------------------------------------------------

    @property
    def task_progress(self) -> Optional[float]:
        """Latest task progress in [0.0, 1.0], or None when not yet set."""
        return self._task_progress

    def set_task_progress(self, value: Optional[float]) -> None:
        """
        Set the current task progress indicator.

        Values are clamped to [0.0, 1.0]; None clears the indicator.
        """
        if value is None:
            self._task_progress = None
            return
        if value < 0.0:
            value = 0.0
        elif value > 1.0:
            value = 1.0
        self._task_progress = float(value)

    # ------------------------------------------------------------------
    # Action history
    # ------------------------------------------------------------------

    @property
    def action_history(self) -> List[ActionEvent]:
        """Snapshot copy of the recorded action history."""
        return list(self._action_history)

    def record_action(
        self,
        action_id: str,
        outcome: Outcome,
        *,
        task_progress: Optional[float] = None,
    ) -> ActionEvent:
        """
        Record a single tool/LLM action outcome.

        Builds an ActionEvent (never storing prompt content — action ids
        must be opaque structural labels), appends it to the history and
        feeds it to the context's LoopDetector so loop detection can be
        consulted at any time via detect_loop().

        When *task_progress* is supplied it also updates the context's
        progress indicator (clamped to [0.0, 1.0]).
        """
        event = ActionEvent(
            action_id=action_id,
            outcome=outcome,
            timestamp=datetime.now(tz=timezone.utc),
            task_progress=task_progress,
        )
        self._action_history.append(event)
        self._detector.record(event)
        if task_progress is not None:
            self.set_task_progress(task_progress)
        return event

    # ------------------------------------------------------------------
    # Loop detection (reuses the Milestone 6 engine verbatim)
    # ------------------------------------------------------------------

    def detect_loop(self) -> LoopDetectionResult:
        """Run loop detection over this context's recorded actions."""
        return self._detector.detect()


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

class AgentExecutionAdapter:
    """
    Small, model-agnostic adapter for driving the TOKENFUSE gateway.

    Parameters
    ----------
    dispatch_fn:
        Callable used to execute LLM requests.  Defaults to the gateway's
        real dispatch() so budgets, interventions, optimization and usage
        tracking apply.  Tests may inject a stub to observe calls.

    Usage
    -----
    ::

        adapter = AgentExecutionAdapter()
        ctx = adapter.create_context(agent_id="agent-1", task_id="task-9")
        response = adapter.execute(
            ctx,
            messages=[Message(role=Role.user, content="hello")],
            model="mock-v1",
            max_tokens=256,
        )
        ctx.record_action("tool:search", Outcome.SUCCESS, task_progress=0.5)
        loop = ctx.detect_loop()
    """

    #: Structural action id used for gateway round-trips.
    LLM_CALL_ACTION_ID = "llm_call"

    def __init__(self, dispatch_fn: Optional[DispatchFn] = None) -> None:
        if dispatch_fn is None:
            # Imported lazily so the adapter module stays decoupled from
            # the gateway package graph (and importable in isolation).
            from app.gateway import dispatch as _dispatch
            dispatch_fn = _dispatch
        self._dispatch_fn = dispatch_fn
        self._contexts: Dict[Tuple[str, str], AgentExecutionContext] = {}

    # ------------------------------------------------------------------
    # Context registry
    # ------------------------------------------------------------------

    def create_context(
        self,
        *,
        agent_id: str,
        task_id: str,
    ) -> AgentExecutionContext:
        """
        Create (or return the existing) execution context for an
        (agent_id, task_id) pair.

        Raises
        ------
        ValueError
            For empty agent_id or task_id.
        """
        if not agent_id or not isinstance(agent_id, str):
            raise ValueError("agent_id must be a non-empty string")
        if not task_id or not isinstance(task_id, str):
            raise ValueError("task_id must be a non-empty string")

        key = (agent_id, task_id)
        context = self._contexts.get(key)
        if context is None:
            context = AgentExecutionContext(
                agent_id=agent_id,
                task_id=task_id,
                _dispatch=self._dispatch_fn,
            )
            self._contexts[key] = context
        return context

    def get_context(
        self, *, agent_id: str, task_id: str
    ) -> Optional[AgentExecutionContext]:
        """Return the context for a pair, or None when it was never created."""
        return self._contexts.get((agent_id, task_id))

    def contexts(self) -> List[Tuple[str, str]]:
        """Snapshot of all registered (agent_id, task_id) identity pairs."""
        return sorted(self._contexts.keys())

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def execute(
        self,
        context: AgentExecutionContext,
        *,
        messages: List,
        model: str = "mock-v1",
        max_tokens: int = 256,
        request_id: Optional[str] = None,
    ) -> GatewayResponse:
        """
        Send one LLM request through the gateway dispatch() function.

        Behaviour
        ---------
        * Builds a GatewayRequest exactly as the existing HTTP router does
          (fresh uuid4 request_id when none is supplied), carrying the
          context's agent_id / task_id so the Token Budget Guardian
          attributes reservations and usage to the caller's own agent /
          task scopes (Milestone 11 Phase 3).
        * Calls the injected dispatch callable — never a provider module —
          so every M1–M10 gateway guarantee applies unchanged.
        * Records an LLM_CALL ActionEvent on *context*: SUCCESS when the
          gateway returns, FAILURE when dispatch raises.
        * Exceptions are re-raised verbatim — no retries, no recovery,
          no swallowing (Phase 3 territory).

        Returns
        -------
        GatewayResponse
            The gateway's response (message, usage, provider metadata).
        """
        rid = request_id if request_id else str(uuid.uuid4())
        gateway_request = GatewayRequest(
            request_id=rid,
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            agent_id=context.agent_id,
            task_id=context.task_id,
        )

        try:
            response = self._dispatch_fn(gateway_request)
        except Exception as exc:
            context.record_action(
                self.LLM_CALL_ACTION_ID,
                Outcome.FAILURE,
                task_progress=None,
            )
            raise exc

        context.record_action(self.LLM_CALL_ACTION_ID, Outcome.SUCCESS)
        return response
