"""
Tests for the TOKENFUSE Predictive Token Budget Guardian (Milestone 10).

Coverage
--------
 1.  Budget initialization and configuration.
 2.  Prediction — prompt + completion estimation, purity.
 3.  Reservation and release lifecycle.
 4.  Actual usage reconciliation (commit_usage).
 5.  50 % / 75 % / 90 % / 100 % threshold behaviour.
 6.  Hard budget enforcement (request / task / agent / global).
 7.  Concurrent reservations — thread safety, no overspend.
 8.  Provider failure handling (abort, partial actual usage).
 9.  Repeated requests — double-count prevention.
10.  Task / agent isolation.
11.  Gateway integration (block, success, provider failure, TRIP block).
12.  Budget analytics endpoint (GET /api/v1/budget).
13.  Invalid and missing budget values.
"""

from __future__ import annotations

import threading
from typing import List

import pytest

from app.engines.budget_guardian import (
    BudgetConfig,
    BudgetExceededError,
    BudgetOverview,
    BudgetSnapshot,
    PredictionResult,
    Reservation,
    TokenBudgetGuardian,
    WarningLevel,
)
from app.engines.decision import DecisionInput
from app.engines.circuit_breaker import CircuitBreaker
from app.gateway import BudgetError, InterventionBlockedError, ProviderError, dispatch
from app.gateway.tracker import RequestStatus
from app.gateway.types import GatewayRequest
from app.models import Message, Role


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cfg(**overrides) -> BudgetConfig:
    """BudgetConfig with generous global ceiling and small overrides."""
    values = dict(
        request_token_limit=4_096,
        task_token_limit=100_000,
        agent_token_limit=250_000,
        global_token_limit=1_000_000,
    )
    values.update(overrides)
    return BudgetConfig(**values)


def _small_cfg() -> BudgetConfig:
    """A tiny uniform budget for threshold and enforcement tests."""
    return BudgetConfig(
        request_token_limit=1000,
        task_token_limit=1000,
        agent_token_limit=1000,
        global_token_limit=1000,
    )


def _make_request(
    messages=None,
    model: str = "mock-v1",
    max_tokens: int = 32,
    request_id: str = "bg-test-001",
) -> GatewayRequest:
    if messages is None:
        messages = [Message(role=Role.user, content="hello gateway")]
    return GatewayRequest(
        request_id=request_id,
        model=model,
        messages=messages,
        max_tokens=max_tokens,
    )


def _fresh_cb() -> CircuitBreaker:
    cb = CircuitBreaker(failure_threshold=5, recovery_timeout_seconds=30.0)
    cb.reset()
    return cb


def _fresh_guardian(config: BudgetConfig | None = None) -> TokenBudgetGuardian:
    return TokenBudgetGuardian(config)


# ---------------------------------------------------------------------------
# 1. Initialization and configuration
# ---------------------------------------------------------------------------

