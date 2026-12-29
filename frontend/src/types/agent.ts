/**
 * TypeScript mirrors of the backend Pydantic contracts for
 * POST /api/v1/agent/runs (backend/app/models.py, Phase 6).
 * Field names/types must stay in sync with AgentRunRequest /
 * AgentRunResponse — no fields are invented here.
 */

export interface AgentRunRequest {
  task: string;
  agent_id?: string | null;
  task_id?: string | null;
  model?: string;
  max_tokens?: number;
  max_steps?: number | null;
  max_retries?: number | null;
  default_tool?: string | null;
}

export type AgentRunStatus = "completed" | "failed" | "stopped";

/** Backend decision values (Decision enum), when recorded on a step. */
export type AgentDecision =
  | "allow"
  | "optimize"
  | "nudge"
  | "throttle"
  | "recover"
  | "trip";

export interface AgentStep {
  subtask_id: string;
  description: string;
  tool_name: string | null;
  attempts: number;
  success: boolean;
  output: string | null;
  error: string | null;
  decision: AgentDecision | null;
  /** "gateway_blocked" (authoritative) | "derived_from_signals" | null */
  decision_source: string | null;
  attempt_errors: string[];
}

export type SubTaskStatus = "pending" | "running" | "completed" | "failed";

export interface AgentSubTask {
  id: string;
  description: string;
  tool_name: string | null;
  status: SubTaskStatus;
  attempts: number;
  result: string | null;
  error: string | null;
}

export interface AgentPlan {
  task: string;
  progress: number;
  subtasks: AgentSubTask[];
}

export interface AgentRunResponse {
  agent_id: string;
  task_id: string;
  status: AgentRunStatus;
  progress: number;
  outputs: string[];
  warnings: string[];
  reason: string;
  history: AgentStep[];
  steps: AgentSubTask[];
  plan: AgentPlan;
}
