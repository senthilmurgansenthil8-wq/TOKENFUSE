import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AgentResult } from "./AgentResult";
import type { AgentRunResponse } from "../types/agent";

const COMPLETED: AgentRunResponse = {
  agent_id: "a1",
  task_id: "t1",
  status: "completed",
  progress: 1,
  outputs: ["hello", "llm answer"],
  warnings: ["NUDGE on step-2: approaching thresholds"],
  reason: "",
  history: [
    {
      subtask_id: "step-1",
      description: "hello",
      tool_name: "echo",
      attempts: 1,
      success: true,
      output: "hello",
      error: null,
      decision: null,
      decision_source: null,
      attempt_errors: [],
    },
    {
      subtask_id: "step-2",
      description: "Explain routing",
      tool_name: null,
      attempts: 2,
      success: true,
      output: "llm answer",
      error: null,
      decision: "nudge",
      decision_source: "derived_from_signals",
      attempt_errors: ["Throttling: slow down"],
    },
  ],
  steps: [
    { id: "step-1", description: "hello", tool_name: "echo", status: "completed", attempts: 1, result: "hello", error: null },
    { id: "step-2", description: "Explain routing", tool_name: null, status: "completed", attempts: 2, result: "llm answer", error: null },
  ],
  plan: { task: "echo: hello", progress: 1, subtasks: [] },
};

const STOPPED: AgentRunResponse = {
  ...COMPLETED,
  status: "stopped",
  progress: 0,
  outputs: [],
  warnings: [],
  reason: "Execution blocked: critical runtime signal tripped the circuit.",
  history: [
    {
      subtask_id: "step-1",
      description: "hello",
      tool_name: "echo",
      attempts: 0,
      success: false,
      output: null,
      error: "Execution blocked: critical runtime signal tripped the circuit.",
      decision: "trip",
      decision_source: "derived_from_signals",
      attempt_errors: [],
    },
  ],
  steps: [
    { id: "step-1", description: "hello", tool_name: "echo", status: "failed", attempts: 0, result: null, error: "blocked" },
    { id: "step-2", description: "Explain routing", tool_name: null, status: "pending", attempts: 0, result: null, error: null },
  ],
};

describe("AgentResult", () => {
  it("renders completed run outputs, warnings and history", () => {
    render(<AgentResult result={COMPLETED} />);
    expect(screen.getByText(/Run completed/)).toBeTruthy();
    expect(screen.getAllByText("hello").length).toBeGreaterThan(0);
    expect(screen.getAllByText("llm answer").length).toBeGreaterThan(0);
    expect(screen.getByText(/NUDGE on step-2/)).toBeTruthy();
    expect(screen.getByText(/1 attempt error/)).toBeTruthy();
    expect(screen.getByText(/100% complete/)).toBeTruthy();
  });

  it("renders stopped run with reason and pending steps", () => {
    render(<AgentResult result={STOPPED} />);
    expect(screen.getByText(/Run stopped/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("tripped the circuit");
    expect(screen.getByText(/pending/)).toBeTruthy();
    expect(screen.getByText(/No successful step outputs/)).toBeTruthy();
  });
});
