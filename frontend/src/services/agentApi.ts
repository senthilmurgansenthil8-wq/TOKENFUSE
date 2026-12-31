import { API_ENDPOINTS, ENV_CONFIG } from "./config";
import type { AgentRunRequest, AgentRunResponse } from "@/types/agent";

/** Error carrying HTTP status + parsed 422 field errors when available. */
export class AgentApiError extends Error {
  readonly status: number;
  readonly fieldErrors: string[];

  constructor(message: string, status: number, fieldErrors: string[] = []) {
    super(message);
    this.name = "AgentApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

function parseFieldErrors(detail: unknown): string[] {
  if (!Array.isArray(detail)) return [];
  const errors: string[] = [];
  for (const item of detail) {
    if (item && typeof item === "object") {
      const loc = (item as { loc?: unknown[] }).loc;
      const msg = (item as { msg?: unknown }).msg;
      const field = Array.isArray(loc) ? loc.join(".") : "request";
      errors.push(`${field}: ${typeof msg === "string" ? msg : "Invalid value"}`);
    }
  }
  return errors;
}

/**
 * Submit a task to POST /api/v1/agent/runs.
 * `baseUrl` empty = same-origin (Vite dev proxy or same-host deployment);
 * otherwise it is the backend origin (e.g. from VITE_API_BASE_URL).
 * Throws AgentApiError on HTTP errors (422 with field errors, 500 generic)
 * and on network failure.
 */
export async function runAgent(
  request: AgentRunRequest,
  baseUrl: string = ENV_CONFIG.apiBaseUrl,
  fetchFn: typeof fetch = fetch,
): Promise<AgentRunResponse> {
  let response: Response;
  try {
    response = await fetchFn(`${baseUrl}${API_ENDPOINTS.agentRuns}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
  } catch (cause) {
    throw new AgentApiError(
      `Could not reach the TOKENFUSE backend. ${cause instanceof Error ? cause.message : ""}`.trim(),
      0,
    );
  }

  if (!response.ok) {
    let fieldErrors: string[] = [];
    try {
      const body = (await response.json()) as { detail?: unknown };
      fieldErrors = parseFieldErrors(body?.detail);
    } catch {
      // Non-JSON error body — fall through with status-only error.
    }
    if (response.status === 422) {
      throw new AgentApiError("Please fix the highlighted fields.", 422, fieldErrors);
    }
    throw new AgentApiError(
      "The server encountered an unexpected error. Please try again later.",
      response.status,
      fieldErrors,
    );
  }

  return (await response.json()) as AgentRunResponse;
}
