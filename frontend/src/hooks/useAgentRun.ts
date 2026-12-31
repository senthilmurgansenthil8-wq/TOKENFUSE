import { useCallback, useState } from "react";
import { AgentApiError, runAgent } from "../services/agentApi";
import type { AgentRunRequest, AgentRunResponse } from "../types/agent";

export type AgentRunState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "success"; result: AgentRunResponse }
  | { kind: "error"; error: AgentApiError };

/** Owns the submit lifecycle: idle → loading → success | error. */
export function useAgentRun(baseUrl?: string) {
  const [state, setState] = useState<AgentRunState>({ kind: "idle" });

  const run = useCallback(
    async (request: AgentRunRequest) => {
      setState({ kind: "loading" });
      try {
        const result = await runAgent(request, baseUrl);
        setState({ kind: "success", result });
      } catch (cause) {
        const error =
          cause instanceof AgentApiError
            ? cause
            : new AgentApiError("An unexpected error occurred.", 0);
        setState({ kind: "error", error });
      }
    },
    [baseUrl],
  );

  return { state, run };
}
