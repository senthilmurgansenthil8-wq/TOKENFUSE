"""
Configuration for the in-process autonomous agent (Phase 2).

The backend gateway remains the only owner of token budgets, circuit
breaking, loop detection and context optimization.  This config only
bounds the agent's own planning/execution behaviour: how many steps it
may attempt, how many retries it may make per step, and which
(model, max_tokens) it asks the gateway for.

Only ``mock-v1`` is available in this repository; there is no real
vendor LLM support and this module does not invent any.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentConfig:
    """
    Bounded, validated agent settings.

    Fields
    ------
    agent_id:
        Default identity used when a run does not supply one.
    max_steps:
        Hard upper bound on subtasks executed in a single run.  Must be >= 1.
    max_retries:
        Retries per subtask after the first attempt (so a step is attempted
        at most ``max_retries + 1`` times).  Must be >= 0 — retries are
        always bounded, never infinite.
    model / max_tokens:
        Passed through to the gateway for LLM steps.  ``model`` defaults to
        ``mock-v1``, the only provider registered in this codebase.
    throttle_delay_seconds:
        Fallback delay used when a THROTTLE effect carries no explicit
        ``throttle_delay_seconds``.  Must be >= 0.
    """

    agent_id: str = "agent-1"
    max_steps: int = 10
    max_retries: int = 2
    model: str = "mock-v1"
    max_tokens: int = 256
    throttle_delay_seconds: float = 1.0

    def __post_init__(self) -> None:
        if not self.agent_id or not isinstance(self.agent_id, str):
            raise ValueError("agent_id must be a non-empty string")
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if not self.model or not isinstance(self.model, str):
            raise ValueError("model must be a non-empty string")
        if self.max_tokens < 1:
            raise ValueError("max_tokens must be >= 1")
        if self.throttle_delay_seconds < 0:
            raise ValueError("throttle_delay_seconds must be >= 0")
