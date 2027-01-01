"""
Runtime Monitor & Policy Coordinator for TOKENFUSE.

Centralises runtime enforcement and persistence for:
  1. Runtime Protection (request rate limit, per-request token limit,
     budget enforcement hooks, abnormal usage spike detection).
  2. Agent Loop Detection (reuses Milestone 6 LoopDetector with
     structural SHA-256 signatures — NEVER stores prompt text or secrets).
  3. System Alerts with dedup_key deduplication (token, budget, loop,
     protection).
  4. Configurable Provider/Model Pricing (Decimal-only; never invents
     real charges — mock-v1 defaults to $0.00 SIMULATED).
  5. Persistent Budget History & Real Optimization Comparison Records.

AI provider modules (app/providers/*) and routing (app/gateway/router.py)
are untouched.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Deque, Dict, List, Optional, Tuple

from app.engines.budget_guardian import BudgetConfig, TokenBudgetGuardian
from app.engines.loop_detector import ActionEvent, LoopDetector, Outcome
from app.logging_config import get_logger

logger = get_logger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


@dataclass(frozen=True)
class ProtectionPolicyConfig:
    enabled: bool = True
    max_requests_per_minute: int = 300
    max_tokens_per_request: int = 4096
    abnormal_spike_multiplier: float = 5.0
    updated_at: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_requests_per_minute": self.max_requests_per_minute,
            "max_tokens_per_request": self.max_tokens_per_request,
            "abnormal_spike_multiplier": self.abnormal_spike_multiplier,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class LoopPolicyConfig:
    threshold: int = 3
    window_seconds: int = 300
    failure_threshold: int = 3
    updated_at: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "threshold": self.threshold,
            "window_seconds": self.window_seconds,
            "failure_threshold": self.failure_threshold,
            "updated_at": self.updated_at,
        }


class RuntimeProtectionError(Exception):
    """Raised when an active runtime protection policy blocks a request."""

    def __init__(self, policy: str, message: str, status_code: int = 429) -> None:
        super().__init__(message)
        self.policy = policy
        self.status_code = status_code


class RuntimeMonitor:
    """Thread-safe runtime protection, loop, alert, and pricing coordinator."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ledger: Any = None
        self._protection_cfg = ProtectionPolicyConfig(updated_at=_utc_now_iso())
        self._loop_cfg = LoopPolicyConfig(updated_at=_utc_now_iso())
        self._detectors: Dict[Tuple[str, str], LoopDetector] = {}
        self._request_timestamps: Deque[float] = deque()
        self._recent_token_counts: Deque[int] = deque(maxlen=50)
        self._pricing_overrides: Dict[str, Dict[str, Any]] = {}
        # In-memory mirrors used when running without an attached SQLite ledger (unit tests)
        self._mem_loop_events: List[Dict[str, Any]] = []
        self._mem_protection_events: List[Dict[str, Any]] = []
        self._mem_alerts: Dict[str, Dict[str, Any]] = {}
        self._mem_budget_history: List[Dict[str, Any]] = []
        self._mem_optimization_runs: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Lifecycle & hydration
    # ------------------------------------------------------------------

    def attach_ledger(
        self,
        ledger: Any,
        *,
        budget_guardian: Optional[TokenBudgetGuardian] = None,
    ) -> None:
        """Attach SQLite LedgerDB and restore persisted configs & consumption."""
        with self._lock:
            self._ledger = ledger
            if ledger is None:
                return

            # 1. Restore protection config
            try:
                p_cfg = ledger.get_protection_config()
                if p_cfg:
                    self._protection_cfg = ProtectionPolicyConfig(**p_cfg)
            except Exception:
                logger.error("protection_config_restore_failed")

            # 2. Restore loop config
            try:
                l_cfg = ledger.get_loop_config()
                if l_cfg:
                    self._loop_cfg = LoopPolicyConfig(**l_cfg)
            except Exception:
                logger.error("loop_config_restore_failed")

            # 3. Restore pricing overrides
            try:
                for entry in ledger.list_pricing_entries():
                    self._pricing_overrides[entry["model"]] = entry
            except Exception:
                logger.error("pricing_config_restore_failed")

            # 4. Restore persisted budget config & historical consumed tokens
            if budget_guardian is not None:
                try:
                    b_cfg = ledger.get_budget_config()
                    if b_cfg:
                        budget_guardian.configure(
                            BudgetConfig(
                                request_token_limit=b_cfg["request_token_limit"],
                                task_token_limit=b_cfg["task_token_limit"],
                                agent_token_limit=b_cfg["agent_token_limit"],
                                global_token_limit=b_cfg["global_token_limit"],
                            )
                        )
                except Exception:
                    logger.error("budget_config_restore_failed")

                try:
                    records = ledger.load_all()
                    for rec in records:
                        status_val = getattr(rec.status, "value", rec.status)
                        if status_val == "success" and rec.total_tokens > 0:
                            budget_guardian.commit_usage(
                                request_id=rec.request_id,
                                prompt_tokens=rec.prompt_tokens,
                                completion_tokens=rec.completion_tokens,
                                task_id="default",
                                agent_id="default",
                            )
                            self._recent_token_counts.append(rec.total_tokens)
                except Exception:
                    logger.error("budget_consumption_hydrate_failed")

    def detach_ledger(self) -> None:
        with self._lock:
            self._ledger = None

    def reset_in_memory(self) -> None:
        """Reset transient runtime state (used by unit tests)."""
        with self._lock:
            self._protection_cfg = ProtectionPolicyConfig(updated_at=_utc_now_iso())
            self._loop_cfg = LoopPolicyConfig(updated_at=_utc_now_iso())
            self._detectors.clear()
            self._request_timestamps.clear()
            self._recent_token_counts.clear()
            self._pricing_overrides.clear()
            self._mem_loop_events.clear()
            self._mem_protection_events.clear()
            self._mem_alerts.clear()
            self._mem_budget_history.clear()
            self._mem_optimization_runs.clear()

    # ------------------------------------------------------------------
    # Protection config & REAL enforcement
    # ------------------------------------------------------------------

    @property
    def protection_config(self) -> ProtectionPolicyConfig:
        with self._lock:
            return self._protection_cfg

    def update_protection_config(
        self,
        *,
        enabled: bool,
        max_requests_per_minute: int,
        max_tokens_per_request: int,
        abnormal_spike_multiplier: float,
    ) -> ProtectionPolicyConfig:
        if max_requests_per_minute < 1:
            raise ValueError("max_requests_per_minute must be >= 1")
        if max_tokens_per_request < 1 or max_tokens_per_request > 4096:
            raise ValueError("max_tokens_per_request must be between 1 and 4096")
        if abnormal_spike_multiplier < 1.5:
            raise ValueError("abnormal_spike_multiplier must be >= 1.5")

        now = _utc_now_iso()
        cfg = ProtectionPolicyConfig(
            enabled=enabled,
            max_requests_per_minute=max_requests_per_minute,
            max_tokens_per_request=max_tokens_per_request,
            abnormal_spike_multiplier=abnormal_spike_multiplier,
            updated_at=now,
        )
        with self._lock:
            self._protection_cfg = cfg
            if self._ledger is not None:
                self._ledger.save_protection_config(
                    enabled=enabled,
                    max_requests_per_minute=max_requests_per_minute,
                    max_tokens_per_request=max_tokens_per_request,
                    abnormal_spike_multiplier=abnormal_spike_multiplier,
                    updated_at=now,
                )
        return cfg

    def check_pre_execution(
        self,
        *,
        request_id: str,
        model: str,
        provider: str,
        predicted_tokens: int,
        agent_id: str,
        task_id: str,
    ) -> None:
        """
        Enforce active runtime protection policies BEFORE provider execution.

        Raises RuntimeProtectionError when a hard policy blocks the request.
        """
        with self._lock:
            cfg = self._protection_cfg
            if not cfg.enabled:
                return

            now_mono = time.monotonic()
            cutoff = now_mono - 60.0
            while self._request_timestamps and self._request_timestamps[0] < cutoff:
                self._request_timestamps.popleft()

            # 1. Request rate limit policy
            if len(self._request_timestamps) >= cfg.max_requests_per_minute:
                reason = (
                    f"Rate limit policy triggered: {len(self._request_timestamps)} requests "
                    f"in the last 60s (limit: {cfg.max_requests_per_minute}/min)."
                )
                self.record_protection_event(
                    request_id=request_id,
                    policy="request_rate_limit",
                    action="blocked",
                    severity="high",
                    model=model,
                    provider=provider,
                    agent_id=agent_id,
                    task_id=task_id,
                    reason=reason,
                )
                self.emit_alert(
                    dedup_key="protection:request_rate_limit",
                    category="protection",
                    severity="high",
                    title="Request Rate Limit Enforced",
                    description=reason,
                    source="runtime_protection",
                )
                raise RuntimeProtectionError("request_rate_limit", reason, status_code=429)

            # 2. Per-request token limit policy
            if predicted_tokens > cfg.max_tokens_per_request:
                reason = (
                    f"Token limit policy triggered: predicted {predicted_tokens} tokens "
                    f"exceeds configured cap of {cfg.max_tokens_per_request}."
                )
                self.record_protection_event(
                    request_id=request_id,
                    policy="request_token_limit",
                    action="blocked",
                    severity="high",
                    model=model,
                    provider=provider,
                    agent_id=agent_id,
                    task_id=task_id,
                    reason=reason,
                )
                self.emit_alert(
                    dedup_key="protection:request_token_limit",
                    category="protection",
                    severity="high",
                    title="Per-Request Token Limit Enforced",
                    description=reason,
                    source="runtime_protection",
                )
                raise RuntimeProtectionError("request_token_limit", reason, status_code=400)

            self._request_timestamps.append(now_mono)

    def current_requests_per_minute(self) -> int:
        with self._lock:
            now_mono = time.monotonic()
            cutoff = now_mono - 60.0
            while self._request_timestamps and self._request_timestamps[0] < cutoff:
                self._request_timestamps.popleft()
            return len(self._request_timestamps)

    def record_protection_event(
        self,
        *,
        request_id: str,
        policy: str,
        action: str,
        severity: str,
        model: str,
        provider: str,
        agent_id: str,
        task_id: str,
        reason: str,
    ) -> Dict[str, Any]:
        event = {
            "event_id": str(uuid.uuid4()),
            "request_id": request_id,
            "policy": policy,
            "action": action,
            "severity": severity,
            "model": model,
            "provider": provider,
            "agent_id": agent_id,
            "task_id": task_id,
            "reason": reason,
            "created_at": _utc_now_iso(),
        }
        with self._lock:
            if self._ledger is not None:
                try:
                    self._ledger.save_protection_event(event)
                except Exception:
                    logger.error("protection_event_save_failed")
            self._mem_protection_events.insert(0, event)
            del self._mem_protection_events[200:]
        return event

    def list_protection_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.list_protection_events(limit=limit)
                except Exception:
                    logger.error("protection_event_list_failed")
            return list(self._mem_protection_events[:limit])

    # ------------------------------------------------------------------
    # Usage spike & budget alert tracking
    # ------------------------------------------------------------------

    def observe_completed_usage(
        self,
        *,
        request_id: str,
        model: str,
        provider: str,
        total_tokens: int,
        agent_id: str,
        task_id: str,
        budget_utilization_pct: float,
        budget_limit: int,
        budget_consumed: int,
    ) -> None:
        with self._lock:
            # Abnormal token usage spike detection (needs baseline of >= 3 prior calls)
            if len(self._recent_token_counts) >= 3:
                avg_tokens = sum(self._recent_token_counts) / len(self._recent_token_counts)
                mult = self._protection_cfg.abnormal_spike_multiplier
                if avg_tokens > 0 and total_tokens >= avg_tokens * mult:
                    reason = (
                        f"Abnormal token spike detected: {total_tokens} tokens vs "
                        f"rolling avg {avg_tokens:.1f} ({total_tokens / avg_tokens:.1f}x, threshold {mult:.1f}x)."
                    )
                    self.record_protection_event(
                        request_id=request_id,
                        policy="abnormal_usage_spike",
                        action="warned",
                        severity="medium",
                        model=model,
                        provider=provider,
                        agent_id=agent_id,
                        task_id=task_id,
                        reason=reason,
                    )
                    self.emit_alert(
                        dedup_key=f"token:spike:{model}",
                        category="token",
                        severity="medium",
                        title=f"Abnormal Token Spike on {model}",
                        description=reason,
                        source="runtime_monitor",
                    )

            self._recent_token_counts.append(total_tokens)

            # Budget threshold warning alerts (>= 75% warning, >= 90% critical)
            if budget_utilization_pct >= 90.0:
                self.emit_alert(
                    dedup_key="budget:threshold:global:90",
                    category="budget",
                    severity="critical",
                    title="Global Token Budget >= 90%",
                    description=(
                        f"Global consumption reached {budget_consumed:,} / {budget_limit:,} tokens "
                        f"({budget_utilization_pct:.1f}%)."
                    ),
                    source="budget_guardian",
                )
                self.record_budget_history(
                    event_type="threshold_warning",
                    scope="global",
                    consumed_tokens=budget_consumed,
                    limit_tokens=budget_limit,
                    utilization_pct=budget_utilization_pct,
                    detail="Global budget utilization crossed 90% threshold.",
                )
            elif budget_utilization_pct >= 75.0:
                self.emit_alert(
                    dedup_key="budget:threshold:global:75",
                    category="budget",
                    severity="high",
                    title="Global Token Budget >= 75%",
                    description=(
                        f"Global consumption reached {budget_consumed:,} / {budget_limit:,} tokens "
                        f"({budget_utilization_pct:.1f}%)."
                    ),
                    source="budget_guardian",
                )

    def record_budget_history(
        self,
        *,
        event_type: str,
        scope: str,
        consumed_tokens: int,
        limit_tokens: int,
        utilization_pct: float,
        detail: str,
    ) -> Dict[str, Any]:
        entry = {
            "event_id": str(uuid.uuid4()),
            "event_type": event_type,
            "scope": scope,
            "consumed_tokens": consumed_tokens,
            "limit_tokens": limit_tokens,
            "utilization_pct": round(utilization_pct, 2),
            "detail": detail,
            "created_at": _utc_now_iso(),
        }
        with self._lock:
            if self._ledger is not None:
                try:
                    self._ledger.save_budget_history(entry)
                except Exception:
                    logger.error("budget_history_save_failed")
            self._mem_budget_history.insert(0, entry)
            del self._mem_budget_history[200:]
        return entry

    def list_budget_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.list_budget_history(limit=limit)
                except Exception:
                    logger.error("budget_history_list_failed")
            return list(self._mem_budget_history[:limit])

    # ------------------------------------------------------------------
    # Loop Detection (structural hash only — zero prompt content stored)
    # ------------------------------------------------------------------

    @property
    def loop_config(self) -> LoopPolicyConfig:
        with self._lock:
            return self._loop_cfg

    def update_loop_config(
        self, *, threshold: int, window_seconds: int, failure_threshold: int
    ) -> LoopPolicyConfig:
        if threshold < 2:
            raise ValueError("threshold must be >= 2")
        if window_seconds < 1:
            raise ValueError("window_seconds must be >= 1")
        if failure_threshold < 2:
            raise ValueError("failure_threshold must be >= 2")
        now = _utc_now_iso()
        cfg = LoopPolicyConfig(
            threshold=threshold,
            window_seconds=window_seconds,
            failure_threshold=failure_threshold,
            updated_at=now,
        )
        with self._lock:
            self._loop_cfg = cfg
            self._detectors.clear()
            if self._ledger is not None:
                self._ledger.save_loop_config(
                    threshold=threshold,
                    window_seconds=window_seconds,
                    failure_threshold=failure_threshold,
                    updated_at=now,
                )
        return cfg

    def observe_request_for_loop(
        self,
        *,
        request_id: str,
        model: str,
        provider: str,
        agent_id: str,
        task_id: str,
        messages_count: int,
        message_fingerprint: str,
        outcome: Outcome,
        action_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Record a structural action event and run Milestone 6 LoopDetector.

        Returns the saved loop event dict if a loop or repeated pattern
        is flagged (confirmed or suspected), else None.
        """
        sig_raw = f"{agent_id}:{task_id}:{model}:{messages_count}:{message_fingerprint}"
        sig_hash = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:16]
        act_id = action_id or f"chat:{model}:{sig_hash[:8]}"

        with self._lock:
            cfg = self._loop_cfg
            key = (agent_id, task_id)
            detector = self._detectors.get(key)
            if detector is None:
                detector = LoopDetector(
                    threshold=cfg.threshold,
                    window_seconds=cfg.window_seconds,
                    failure_threshold=cfg.failure_threshold,
                )
                self._detectors[key] = detector

            detector.record(ActionEvent(action_id=act_id, outcome=outcome))
            result = detector.detect()

            # Flag confirmed loops (detected=True) AND suspected pre-warn patterns (repetition_count >= 2)
            if not result.detected and result.repetition_count < 2:
                return None

            severity = "confirmed" if result.detected else "suspected"
            now = _utc_now_iso()
            event = {
                "event_id": str(uuid.uuid4()),
                "signature_hash": sig_hash,
                "action_id": act_id,
                "outcome": outcome.value,
                "model": model,
                "provider": provider,
                "agent_id": agent_id,
                "task_id": task_id,
                "repetition_count": result.repetition_count,
                "confidence": result.confidence,
                "severity": severity,
                "status": "active",
                "reason": result.reason,
                "recommended_action": result.recommended_action.value,
                "evidence": {
                    "request_id": request_id,
                    "signature_hash": sig_hash,
                    "window_seconds": cfg.window_seconds,
                    "threshold": cfg.threshold,
                    "failure_threshold": cfg.failure_threshold,
                    "messages_count": messages_count,
                },
                "detected_at": now,
                "updated_at": now,
            }
            if self._ledger is not None:
                try:
                    self._ledger.save_loop_event(event)
                except Exception:
                    logger.error("loop_event_save_failed")
            self._mem_loop_events.insert(0, event)
            del self._mem_loop_events[200:]

            if result.detected:
                self.emit_alert(
                    dedup_key=f"loop:{agent_id}:{sig_hash}",
                    category="loop",
                    severity="critical" if result.recommended_action.value == "abort" else "high",
                    title=f"Agent Loop Detected ({agent_id})",
                    description=result.reason,
                    source="loop_detector",
                )
            return event

    def list_loop_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.list_loop_events(limit=limit)
                except Exception:
                    logger.error("loop_event_list_failed")
            return list(self._mem_loop_events[:limit])

    def get_loop_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.get_loop_event(event_id)
                except Exception:
                    logger.error("loop_event_get_failed")
            return next((e for e in self._mem_loop_events if e.get("event_id") == event_id), None)

    def update_loop_status(self, event_id: str, status: str) -> bool:
        now = _utc_now_iso()
        with self._lock:
            updated = False
            if self._ledger is not None:
                updated = self._ledger.update_loop_status(event_id, status, now)
            for ev in self._mem_loop_events:
                if ev["event_id"] == event_id:
                    ev["status"] = status
                    ev["updated_at"] = now
                    updated = True
            return updated

    # ------------------------------------------------------------------
    # System Alerts (deduplicated)
    # ------------------------------------------------------------------

    def emit_alert(
        self,
        *,
        dedup_key: str,
        category: str,
        severity: str,
        title: str,
        description: str,
        source: str,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        alert = {
            "alert_id": str(uuid.uuid4()),
            "dedup_key": dedup_key,
            "category": category,
            "severity": severity,
            "title": title,
            "description": description,
            "source": source,
            "read": False,
            "acknowledged": False,
            "occurrence_count": 1,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.upsert_alert(alert)
                except Exception:
                    logger.error("alert_upsert_failed")
            existing = self._mem_alerts.get(dedup_key)
            if existing:
                existing["description"] = description
                existing["severity"] = severity
                existing["occurrence_count"] += 1
                existing["updated_at"] = now
                existing["read"] = False
                return dict(existing)
            self._mem_alerts[dedup_key] = alert
            return dict(alert)

    def list_alerts(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.list_alerts(limit=limit)
                except Exception:
                    logger.error("alert_list_failed")
            items = list(self._mem_alerts.values())
            items.sort(key=lambda a: a["updated_at"], reverse=True)
            return items[:limit]

    def update_alert(
        self, alert_id: str, *, read: Optional[bool] = None, acknowledged: Optional[bool] = None
    ) -> bool:
        now = _utc_now_iso()
        with self._lock:
            updated = False
            if self._ledger is not None:
                updated = self._ledger.update_alert(
                    alert_id, read=read, acknowledged=acknowledged, updated_at=now
                )
            for a in self._mem_alerts.values():
                if a["alert_id"] == alert_id:
                    if read is not None:
                        a["read"] = read
                    if acknowledged is not None:
                        a["acknowledged"] = acknowledged
                    a["updated_at"] = now
                    updated = True
            return updated

    def mark_all_alerts_read(self) -> int:
        now = _utc_now_iso()
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.mark_all_alerts_read(now)
                except Exception:
                    logger.error("alert_mark_all_read_failed")
            count = 0
            for a in self._mem_alerts.values():
                if not a["read"]:
                    a["read"] = True
                    a["updated_at"] = now
                    count += 1
            return count

    # ------------------------------------------------------------------
    # Configurable Pricing Registry (never invents real provider charges)
    # ------------------------------------------------------------------

    def get_pricing_table(self) -> List[Dict[str, Any]]:
        from app.engines.cost import GEMINI_PRICING_LABEL, PRICING_REGISTRY

        with self._lock:
            table: Dict[str, Dict[str, Any]] = {}
            for model_name, entry in PRICING_REGISTRY.items():
                is_mock_model = model_name == "mock-v1"
                is_ollama_model = model_name == "ollama-local"
                is_gemini_model = model_name.startswith("gemini-")
                table[model_name] = {
                    "model": model_name,
                    "provider": (
                        "mock-provider"
                        if is_mock_model
                        else (
                            "ollama"
                            if is_ollama_model
                            else ("gemini" if is_gemini_model else "configured")
                        )
                    ),
                    "input_per_million": str(entry.input_per_million),
                    "output_per_million": str(entry.output_per_million),
                    "currency": "USD",
                    "is_simulated": is_mock_model,
                    "label": (
                        "Default mock pricing (simulated)"
                        if is_mock_model
                        else (
                            "Local Ollama inference ($0 API cost)"
                            if is_ollama_model
                            else (GEMINI_PRICING_LABEL if is_gemini_model else "Registry default")
                        )
                    ),
                    "updated_at": "",
                }
            for model_name, override in self._pricing_overrides.items():
                table[model_name] = dict(override)
            return sorted(table.values(), key=lambda x: x["model"])

    def get_effective_pricing_registry(self) -> Dict[str, Any]:
        from app.engines.cost import PRICING_REGISTRY, PricingEntry

        with self._lock:
            registry = dict(PRICING_REGISTRY)
            for model_name, entry in self._pricing_overrides.items():
                registry[model_name] = PricingEntry(
                    input_per_million=Decimal(entry["input_per_million"]),
                    output_per_million=Decimal(entry["output_per_million"]),
                )
            return registry

    def upsert_pricing(
        self,
        *,
        model: str,
        provider: str,
        input_per_million: Decimal,
        output_per_million: Decimal,
        label: str = "Configured estimate",
    ) -> Dict[str, Any]:
        from app.engines.cost import PricingEntry

        # Validate via PricingEntry
        PricingEntry(input_per_million=input_per_million, output_per_million=output_per_million)
        is_sim = input_per_million == Decimal("0") and output_per_million == Decimal("0")
        entry = {
            "model": model.strip(),
            "provider": provider.strip(),
            "input_per_million": str(input_per_million),
            "output_per_million": str(output_per_million),
            "currency": "USD",
            "is_simulated": is_sim,
            "label": label.strip() or "Configured estimate",
            "updated_at": _utc_now_iso(),
        }
        with self._lock:
            self._pricing_overrides[entry["model"]] = entry
            if self._ledger is not None:
                self._ledger.save_pricing_entry(entry)
        return entry

    # ------------------------------------------------------------------
    # Real Optimization Runs (Before vs After comparison)
    # ------------------------------------------------------------------

    def record_optimization_run(
        self,
        *,
        request_id: str,
        model: str,
        provider: str,
        original_tokens: int,
        optimized_tokens: int,
        tokens_saved: int,
        original_latency_ms: float,
        optimized_latency_ms: float,
        estimated_cost_saved_usd: str,
        status: str,
        rationale: List[str],
    ) -> Dict[str, Any]:
        run = {
            "run_id": str(uuid.uuid4()),
            "request_id": request_id,
            "model": model,
            "provider": provider,
            "original_tokens": original_tokens,
            "optimized_tokens": optimized_tokens,
            "tokens_saved": tokens_saved,
            "original_latency_ms": round(original_latency_ms, 2),
            "optimized_latency_ms": round(optimized_latency_ms, 2),
            "estimated_cost_saved_usd": estimated_cost_saved_usd,
            "status": status,
            "rationale": rationale,
            "created_at": _utc_now_iso(),
        }
        with self._lock:
            if self._ledger is not None:
                try:
                    self._ledger.save_optimization_run(run)
                except Exception:
                    logger.error("optimization_run_save_failed")
            self._mem_optimization_runs.insert(0, run)
            del self._mem_optimization_runs[200:]
        return run

    def list_optimization_runs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            if self._ledger is not None:
                try:
                    return self._ledger.list_optimization_runs(limit=limit)
                except Exception:
                    logger.error("optimization_run_list_failed")
            return list(self._mem_optimization_runs[:limit])


# Shared process-wide singleton attached to LedgerDB during FastAPI lifespan.
runtime_monitor = RuntimeMonitor()
