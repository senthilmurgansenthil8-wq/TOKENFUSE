import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import type { AgentRunResponse } from "./types/agent";

const RESULT: AgentRunResponse = {
  agent_id: "agent-1",
  task_id: "task-xyz",
  status: "completed",
  progress: 1,
  outputs: ["hello"],
  warnings: [],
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
  ],
  steps: [
    { id: "step-1", description: "hello", tool_name: "echo", status: "completed", attempts: 1, result: "hello", error: null },
  ],
  plan: { task: "echo: hello", progress: 1, subtasks: [] },
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App agent flow", () => {
  it("shows loading state then the result after submit", async () => {
    let resolveFetch: (r: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      resolveFetch = resolve;
    });
    const fetchFn = vi.fn(() => pending);
    vi.stubGlobal("fetch", fetchFn);

    render(<App />);
    fireEvent.change(screen.getByLabelText("Task"), { target: { value: "echo: hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Run agent" }));

    expect(screen.getByRole("status").textContent).toContain("Agent is running");
    expect((screen.getByRole("button", { name: /Running agent/ }) as HTMLButtonElement).disabled).toBe(true);

    resolveFetch(
      new Response(JSON.stringify(RESULT), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    expect(await screen.findByText(/Run completed/)).toBeTruthy();
    expect(screen.getAllByText("hello").length).toBeGreaterThan(0);
    const [, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body)).task).toBe("echo: hello");
  });

  it("rejects a blank task client-side without calling the API", async () => {
    const fetchFn = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchFn);
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Run agent" }));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("describe a task"),
    );
    expect(fetchFn).not.toHaveBeenCalled();
  });

  it("shows server 422 field errors", async () => {
    const fetchFn = vi.fn(async () =>
      new Response(
        JSON.stringify({ detail: [{ loc: ["body", "max_steps"], msg: "Input should be greater than or equal to 1" }] }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchFn);
    render(<App />);
    fireEvent.change(screen.getByLabelText("Task"), { target: { value: "echo: hi" } });
    fireEvent.change(screen.getByLabelText(/Max steps/), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Run agent" }));
    expect(await screen.findByText(/body.max_steps/)).toBeTruthy();
  });
});
