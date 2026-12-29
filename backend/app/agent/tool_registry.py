"""
Explicit tool registration and safe dispatch for the autonomous agent.

Tools are plain callables taking a single ``dict`` of arguments and
returning a value.  Dispatch never raises for tool failures (including
unknown tool names): it returns a structured ``ToolResult`` so the agent
can record the outcome, apply bounded retries, and report the failure.
Registration is explicit — nothing is auto-discovered.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

ToolFn = Callable[[Dict[str, Any]], Any]


@dataclass(frozen=True)
class ToolResult:
    """Structured outcome of one tool dispatch."""

    tool_name: str
    success: bool
    output: Any = None
    error: Optional[str] = None

    @property
    def output_text(self) -> str:
        return "" if self.output is None else str(self.output)


class ToolRegistry:
    """Registry of named tools with safe (non-throwing) dispatch."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolFn] = {}

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, name: str, fn: ToolFn) -> None:
        """Register *fn* under *name*.  Raises ValueError on bad input."""
        if not name or not isinstance(name, str):
            raise ValueError("tool name must be a non-empty string")
        if not callable(fn):
            raise ValueError("tool function must be callable")
        if name in self._tools:
            raise ValueError(f"tool '{name}' is already registered")
        self._tools[name] = fn

    def has(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> Optional[ToolFn]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def dispatch(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> ToolResult:
        """
        Invoke tool *name* with *arguments* (default {}).

        Returns ToolResult(success=True, output=...) on success and a
        structured failure (unknown tool, or tool raised) otherwise.
        This method does not raise for tool-level failures.
        """
        args = dict(arguments or {})
        fn = self._tools.get(name)
        if fn is None:
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"unknown tool '{name}'",
            )
        try:
            output = fn(args)
        except Exception as exc:  # tool failure -> structured result
            return ToolResult(
                tool_name=name,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
            )
        return ToolResult(tool_name=name, success=True, output=output)

    # ------------------------------------------------------------------
    # Deterministic mock tools (testing only)
    # ------------------------------------------------------------------

    @classmethod
    def with_mock_tools(cls) -> "ToolRegistry":
        """Registry pre-loaded with a small deterministic mock tool set."""
        registry = cls()
        registry.register("echo", _mock_echo)
        registry.register("upper", _mock_upper)
        registry.register("always_fail", _mock_always_fail)
        registry.register("flaky", _make_flaky_tool(fail_first=1))
        return registry


def _input_text(arguments: Dict[str, Any]) -> str:
    """Text argument: explicit 'text'/'input' wins, else the description."""
    for key in ("text", "input", "description"):
        value = arguments.get(key)
        if value is not None:
            return str(value)
    return ""


def _mock_echo(arguments: Dict[str, Any]) -> str:
    return _input_text(arguments)


def _mock_upper(arguments: Dict[str, Any]) -> str:
    return _input_text(arguments).upper()


def _mock_always_fail(arguments: Dict[str, Any]) -> Any:
    raise RuntimeError("mock tool always fails")


def _make_flaky_tool(fail_first: int = 1) -> ToolFn:
    """Tool that fails its first *fail_first* calls, then echoes input."""
    state = {"calls": 0}

    def _flaky(arguments: Dict[str, Any]) -> str:
        state["calls"] += 1
        if state["calls"] <= fail_first:
            raise RuntimeError("mock flaky tool failure")
        return _input_text(arguments)

    return _flaky


def create_mock_registry() -> ToolRegistry:
    """Factory alias for ToolRegistry.with_mock_tools()."""
    return ToolRegistry.with_mock_tools()
