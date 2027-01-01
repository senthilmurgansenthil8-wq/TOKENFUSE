import { getApiBaseUrl, getSessionApiToken } from "./apiClient";
import { API_ENDPOINTS } from "./config";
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
  baseUrl: string = getApiBaseUrl(),
  fetchFn: typeof fetch = fetch,
): Promise<AgentRunResponse> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getSessionApiToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  let response: Response;
  try {
    response = await fetchFn(`${baseUrl}${API_ENDPOINTS.agentRuns}`, {
      method: "POST",
      headers,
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
    let detailMessage: string | undefined;
    try {
      const body = (await response.json()) as { detail?: unknown; message?: string };
      fieldErrors = parseFieldErrors(body?.detail);
      if (typeof body?.detail === "string" && body.detail.trim()) {
        detailMessage = body.detail.trim();
      } else if (typeof body?.message === "string" && body.message.trim()) {
        detailMessage = body.message.trim();
      }
    } catch {
      // Non-JSON error body — fall through with status-only error.
    }
    if (response.status === 422) {
      throw new AgentApiError("Please fix the highlighted fields.", 422, fieldErrors);
    }
    if (response.status === 401 || response.status === 403) {
      throw new AgentApiError(
        detailMessage || "Authentication required (HTTP 401). Please sign in first.",
        response.status,
        fieldErrors,
      );
    }
    throw new AgentApiError(
      detailMessage || "The server encountered an unexpected error. Please try again later.",
      response.status,
      fieldErrors,
    );
  }

  return (await response.json()) as AgentRunResponse;
}
