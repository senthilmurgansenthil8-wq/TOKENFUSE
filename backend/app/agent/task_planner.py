"""
Task planning for the autonomous agent.

The planner is deliberately simple and deterministic (no LLM planning —
the only provider here is the mock): a task string is split into an
ordered list of subtasks, each optionally naming a tool explicitly.

Splitting rules
---------------
* Lines (after stripping bullet/number prefixes) are separate subtasks.
* A single line may also use ``;`` or `` then `` as separators.
* ``"<tool>: <text>"`` assigns tool ``<tool>`` to that subtask; the
  special tool name ``llm`` means "handle via the gateway LLM call".
  Without a prefix the subtask uses *default_tool* (None -> LLM step).

Statuses move PENDING -> RUNNING -> COMPLETED | FAILED.  Progress is
completed/total, which the agent reports to the backend loop detector
so legitimate repetition with advancing progress is not flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Union


class SubTaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class SubTask:
    id: str
    description: str
    tool_name: Optional[str] = None
    arguments: Dict[str, object] = field(default_factory=dict)
    status: SubTaskStatus = SubTaskStatus.PENDING
    attempts: int = 0
    result: Optional[str] = None
    error: Optional[str] = None

    @property
    def is_llm_step(self) -> bool:
        return self.tool_name is None or self.tool_name == "llm"


_TOOL_PREFIX_RE = re.compile(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$")
_BULLET_RE = re.compile(r"^(?:[-*•]\s+|\d+[.)]\s+)")


@dataclass
class TaskPlan:
    """Mutable execution state for one planned task."""

    task: str
    subtasks: List[SubTask]

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def next_pending(self) -> Optional[SubTask]:
        for subtask in self.subtasks:
            if subtask.status == SubTaskStatus.PENDING:
                return subtask
        return None

    @property
    def total(self) -> int:
        return len(self.subtasks)

    @property
    def completed_count(self) -> int:
        return sum(1 for s in self.subtasks if s.status == SubTaskStatus.COMPLETED)

    @property
    def failed_count(self) -> int:
        return sum(1 for s in self.subtasks if s.status == SubTaskStatus.FAILED)

    @property
    def progress(self) -> float:
        """Fraction completed in [0.0, 1.0]; 0.0 for an empty plan."""
        if not self.subtasks:
            return 0.0
        return self.completed_count / self.total

    @property
    def is_complete(self) -> bool:
        return self.total > 0 and all(
            s.status in (SubTaskStatus.COMPLETED, SubTaskStatus.FAILED)
            for s in self.subtasks
        )

    def get(self, subtask_id: str) -> SubTask:
        for subtask in self.subtasks:
            if subtask.id == subtask_id:
                return subtask
        raise KeyError(f"unknown subtask '{subtask_id}'")

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    def mark_running(self, subtask_id: str) -> SubTask:
        subtask = self.get(subtask_id)
        subtask.status = SubTaskStatus.RUNNING
        return subtask

    def mark_completed(self, subtask_id: str, result: Optional[str] = None) -> SubTask:
        subtask = self.get(subtask_id)
        subtask.status = SubTaskStatus.COMPLETED
        subtask.result = result
        subtask.error = None
        return subtask

    def mark_failed(self, subtask_id: str, error: str) -> SubTask:
        subtask = self.get(subtask_id)
        subtask.status = SubTaskStatus.FAILED
        subtask.error = error
        return subtask


class TaskPlanner:
    """
    Converts a task description into a TaskPlan.

    ``known_tools`` (Phase 4, Fix 6): only these prefixes are treated
    as tool instructions; any other ``"<Word>: …"`` prefix stays an
    ordinary (LLM) step, so e.g. ``"Research: token costs"`` is not
    misrouted to an unknown tool.  Accepts an iterable of names or a
    zero-argument callable returning names (live registry view); the
    special ``llm`` prefix is always recognised.  ``None`` (default,
    standalone planner with no registry) preserves legacy behaviour
    of recognising any ``"<word>:"`` prefix.  The autonomous agent
    always constructs its planner with the registry's live names.
    """

    def __init__(
        self,
        known_tools: Optional[
            Union[Iterable[str], Callable[[], Iterable[str]]]
        ] = None,
    ) -> None:
        self._known_tools = known_tools

    def _known_tool_names(self) -> Optional[set]:
        if self._known_tools is None:
            return None
        names = (
            self._known_tools()
            if callable(self._known_tools)
            else self._known_tools
        )
        return {str(n) for n in names} | {"llm"}

    def plan(
        self,
        task: str | Sequence[str],
        *,
        default_tool: Optional[str] = None,
    ) -> TaskPlan:
        """
        Build a TaskPlan from a string (or list of step strings).

        Raises ValueError for an empty/whitespace-only task.
        """
        if isinstance(task, str):
            raw_task = task.strip()
            if not raw_task:
                raise ValueError("task must be a non-empty string")
            pieces: List[str] = []
            for line in raw_task.splitlines():
                cleaned = _BULLET_RE.sub("", line.strip()).strip()
                if not cleaned:
                    continue
                # ';' and ' then ' separate steps within a single line.
                for part in re.split(r";|\s+then\s+", cleaned):
                    part = part.strip()
                    if part:
                        pieces.append(part)
            task_text = raw_task
        else:
            pieces = [str(p).strip() for p in task if str(p).strip()]
            if not pieces:
                raise ValueError("task must contain at least one step")
            task_text = "\n".join(pieces)

        if not pieces:
            raise ValueError("task must contain at least one step")

        known = self._known_tool_names()
        subtasks: List[SubTask] = []
        for index, piece in enumerate(pieces, start=1):
            tool_name = default_tool
            description = piece
            match = _TOOL_PREFIX_RE.match(piece)
            if match and (known is None or match.group(1) in known):
                tool_name = match.group(1)
                description = match.group(2).strip() or piece
            subtasks.append(
                SubTask(
                    id=f"step-{index}",
                    description=description,
                    tool_name=tool_name,
                    arguments={"text": description, "description": description},
                )
            )
        return TaskPlan(task=task_text, subtasks=subtasks)