class TestConfiguration:
    def test_defaults_are_safe_and_fail_closed(self) -> None:
        g = TokenBudgetGuardian()
        assert g.config.request_token_limit == 4_096
        assert g.config.task_token_limit == 100_000
        assert g.config.agent_token_limit == 250_000
        assert g.config.global_token_limit == 1_000_000

    def test_fresh_guardian_snapshot_is_clean(self) -> None:
        snap = _fresh_guardian().snapshot()
        assert snap.consumed_tokens == 0
        assert snap.reserved_tokens == 0
        assert snap.remaining_tokens == snap.configured_budget
        assert snap.warning_level == WarningLevel.NORMAL
        assert snap.blocked_request_count == 0

    def test_invalid_request_limit_raises(self) -> None:
        with pytest.raises(ValueError, match="request_token_limit"):
            BudgetConfig(request_token_limit=0)

    def test_negative_global_limit_raises(self) -> None:
        with pytest.raises(ValueError, match="global_token_limit"):
            BudgetConfig(global_token_limit=-5)

    def test_task_limit_above_global_raises(self) -> None:
        with pytest.raises(ValueError, match="task_token_limit"):
            BudgetConfig(task_token_limit=2_000_000)

    def test_bool_limit_rejected(self) -> None:
        with pytest.raises(ValueError, match="global_token_limit"):
            BudgetConfig(global_token_limit=True)  # type: ignore[arg-type]

    def test_missing_values_fall_back_to_defaults(self) -> None:
        cfg = BudgetConfig(global_token_limit=5_000_000)
        assert cfg.request_token_limit == 4_096
        assert cfg.task_token_limit == 100_000

    def test_invalid_guardian_config_type_raises(self) -> None:
        with pytest.raises(ValueError):
            TokenBudgetGuardian(config="not-a-config")  # type: ignore[arg-type]

    def test_configure_replaces_limits_without_resetting_state(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=50)
        g.configure(_cfg(global_token_limit=2_000_000, task_token_limit=2_000_000,
                         agent_token_limit=2_000_000))
        snap = g.snapshot()
        # consumed survives the reconfiguration
        assert snap.consumed_tokens == 150
        assert snap.configured_budget == 2_000_000

    def test_configure_none_restores_defaults(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.configure(None)
        assert g.config.global_token_limit == 1_000_000


# ---------------------------------------------------------------------------
# 2. Prediction
# ---------------------------------------------------------------------------

class TestPrediction:
    def test_prediction_sums_prompt_and_completion(self) -> None:
        g = _fresh_guardian()
        p = g.predict(prompt_tokens=120, completion_tokens=256)
        assert p.predicted_tokens == 376

    def test_prediction_default_scopes(self) -> None:
        g = _fresh_guardian()
        p = g.predict(prompt_tokens=10, completion_tokens=10)
        assert not p.blocked
        assert not p.would_exceed_request_limit

    def test_prediction_flags_request_limit_breach(self) -> None:
        g = _fresh_guardian(BudgetConfig(request_token_limit=50,
                                         task_token_limit=1_000,
                                         agent_token_limit=1_000,
                                         global_token_limit=1_000))
        p = g.predict(prompt_tokens=40, completion_tokens=20)
        assert p.would_exceed_request_limit
        assert p.blocked
    def test_prediction_flags_task_limit_breach(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r-prior", prompt_tokens=980, completion_tokens=0)
        p = g.predict(prompt_tokens=10, completion_tokens=15,
                      task_id="default", agent_id="a1")
        assert p.would_exceed_task_limit
        assert p.blocked

    def test_prediction_flags_agent_limit_breach(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r-agent", prompt_tokens=0, completion_tokens=990,
                       task_id="t1", agent_id="a1")
        p = g.predict(prompt_tokens=5, completion_tokens=10,
                      task_id="t2", agent_id="a1")
        assert p.would_exceed_agent_limit
        assert p.blocked

    def test_prediction_flags_global_limit_breach(self) -> None:
        g = _fresh_guardian(_small_cfg())
        # exhaust every task's headroom is not needed — reserve to the brink
        g.reserve(request_id="hold-1", tokens=950, task_id="t1", agent_id="a1")
        p = g.predict(prompt_tokens=40, completion_tokens=20)
        assert p.would_exceed_global_limit
        assert p.blocked
        g.release("hold-1")

    def test_prediction_is_pure_no_state_change(self) -> None:
        g = _fresh_guardian(_small_cfg())
        before = g.snapshot()
        g.predict(prompt_tokens=60, completion_tokens=60)
        after = g.snapshot()
        assert after.consumed_tokens == before.consumed_tokens
        assert after.reserved_tokens == before.reserved_tokens
        assert after.remaining_tokens == before.remaining_tokens

    def test_prediction_includes_reservation_headroom(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="hold-1", tokens=900, task_id="t1", agent_id="a1")
        p = g.predict(prompt_tokens=50, completion_tokens=50)
        # consumed(0)+reserved(900)+predicted(100) = 1000 == limit → allowed
        assert not p.would_exceed_global_limit
        p2 = g.predict(prompt_tokens=51, completion_tokens=50)
        assert p2.would_exceed_global_limit

    def test_prediction_utilisation_reflects_projection(self) -> None:
        g = _fresh_guardian(_small_cfg())
        p = g.predict(prompt_tokens=750, completion_tokens=150)
        assert p.utilization_after_pct == pytest.approx(90.0)
        assert p.warning_level == WarningLevel.STRONG_WARNING

    def test_prediction_negative_inputs_clamped(self) -> None:
        g = _fresh_guardian()
        p = g.predict(prompt_tokens=-50, completion_tokens=-10)
        assert p.predicted_tokens == 0

    def test_prediction_result_type(self) -> None:
        p = _fresh_guardian().predict(prompt_tokens=1, completion_tokens=1)
        assert isinstance(p, PredictionResult)


# ---------------------------------------------------------------------------
# 3. Reservation and release
# ---------------------------------------------------------------------------

class TestReservationLifecycle:
    def test_reserve_creates_hold(self) -> None:
        g = _fresh_guardian(_small_cfg())
        r = g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        assert isinstance(r, Reservation)
        assert r.created is True
        snap = g.snapshot()
        assert snap.reserved_tokens == 300
        assert snap.remaining_tokens == 700
        assert snap.consumed_tokens == 0

    def test_reserve_reflected_in_task_and_agent_snapshots(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        assert g.task_snapshot("t1").reserved_tokens == 300
        assert g.agent_snapshot("a1").reserved_tokens == 300

    def test_reserve_is_idempotent_per_request(self) -> None:
        g = _fresh_guardian(_small_cfg())
        first = g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        second = g.reserve(request_id="r1", tokens=999, task_id="t1", agent_id="a1")
        assert first.created is True
        assert second.created is False
        assert g.snapshot().reserved_tokens == 300   # not double-held

    def test_release_removes_hold(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        assert g.release("r1") is True
        assert g.snapshot().reserved_tokens == 0
        assert g.task_snapshot("t1").reserved_tokens == 0

    def test_release_unknown_request_is_safe_noop(self) -> None:
        g = _fresh_guardian()
        assert g.release("never-existed") is False

    def test_reserve_negative_tokens_raises(self) -> None:
        g = _fresh_guardian()
        with pytest.raises(ValueError):
            g.reserve(request_id="r1", tokens=-1)

    def test_reserve_empty_request_id_raises(self) -> None:
        g = _fresh_guardian()
        with pytest.raises(ValueError):
            g.reserve(request_id="", tokens=10)

    def test_reserved_counts_toward_remaining_fraction(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=500, task_id="t1", agent_id="a1")
        assert g.global_remaining_fraction() == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 4. Actual usage reconciliation
# ---------------------------------------------------------------------------

class TestUsageReconciliation:
    def test_commit_replaces_hold_with_actual(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=400, task_id="t1", agent_id="a1")
        committed = g.commit_usage(request_id="r1", prompt_tokens=120,
                                    completion_tokens=80)
        assert committed is True
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 200
        assert g.task_snapshot("t1").consumed_tokens == 200
        assert g.agent_snapshot("a1").consumed_tokens == 200

    def test_commit_is_idempotent_per_request(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=400, task_id="t1", agent_id="a1")
        assert g.commit_usage(request_id="r1", prompt_tokens=100,
                              completion_tokens=100) is True
        assert g.commit_usage(request_id="r1", prompt_tokens=100,
                              completion_tokens=100) is False
        assert g.snapshot().consumed_tokens == 200   # counted once

    def test_commit_without_prior_reserve_uses_supplied_scopes(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r-bare", prompt_tokens=30, completion_tokens=20,
                       task_id="t9", agent_id="a9")
        assert g.task_snapshot("t9").consumed_tokens == 50
        assert g.agent_snapshot("a9").consumed_tokens == 50
        assert g.snapshot().consumed_tokens == 50

    def test_commit_defaults_scopes_when_none_supplied(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r-bare", prompt_tokens=10, completion_tokens=5)
        assert g.task_snapshot("default").consumed_tokens == 15
        assert g.agent_snapshot("default").consumed_tokens == 15

    def test_commit_scope_attribution_comes_from_reservation(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=100, task_id="t-res", agent_id="a-res")
        # Supplied ids differ — reservation wins for attribution.
        g.commit_usage(request_id="r1", prompt_tokens=40, completion_tokens=10,
                       task_id="t-other", agent_id="a-other")
        assert g.task_snapshot("t-res").consumed_tokens == 50
        assert g.agent_snapshot("a-res").consumed_tokens == 50
        assert g.task_snapshot("t-other").consumed_tokens == 0

    def test_predicted_hold_larger_than_actual_leaves_no_artifact(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=500, task_id="t1", agent_id="a1")
        g.commit_usage(request_id="r1", prompt_tokens=20, completion_tokens=5)
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 25


# ---------------------------------------------------------------------------
# 5. Threshold behaviour (50 / 75 / 90 / 100 %)
# ---------------------------------------------------------------------------

class TestThresholds:
    def _guardian_at(self, consumed: int, limit: int = 1000) -> TokenBudgetGuardian:
        g = _fresh_guardian(BudgetConfig(request_token_limit=100,
                                         task_token_limit=limit,
                                         agent_token_limit=limit,
                                         global_token_limit=limit))
        g.commit_usage(request_id=f"thr-{consumed}", prompt_tokens=consumed,
                       completion_tokens=0)
        return g

    def test_below_50_is_normal(self) -> None:
        assert self._guardian_at(499).snapshot().warning_level == WarningLevel.NORMAL

    def test_at_50_is_still_normal_monitoring(self) -> None:
        assert self._guardian_at(500).snapshot().warning_level == WarningLevel.NORMAL

    def test_below_75_is_normal(self) -> None:
        assert self._guardian_at(749).snapshot().warning_level == WarningLevel.NORMAL

    def test_at_75_is_warning(self) -> None:
        snap = self._guardian_at(750).snapshot()
        assert snap.warning_level == WarningLevel.WARNING
        assert snap.recommendation == ""

    def test_below_90_is_warning(self) -> None:
        assert self._guardian_at(899).snapshot().warning_level == WarningLevel.WARNING

    def test_at_90_is_strong_warning_with_recommendation(self) -> None:
        snap = self._guardian_at(900).snapshot()
        assert snap.warning_level == WarningLevel.STRONG_WARNING
        assert "optimiz" in snap.recommendation.lower()

    def test_below_100_is_strong_warning(self) -> None:
        assert self._guardian_at(999).snapshot().warning_level == WarningLevel.STRONG_WARNING

    def test_at_100_is_exhausted(self) -> None:
        snap = self._guardian_at(1000).snapshot()
        assert snap.warning_level == WarningLevel.EXHAUSTED
        assert snap.remaining_tokens == 0
        assert snap.utilization_pct == pytest.approx(100.0)

    def test_utilization_pct_reported(self) -> None:
        snap = self._guardian_at(250).snapshot()
        assert snap.utilization_pct == pytest.approx(25.0)

    def test_exhausted_budget_blocks_next_reservation(self) -> None:
        g = self._guardian_at(1000)
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="r-next", tokens=1, task_id="t1", agent_id="a1")
        assert exc_info.value.scope == "global"
        assert exc_info.value.limit == 1000

    def test_remaining_fraction_drives_decision_engine_thresholds(self) -> None:
        """75 % / 90 % / 100 % utilisation map to NUDGE / THROTTLE / TRIP."""
        from app.engines.decision import Decision, decide
        for consumed, expected in ((740, Decision.ALLOW),
                                   (760, Decision.NUDGE),
                                   (905, Decision.THROTTLE),
                                   (1000, Decision.TRIP)):
            g = self._guardian_at(consumed)
            result = decide(DecisionInput(budget_remaining_pct=g.global_remaining_fraction()))
            assert result.decision == expected, f"consumed={consumed}"


# ---------------------------------------------------------------------------
# 6. Hard budget enforcement
# ---------------------------------------------------------------------------

class TestHardEnforcement:
    def test_request_limit_enforced(self) -> None:
        g = _fresh_guardian(BudgetConfig(request_token_limit=50,
                                         task_token_limit=1_000,
                                         agent_token_limit=1_000,
                                         global_token_limit=1_000))
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="r1", tokens=51, task_id="t1", agent_id="a1")
        assert exc_info.value.scope == "request"
        assert g.snapshot().reserved_tokens == 0   # no partial hold

    def test_task_limit_enforced(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r0", prompt_tokens=900, completion_tokens=0)
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="r1", tokens=101, task_id="default", agent_id="a1")
        assert exc_info.value.scope == "task"

    def test_agent_limit_enforced(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r0", prompt_tokens=0, completion_tokens=950,
                       task_id="t1", agent_id="a1")
        with pytest.raises(BudgetExceededError):
            g.reserve(request_id="r1", tokens=60, task_id="t2", agent_id="a1")

    def test_global_limit_enforced(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r0", prompt_tokens=950, completion_tokens=0,
                       task_id="t1", agent_id="a1")
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="r1", tokens=60, task_id="t2", agent_id="a2")
        assert exc_info.value.scope == "global"

    def test_blocked_requests_counted_globally_and_per_scope(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r0", prompt_tokens=950, completion_tokens=0,
                       task_id="t1", agent_id="a1")
        with pytest.raises(BudgetExceededError):
            g.reserve(request_id="rb1", tokens=60, task_id="t2", agent_id="a2")
        with pytest.raises(BudgetExceededError):
            g.reserve(request_id="rb2", tokens=60, task_id="t2", agent_id="a2")
        assert g.snapshot().blocked_request_count == 2
        assert g.task_snapshot("t2").blocked_request_count == 2
        assert g.agent_snapshot("a2").blocked_request_count == 2
        assert g.task_snapshot("t1").blocked_request_count == 0

    def test_exact_fit_is_allowed(self) -> None:
        """Filling a budget to exactly its limit must not be refused."""
        g = _fresh_guardian(_small_cfg())
        r = g.reserve(request_id="r1", tokens=1000, task_id="t1", agent_id="a1")
        assert r.created is True
        assert g.snapshot().remaining_tokens == 0
        # Anything further is refused
        with pytest.raises(BudgetExceededError):
            g.reserve(request_id="r2", tokens=1, task_id="t1", agent_id="a1")

    def test_failed_reservation_leaves_no_hold(self) -> None:
        g = _fresh_guardian(_small_cfg())
        with pytest.raises(BudgetExceededError):
            g.reserve(request_id="r1", tokens=5000, task_id="t1", agent_id="a1")
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 0
        # The request_id was never held, so it may be retried later.
        ok = g.reserve(request_id="r1", tokens=100, task_id="t1", agent_id="a1")
        assert ok.created is True


# ---------------------------------------------------------------------------
# 7. Concurrent reservations
# ---------------------------------------------------------------------------

class TestConcurrency:
    def test_concurrent_reservations_never_overspend(self) -> None:
        """30 threads race to reserve 100 tokens each against a 1000 limit."""
        g = _fresh_guardian(_small_cfg())
        allowed: List[bool] = []
        errors: List[Exception] = []
        lock = threading.Lock()

        def _reserve(i: int) -> None:
            try:
                g.reserve(request_id=f"r-{i}", tokens=100,
                          task_id="t-conc", agent_id="a-conc")
                outcome = True
            except BudgetExceededError:
                outcome = False
            except Exception as exc:   # pragma: no cover — must not happen
                errors.append(exc)
                outcome = False
            with lock:
                allowed.append(outcome)

        threads = [threading.Thread(target=_reserve, args=(i,)) for i in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert allowed.count(True) == 10       # exactly the budget fits
        snap = g.snapshot()
        assert snap.reserved_tokens == 1000     # never exceeds the limit
        assert snap.remaining_tokens == 0

    def test_concurrent_commits_count_usage_once_per_request(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r-shared", tokens=100, task_id="t1", agent_id="a1")
        barrier = threading.Barrier(8)

        def _commit() -> None:
            barrier.wait()
            g.commit_usage(request_id="r-shared", prompt_tokens=60,
                           completion_tokens=40)

        threads = [threading.Thread(target=_commit) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert g.snapshot().consumed_tokens == 100   # exactly once
        assert g.snapshot().reserved_tokens == 0

    def test_concurrent_reserve_release_and_snapshot_are_safe(self) -> None:
        """Mixed operations from many threads never raise or corrupt state."""
        g = _fresh_guardian(_cfg(task_token_limit=100_000,
                                 agent_token_limit=250_000,
                                 global_token_limit=1_000_000))
        errors: List[Exception] = []

        def _work(i: int) -> None:
            try:
                for k in range(20):
                    rid = f"mix-{i}-{k}"
                    g.reserve(request_id=rid, tokens=10,
                              task_id=f"t{i}", agent_id=f"a{i}")
                    g.snapshot()
                    g.release(rid)
            except Exception as exc:   # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_work, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert g.snapshot().reserved_tokens == 0


# ---------------------------------------------------------------------------
# 8. Provider failure handling
# ---------------------------------------------------------------------------

class TestProviderFailureHandling:
    def test_abort_releases_hold_without_consumption(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=400, task_id="t1", agent_id="a1")
        assert g.abort(request_id="r1") is True
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 0     # failed request consumes nothing

    def test_abort_with_partial_actual_usage_consumes_once(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=400, task_id="t1", agent_id="a1")
        g.abort(request_id="r1", actual_tokens=150)
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 150

    def test_abort_partial_usage_not_double_counted(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=400, task_id="t1", agent_id="a1")
        g.abort(request_id="r1", actual_tokens=150)
        g.abort(request_id="r1", actual_tokens=150)   # no hold → no-op
        assert g.snapshot().consumed_tokens == 150

    def test_abort_unknown_request_returns_false(self) -> None:
        assert _fresh_guardian().abort(request_id="ghost") is False

    def test_failure_then_retry_does_not_double_count(self) -> None:
        """A retried request re-reserves but its tokens are only consumed once."""
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        g.abort(request_id="r1")                      # first attempt failed
        g.reserve(request_id="r1", tokens=300, task_id="t1", agent_id="a1")
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=100)
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=100)
        snap = g.snapshot()
        assert snap.consumed_tokens == 200
        assert snap.reserved_tokens == 0


# ---------------------------------------------------------------------------
# 9. Repeated requests — double-count prevention
# ---------------------------------------------------------------------------

class TestDoubleCountPrevention:
    def test_reserve_then_release_then_rereserve_counts_once(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=200, task_id="t1", agent_id="a1")
        g.release("r1")
        g.reserve(request_id="r1", tokens=200, task_id="t1", agent_id="a1")
        assert g.snapshot().reserved_tokens == 200   # not 400

    def test_commit_then_abort_does_not_consume_again(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=100)
        g.abort(request_id="r1", actual_tokens=500)
        assert g.snapshot().consumed_tokens == 200


# ---------------------------------------------------------------------------
# 10. Task / agent isolation
# ---------------------------------------------------------------------------

class TestScopeIsolation:
    def test_task_scopes_are_isolated(self) -> None:
        g = _fresh_guardian(_small_cfg())
        # Nearly exhaust task-a's budget (600 of 1000 held).
        g.reserve(request_id="ra", tokens=600, task_id="task-a", agent_id="agent-a")
        # task-a cannot host another 500-token hold — task scope breach.
        with pytest.raises(BudgetExceededError) as exc_a:
            g.reserve(request_id="ra2", tokens=500, task_id="task-a",
                      agent_id="agent-a")
        assert exc_a.value.scope == "task"
        # task-b under a different agent still has its full task budget.
        ok = g.reserve(request_id="rb", tokens=300, task_id="task-b",
                       agent_id="agent-b")
        assert ok.created is True
        assert g.task_snapshot("task-a").remaining_tokens == 400
        assert g.task_snapshot("task-a").blocked_request_count == 1
        assert g.task_snapshot("task-b").blocked_request_count == 0
        assert g.task_snapshot("task-b").remaining_tokens == 700
        assert g.agent_snapshot("agent-a").blocked_request_count == 1
        assert g.agent_snapshot("agent-b").blocked_request_count == 0

    def test_agent_scopes_are_isolated(self) -> None:
        g = _fresh_guardian(_small_cfg())
        # Nearly exhaust agent-a's budget (600 of 1000 held).
        g.reserve(request_id="ra", tokens=600, task_id="t1", agent_id="agent-a")
        # agent-a cannot host another 500-token hold — agent scope breach.
        with pytest.raises(BudgetExceededError) as exc_a:
            g.reserve(request_id="ra2", tokens=500, task_id="t2",
                      agent_id="agent-a")
        assert exc_a.value.scope == "agent"
        ok = g.reserve(request_id="rb", tokens=300, task_id="t3", agent_id="agent-b")
        assert ok.created is True
        assert g.agent_snapshot("agent-a").remaining_tokens == 400
        assert g.agent_snapshot("agent-a").blocked_request_count == 1
        assert g.agent_snapshot("agent-b").remaining_tokens == 700
        assert g.agent_snapshot("agent-b").blocked_request_count == 0

    def test_global_cap_still_binds_all_scopes(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=1000, task_id="task-a", agent_id="agent-a")
        # Every scope has headroom of its own, but the global budget is spent.
        with pytest.raises(BudgetExceededError) as exc_info:
            g.reserve(request_id="r2", tokens=1, task_id="task-b", agent_id="agent-b")
        assert exc_info.value.scope == "global"

    def test_consumption_tracked_per_scope_only(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=100,
                       task_id="t1", agent_id="a1")
        assert g.task_snapshot("t2").consumed_tokens == 0
        assert g.agent_snapshot("a2").consumed_tokens == 0
        assert g.task_snapshot("t1").consumed_tokens == 200


# ---------------------------------------------------------------------------
# Analytics snapshots / overview
# ---------------------------------------------------------------------------

class TestAnalyticsShapes:
    def test_snapshot_fields_match_requirement(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.reserve(request_id="r1", tokens=250, task_id="t1", agent_id="a1")
        g.commit_usage(request_id="r2", prompt_tokens=100, completion_tokens=100,
                       task_id="t1", agent_id="a1")
        snap = g.snapshot()
        assert isinstance(snap, BudgetSnapshot)
        assert snap.configured_budget == 1000
        assert snap.consumed_tokens == 200
        assert snap.reserved_tokens == 250
        assert snap.remaining_tokens == 550
        assert snap.utilization_pct == pytest.approx(45.0)
        assert snap.warning_level == WarningLevel.NORMAL
        assert snap.blocked_request_count == 0

    def test_overview_lists_tracked_scopes(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=0,
                       task_id="t1", agent_id="a1")
        g.reserve(request_id="r2", tokens=100, task_id="t2", agent_id="a2")
        overview = g.overview()
        assert isinstance(overview, BudgetOverview)
        assert set(overview.tasks) == {"t1", "t2"}
        assert set(overview.agents) == {"a1", "a2"}
        assert overview.request_token_limit == 1000
        assert overview.global_budget.configured_budget == 1000

    def test_explicit_reset_is_the_only_way_to_clear_state(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=100, completion_tokens=100)
        g.configure(_cfg())   # reconfiguration must NOT silently reset
        assert g.snapshot().consumed_tokens == 200
        g.reset()
        assert g.snapshot().consumed_tokens == 0
        assert g.snapshot().blocked_request_count == 0

    def test_global_remaining_fraction_clamped(self) -> None:
        g = _fresh_guardian(_small_cfg())
        g.commit_usage(request_id="r1", prompt_tokens=1000, completion_tokens=0)
        assert g.global_remaining_fraction() == 0.0


# ---------------------------------------------------------------------------
# 11. Gateway integration
# ---------------------------------------------------------------------------

class TestGatewayIntegration:
    def test_dispatch_success_consumes_actual_usage(self) -> None:
        g = _fresh_guardian()
        cb = _fresh_cb()
        before = g.snapshot().consumed_tokens
        response = dispatch(_make_request(), circuit_breaker=cb,
                            budget_guardian=g)
        assert response.provider_name == "mock-provider"
        snap = g.snapshot()
        # Consumed grows by the ACTUAL reported usage — never the prediction.
        assert snap.consumed_tokens == before + response.usage.total_tokens
        assert snap.reserved_tokens == 0

    def test_dispatch_blocked_request_raises_budget_error(self) -> None:
        tiny = BudgetConfig(request_token_limit=3, task_token_limit=10,
                            agent_token_limit=10, global_token_limit=10)
        g = _fresh_guardian(tiny)
        cb = _fresh_cb()
        with pytest.raises(BudgetError):
            dispatch(_make_request(max_tokens=8), circuit_breaker=cb,
                     budget_guardian=g)
        snap = g.snapshot()
        assert snap.blocked_request_count == 1
        assert snap.reserved_tokens == 0     # no hold left behind
        assert snap.consumed_tokens == 0     # blocked requests consume nothing

    def test_dispatch_blocked_failure_recorded(self) -> None:
        from app.gateway import tracker as _tracker
        tiny = BudgetConfig(request_token_limit=3, task_token_limit=10,
                            agent_token_limit=10, global_token_limit=10)
        g = _fresh_guardian(tiny)
        cb = _fresh_cb()
        with pytest.raises(BudgetError):
            dispatch(_make_request(request_id="bg-ledger-1", max_tokens=8),
                     circuit_breaker=cb, budget_guardian=g)
        last = _tracker.store.last()
        assert last is not None
        assert last.request_id == "bg-ledger-1"
        assert last.status == RequestStatus.BUDGET_EXCEEDED

    def test_dispatch_provider_failure_releases_reservation(self) -> None:
        g = _fresh_guardian()
        cb = _fresh_cb()
        from app.providers import mock as real_mock

        def _exploding_generate(messages, max_tokens):
            raise RuntimeError("simulated provider crash")

        original = real_mock.generate
        real_mock.generate = _exploding_generate
        try:
            with pytest.raises(ProviderError):
                dispatch(_make_request(request_id="bg-fail-1"),
                         circuit_breaker=cb, budget_guardian=g)
        finally:
            real_mock.generate = original
        snap = g.snapshot()
        assert snap.reserved_tokens == 0     # hold released
        assert snap.consumed_tokens == 0     # failure consumes nothing

    def test_dispatch_trip_block_releases_reservation(self) -> None:
        g = _fresh_guardian()
        cb = _fresh_cb()
        trip_signals = DecisionInput(budget_remaining_pct=0.0)
        with pytest.raises(InterventionBlockedError):
            dispatch(_make_request(request_id="bg-trip-1"), signals=trip_signals,
                     circuit_breaker=cb, budget_guardian=g)
        snap = g.snapshot()
        assert snap.reserved_tokens == 0
        assert snap.consumed_tokens == 0

    def test_dispatch_repeated_request_id_not_double_counted(self) -> None:
        """Retrying the same request_id never commits its usage twice."""
        g = _fresh_guardian()
        cb = _fresh_cb()
        req = _make_request(request_id="bg-repeat-1")
        first = dispatch(req, circuit_breaker=cb, budget_guardian=g)
        consumed_after_first = g.snapshot().consumed_tokens
        assert consumed_after_first == first.usage.total_tokens
        second = dispatch(req, circuit_breaker=cb, budget_guardian=g)
        consumed_after_second = g.snapshot().consumed_tokens
        # The retry executed, but its ACTUAL usage is not counted twice —
        # repeated requests are the double-counting the guardian prevents.
        assert consumed_after_second == consumed_after_first
        assert first.message.content == second.message.content

    def test_dispatch_merges_guardian_remaining_into_signals(self) -> None:
        """75–90 % guardian utilisation yields NUDGE — request still served."""
        cfg = BudgetConfig(request_token_limit=8, task_token_limit=1_000,
                           agent_token_limit=1_000, global_token_limit=1_000)
        g = _fresh_guardian(cfg)
        # Consume 80 % of the global budget → remaining fraction 0.20 → NUDGE.
        g.commit_usage(request_id="warm", prompt_tokens=800, completion_tokens=0)
        cb = _fresh_cb()
        result = dispatch(_make_request(max_tokens=4), circuit_breaker=cb,
                          budget_guardian=g)
        assert result.provider_name == "mock-provider"
        assert g.snapshot().warning_level == WarningLevel.WARNING

    def test_dispatch_guardian_throttle_blocks_at_90_percent(self) -> None:
        """At 90 %+ utilisation the merged signal yields THROTTLE → blocked."""
        cfg = BudgetConfig(request_token_limit=8, task_token_limit=1_000,
                           agent_token_limit=1_000, global_token_limit=1_000)
        g = _fresh_guardian(cfg)
        g.commit_usage(request_id="warm", prompt_tokens=905, completion_tokens=0)
        cb = _fresh_cb()
        with pytest.raises(InterventionBlockedError):
            dispatch(_make_request(max_tokens=4), circuit_breaker=cb,
                     budget_guardian=g)

    def test_dispatch_existing_error_paths_untouched(self) -> None:
        g = _fresh_guardian()
        cb = _fresh_cb()
        with pytest.raises(BudgetError):
            dispatch(_make_request(max_tokens=9_999), circuit_breaker=cb,
                     budget_guardian=g)

    def test_dispatch_without_guardian_param_uses_singleton(self) -> None:
        """Existing callers (no guardian argument) keep working."""
        response = dispatch(_make_request(request_id="bg-singleton-1"),
                            circuit_breaker=_fresh_cb())
        assert response.message.role == Role.assistant


# ---------------------------------------------------------------------------
# 12. Analytics endpoint
# ---------------------------------------------------------------------------

class TestBudgetAnalyticsEndpoint:
    def test_budget_endpoint_returns_overview(self, client) -> None:
        resp = client.get("/api/v1/budget")
        assert resp.status_code == 200
        body = resp.json()
        assert "global_budget" in body
        assert "tasks" in body
        assert "agents" in body
        assert "request_token_limit" in body

    def test_budget_global_fields_present(self, client) -> None:
        body = client.get("/api/v1/budget").json()["global_budget"]
        for field in ("configured_budget_tokens", "consumed_tokens",
                      "reserved_tokens", "remaining_tokens", "utilization_pct",
                      "warning_level", "blocked_request_count"):
            assert field in body, f"Missing field: {field}"
        assert isinstance(body["blocked_request_count"], int)
        assert isinstance(body["utilization_pct"], (int, float))

    def test_budget_endpoint_reflects_dispatch_activity(self, client) -> None:
        # Snapshot before
        before = client.get("/api/v1/budget").json()["global_budget"]
        before_consumed = before["consumed_tokens"]
        # Drive one successful dispatch through the singleton guardian.
        dispatch(_make_request(request_id="bg-analytics-1"),
                 circuit_breaker=_fresh_cb())
        after = client.get("/api/v1/budget").json()["global_budget"]
        assert after["consumed_tokens"] > before_consumed

    def test_budget_endpoint_no_prompt_content(self, client) -> None:
        import json
        payload = json.dumps(client.get("/api/v1/budget").json())
        for forbidden in ("password", "api_key", "Bearer", "hello gateway"):
            assert forbidden not in payload


# ---------------------------------------------------------------------------
# 13. Invalid / missing budget values
# ---------------------------------------------------------------------------

class TestInvalidValues:
    def test_zero_limit_rejected(self) -> None:
        with pytest.raises(ValueError):
            BudgetConfig(task_token_limit=0)

    def test_reserve_zero_tokens_is_allowed(self) -> None:
        g = _fresh_guardian()
        r = g.reserve(request_id="r-zero", tokens=0, task_id="t", agent_id="a")
        assert r.created is True
        assert g.snapshot().reserved_tokens == 0

    def test_commit_negative_usage_clamped_to_zero(self) -> None:
        g = _fresh_guardian()
        g.commit_usage(request_id="r-neg", prompt_tokens=-100, completion_tokens=-50)
        assert g.snapshot().consumed_tokens == 0

    def test_abort_negative_actual_clamped(self) -> None:
        g = _fresh_guardian()
        g.reserve(request_id="r-neg", tokens=100, task_id="t", agent_id="a")
        g.abort(request_id="r-neg", actual_tokens=-5)
        assert g.snapshot().consumed_tokens == 0
