"""
Agent-side wrapper around the backend AgentExecutionAdapter.

Owns the agent/task execution context and translates backend decisions
into agent-level effects (see runtime_decisions.py).  It does not
duplicate any backend engine: loop detection comes from the context's
own LoopDetector, decisions from decision.py, and blocking/allowed
semantics from the intervention layer via the gateway exception.

Signal flow for every LLM call
------------------------------
1. Effective signals are built: caller-supplied signals/fields win,
   otherwise the context's current loop-detection result is supplied
   as ``loop_result`` so loop pressure actually reaches the backend
   decision engine (previously AgentExecutionAdapter dropped it).
2. Signals are forwarded through AgentExecutionAdapter.execute() to
   ``dispatch(request, *, signals=...)``.
3. On success ``last_effect`` reflects the supplied signals evaluated
   by the backend ``decide()``.  (GatewayResponse has no decision
   field, and the gateway may internally tighten budget pressure from
   its guardian — that internal decision is not observable on success.)
4. On failure ``last_effect`` is mapped from the real exception; for
   InterventionBlockedError it carries the authoritative backend
   InterventionResult (decision / delay / recovery_action).
"""

from __future__ import annotations

from typing import List, Optional

from app.agent.runtime_decisions import (
    RuntimeEffect,
    effect_from_decision_result,
    effect_from_exception,
)
from app.engines.agent_session import (
    AgentExecutionAdapter,
    AgentExecutionContext,
)
from app.engines.decision import DecisionInput, decide
from app.engines.loop_detector import LoopDetectionResult, Outcome
from app.gateway.types import GatewayResponse
from app.models import Message


