import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentApiError, runAgent } from "./agentApi";
import { setSessionApiToken } from "./apiClient";
import type { AgentRunResponse } from "../types/agent";

const RESULT: AgentRunResponse = {
  agent_id: "a1",
  task_id: "t1",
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
    {
      id: "step-1",
      description: "hello",
      tool_name: "echo",
      status: "completed",
      attempts: 1,
      result: "hello",
      error: null,
    },
  ],
  plan: {
    task: "echo: hello",
    progress: 1,
    subtasks: [
      {
        id: "step-1",
        description: "hello",
        tool_name: "echo",
        status: "completed",
        attempts: 1,
        result: "hello",
        error: null,
      },
    ],
  },
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("runAgent", () => {
  it("posts to /api/v1/agent/runs and returns the parsed result", async () => {
    const fetchFn = vi.fn(async () => jsonResponse(200, RESULT));
    const result = await runAgent({ task: "echo: hello" }, "", fetchFn as typeof fetch);
    expect(result.status).toBe("completed");
    expect(result.outputs).toEqual(["hello"]);
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/agent/runs");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual(
      expect.objectContaining({ task: "echo: hello" }),
    );
  });

  it("maps 422 detail arrays to field errors", async () => {
    const fetchFn = vi.fn(async () =>
      jsonResponse(422, {
        detail: [{ loc: ["body", "task"], msg: "String should have at least 1 character" }],
      }),
    );
    await expect(
      runAgent({ task: "" }, "", fetchFn as typeof fetch),
    ).rejects.toMatchObject({
      name: "AgentApiError",
      status: 422,
      fieldErrors: ["body.task: String should have at least 1 character"],
    });
  });

  it("maps 500 to a generic AgentApiError", async () => {
    const fetchFn = vi.fn(async () =>
      jsonResponse(500, { detail: "An internal error occurred. Check server logs." }),
    );
    const err = await runAgent({ task: "x" }, "", fetchFn as typeof fetch).catch(
      (e: unknown) => e,
    );
    expect(err).toBeInstanceOf(AgentApiError);
    expect((err as AgentApiError).status).toBe(500);
  });

  it("wraps network failures", async () => {
    const fetchFn = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    await expect(
      runAgent({ task: "x" }, "", fetchFn as typeof fetch),
    ).rejects.toBeInstanceOf(AgentApiError);
  });

  it("attaches Bearer token when session token is set and surfaces 401 detail", async () => {
    setSessionApiToken("test-jwt-token");
    try {
      const okFetch = vi.fn(async () => jsonResponse(200, RESULT));
      await runAgent({ task: "echo: hi" }, "", okFetch as typeof fetch);
      const [, init] = okFetch.mock.calls[0] as unknown as [string, RequestInit];
      expect((init.headers as Record<string, string>).Authorization).toBe("Bearer test-jwt-token");

      const unauthFetch = vi.fn(async () =>
        jsonResponse(401, { detail: "Authentication required. Provide a valid Bearer access token." }),
      );
      await expect(
        runAgent({ task: "echo: hi" }, "", unauthFetch as typeof fetch),
      ).rejects.toMatchObject({
        status: 401,
        message: "Authentication required. Provide a valid Bearer access token.",
      });
    } finally {
      setSessionApiToken(null);
    }
  });
});
