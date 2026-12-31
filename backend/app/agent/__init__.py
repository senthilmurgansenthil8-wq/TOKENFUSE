"""
TOKENFUSE autonomous agent (Phase 2).

In-process agent that plans a task into subtasks and executes them via
registered tools and gateway LLM calls (mock-v1 only — no real vendor
provider exists in this codebase).  The backend retains ownership of
budgets, circuit breaking, loop detection, interventions and context
optimization; this package only coordinates steps and applies the
backend's decisions.
"""

from app.agent.autonomous_agent import (
    AgentRunResult,
    AgentRunStatus,
    AgentStepRecord,
    AutonomousAgent,
)
from app.agent.config import AgentConfig
from app.agent.gateway_adapter import AgentGatewayAdapter, GatewayAdapter
from app.agent.runtime_decisions import (
    DECISION_SOURCE_DERIVED,
    DECISION_SOURCE_GATEWAY_BLOCKED,
    AgentAction,
    RuntimeEffect,
    effect_from_decision_result,
    effect_from_exception,
    effect_from_intervention,
    effect_from_loop_result,
    effect_from_signals,
)
from app.agent.task_planner import (
    SubTask,
    SubTaskStatus,
    TaskPlan,
    TaskPlanner,
)
from app.agent.tool_registry import ToolRegistry, ToolResult, create_mock_registry

__all__ = [
    "DECISION_SOURCE_DERIVED",
    "DECISION_SOURCE_GATEWAY_BLOCKED",
    "AgentAction",
    "AgentConfig",
    "AgentGatewayAdapter",
    "AgentRunResult",
    "AgentRunStatus",
    "AgentStepRecord",
    "AutonomousAgent",
    "GatewayAdapter",
    "RuntimeEffect",
    "SubTask",
    "SubTaskStatus",
    "TaskPlan",
    "TaskPlanner",
    "ToolRegistry",
    "ToolResult",
    "create_mock_registry",
    "effect_from_decision_result",
    "effect_from_exception",
    "effect_from_intervention",
    "effect_from_loop_result",
    "effect_from_signals",
]
