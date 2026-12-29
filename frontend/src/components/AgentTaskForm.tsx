import { useState } from "react";
import type { FormEvent } from "react";
import type { AgentRunRequest } from "../types/agent";

interface AgentTaskFormProps {
  submitting: boolean;
  onSubmit: (request: AgentRunRequest) => void;
}

/**
 * Task submission form. Optional numeric/id fields are omitted from the
 * request when left blank so backend defaults apply. Client-side blank
 * task check mirrors backend validation (422) for instant feedback.
 */
export function AgentTaskForm({ submitting, onSubmit }: AgentTaskFormProps) {
  const [task, setTask] = useState("");
  const [agentId, setAgentId] = useState("");
  const [taskId, setTaskId] = useState("");
  const [maxSteps, setMaxSteps] = useState("");
  const [maxRetries, setMaxRetries] = useState("");
  const [defaultTool, setDefaultTool] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!task.trim()) {
      setFormError("Please describe a task before running the agent.");
      return;
    }
    setFormError(null);
    const request: AgentRunRequest = { task: task.trim(), model: "mock-v1" };
    if (agentId.trim()) request.agent_id = agentId.trim();
    if (taskId.trim()) request.task_id = taskId.trim();
    if (maxSteps.trim()) request.max_steps = Number.parseInt(maxSteps, 10);
    if (maxRetries.trim()) request.max_retries = Number.parseInt(maxRetries, 10);
    if (defaultTool.trim()) request.default_tool = defaultTool.trim();
    onSubmit(request);
  };

  return (
    <form onSubmit={handleSubmit} className="agent-form" noValidate>
      <label htmlFor="agent-task">Task</label>
      <textarea
        id="agent-task"
        value={task}
        onChange={(e) => setTask(e.target.value)}
        rows={4}
        placeholder="echo: hello&#10;Explain TOKENFUSE routing"
      />
      <div className="form-row">
        <div>
          <label htmlFor="agent-id">Agent ID (optional)</label>
          <input id="agent-id" value={agentId} onChange={(e) => setAgentId(e.target.value)} />
        </div>
        <div>
          <label htmlFor="task-id">Task ID (optional)</label>
          <input id="task-id" value={taskId} onChange={(e) => setTaskId(e.target.value)} />
        </div>
      </div>
      <div className="form-row">
        <div>
          <label htmlFor="max-steps">Max steps (optional)</label>
          <input
            id="max-steps"
            type="number"
            min={1}
            max={100}
            value={maxSteps}
            onChange={(e) => setMaxSteps(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="max-retries">Max retries (optional)</label>
          <input
            id="max-retries"
            type="number"
            min={0}
            max={10}
            value={maxRetries}
            onChange={(e) => setMaxRetries(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="default-tool">Default tool (optional)</label>
          <input
            id="default-tool"
            value={defaultTool}
            onChange={(e) => setDefaultTool(e.target.value)}
            placeholder="e.g. upper"
          />
        </div>
      </div>
      {formError && (
        <p role="alert" className="error-text">
          {formError}
        </p>
      )}
      <button type="submit" disabled={submitting}>
        {submitting ? "Running agent…" : "Run agent"}
      </button>
    </form>
  );
}