class AgentGatewayAdapter:
    """Wrap AgentExecutionAdapter with agent/task context management."""

    def __init__(
        self,
        execution_adapter: Optional[AgentExecutionAdapter] = None,
        *,
        dispatch_fn=None,
    ) -> None:
        if execution_adapter is not None and dispatch_fn is not None:
            raise ValueError(
                "pass either execution_adapter or dispatch_fn, not both"
            )
        if execution_adapter is None:
            execution_adapter = AgentExecutionAdapter(dispatch_fn=dispatch_fn)
        self._adapter = execution_adapter
        self.last_effect: Optional[RuntimeEffect] = None

    # ------------------------------------------------------------------
    # Wrapped adapter / context management
    # ------------------------------------------------------------------

    @property
    def execution_adapter(self) -> AgentExecutionAdapter:
        return self._adapter

    def create_context(
        self, *, agent_id: str, task_id: str
    ) -> AgentExecutionContext:
        return self._adapter.create_context(agent_id=agent_id, task_id=task_id)

    def get_context(
        self, *, agent_id: str, task_id: str
    ) -> Optional[AgentExecutionContext]:
        return self._adapter.get_context(agent_id=agent_id, task_id=task_id)

    # ------------------------------------------------------------------
    # Tool outcomes / loop detection / progress (delegated to context)
    # ------------------------------------------------------------------

    def record_tool_outcome(
        self,
        context: AgentExecutionContext,
        tool_name: str,
        outcome: Outcome | bool,
        *,
        task_progress: Optional[float] = None,
    ):
        """Record a tool outcome on the context for loop detection."""
        if isinstance(outcome, bool):
            outcome = Outcome.SUCCESS if outcome else Outcome.FAILURE
        action_id = tool_name if tool_name.startswith("tool:") else f"tool:{tool_name}"
        return context.record_action(
            action_id, outcome, task_progress=task_progress
        )

    def detect_loop(self, context: AgentExecutionContext) -> LoopDetectionResult:
        return context.detect_loop()

    def clear_loop_history(self, context: AgentExecutionContext) -> None:
        """Reset loop-detector evidence (RECOVER), preserving audit history."""
        context.clear_loop_history()

    def set_progress(self, context: AgentExecutionContext, value: Optional[float]) -> None:
        context.set_task_progress(value)

    def progress(self, context: AgentExecutionContext) -> Optional[float]:
        return context.task_progress

    # ------------------------------------------------------------------
    # Signals / decisions
    # ------------------------------------------------------------------

    def build_signals(
        self,
        context: AgentExecutionContext,
        *,
        signals: Optional[DecisionInput] = None,
        loop_result: Optional[LoopDetectionResult] = None,
        budget_remaining_pct: Optional[float] = None,
        cost_spike_factor: Optional[float] = None,
        request_rate_pct: Optional[float] = None,
    ) -> DecisionInput:
        """
        Merge caller signals with the context's live loop detection.

        Precedence: explicit loop_result/field arguments > a *detected*
        live loop > signals.loop_result > live loop (Phase 4, Fix 3A).
        A detected live loop therefore cannot be overridden by a stale
        caller-supplied CONTINUE signal.
        """
        base = signals or DecisionInput()
        live_loop = context.detect_loop()
        if loop_result is not None:
            effective_loop = loop_result
        elif live_loop.detected:
            effective_loop = live_loop
        elif base.loop_result is not None:
            effective_loop = base.loop_result
        else:
            effective_loop = live_loop
        return DecisionInput(
            loop_result=effective_loop,
            budget_remaining_pct=(
                budget_remaining_pct
                if budget_remaining_pct is not None
                else base.budget_remaining_pct
            ),
            cost_spike_factor=(
                cost_spike_factor
                if cost_spike_factor is not None
                else base.cost_spike_factor
            ),
            request_rate_pct=(
                request_rate_pct
                if request_rate_pct is not None
                else base.request_rate_pct
            ),
        )

    def decide_effect(
        self,
        context: AgentExecutionContext,
        *,
        signals: Optional[DecisionInput] = None,
        **field_overrides,
    ) -> RuntimeEffect:
        """Evaluate the backend decision for current signals (no call)."""
        effective = self.build_signals(context, signals=signals, **field_overrides)
        return effect_from_decision_result(decide(effective))

    # ------------------------------------------------------------------
    # LLM execution
    # ------------------------------------------------------------------

    def execute_llm(
        self,
        context: AgentExecutionContext,
        **kwargs,
    ) -> GatewayResponse:
        """Execute one LLM request; see execute_llm_with_effect()."""
        response, _effect = self.execute_llm_with_effect(context, **kwargs)
        return response

    def execute_llm_with_effect(
        self,
        context: AgentExecutionContext,
        *,
        messages: List[Message],
        model: str = "mock-v1",
        max_tokens: int = 256,
        request_id: Optional[str] = None,
        signals: Optional[DecisionInput] = None,
        loop_result: Optional[LoopDetectionResult] = None,
        budget_remaining_pct: Optional[float] = None,
        cost_spike_factor: Optional[float] = None,
        request_rate_pct: Optional[float] = None,
        task_progress: Optional[float] = None,
    ):
        """
        Execute one LLM request, returning ``(response, effect)``.

        The returned effect is *this call's own* effect (Phase 4,
        Fix 4) — callers must use it rather than the shared
        ``last_effect`` attribute (kept updated for backward
        compatibility).  On success the effect is derived from the
        supplied signals via backend decide()
        (``derived_from_signals``); on failure the original exception
        is re-raised verbatim (errors never become ALLOW) and callers
        map it per-call via ``effect_from_exception``.
        ``task_progress`` is forwarded and recorded on SUCCESS only.
        """
        effective = self.build_signals(
            context,
            signals=signals,
            loop_result=loop_result,
            budget_remaining_pct=budget_remaining_pct,
            cost_spike_factor=cost_spike_factor,
            request_rate_pct=request_rate_pct,
        )
        try:
            response = self._adapter.execute(
                context,
                messages=messages,
                model=model,
                max_tokens=max_tokens,
                request_id=request_id,
                signals=effective,
                task_progress=task_progress,
            )
        except Exception as exc:
            self.last_effect = effect_from_exception(exc)
            raise

        # Success path: GatewayResponse carries no decision, so reflect
        # the supplied signals through the backend decide() (see module
        # docstring for the budget-guardian caveat).  The effect is
        # tagged derived_from_signals — never gateway-confirmed.
        effect = effect_from_decision_result(decide(effective))
        self.last_effect = effect
        return response, effect


#: Short alias.
GatewayAdapter = AgentGatewayAdapter
