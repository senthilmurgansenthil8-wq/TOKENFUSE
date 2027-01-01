import { useState } from "react";
import type { FormEvent } from "react";
import type { AgentRunRequest } from "@/types/agent";

interface AgentTaskFormProps {
  submitting: boolean;
  onSubmit: (request: AgentRunRequest) => void;
}

const labelClass = "block text-[10px] uppercase tracking-wider text-[#A1A1AA]";
const inputClass =
  "mt-1 w-full rounded-lg border border-white/10 bg-[#0A0A0A] px-3 py-2 text-sm text-white placeholder:text-[#52525B] focus:border-[#00A3FE]/60 focus:outline-none";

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
  const [model, setModel] = useState("mock-v1");
  const [formError, setFormError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!task.trim()) {
      setFormError("Please describe a task before running the agent.");
      return;
    }
    setFormError(null);
    const request: AgentRunRequest = { task: task.trim(), model };
    if (agentId.trim()) request.agent_id = agentId.trim();
    if (taskId.trim()) request.task_id = taskId.trim();
    if (maxSteps.trim()) request.max_steps = Number.parseInt(maxSteps, 10);
    if (maxRetries.trim()) request.max_retries = Number.parseInt(maxRetries, 10);
    if (defaultTool.trim()) request.default_tool = defaultTool.trim();
    onSubmit(request);
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4" noValidate>
      <div>
        <label htmlFor="agent-task" className={labelClass}>Task</label>
        <textarea
          id="agent-task"
          className={inputClass}
          value={task}
          onChange={(e) => setTask(e.target.value)}
          rows={4}
          placeholder="echo: hello&#10;Explain TOKENFUSE routing"
        />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div>
          <label htmlFor="agent-model" className={labelClass}>Model</label>
          <select
            id="agent-model"
            className={inputClass}
            value={model}
            onChange={(e) => setModel(e.target.value)}
          >
            <option value="mock-v1">mock-v1 (Mock / Dev)</option>
            <option value="ollama-local">ollama-local (Local Ollama, $0 API cost)</option>
          </select>
        </div>
        <div>
          <label htmlFor="agent-id" className={labelClass}>Agent ID (optional)</label>
          <input id="agent-id" className={inputClass} value={agentId} onChange={(e) => setAgentId(e.target.value)} />
        </div>
        <div>
          <label htmlFor="task-id" className={labelClass}>Task ID (optional)</label>
          <input id="task-id" className={inputClass} value={taskId} onChange={(e) => setTaskId(e.target.value)} />
        </div>
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div>
          <label htmlFor="max-steps" className={labelClass}>Max steps (optional)</label>
          <input
            id="max-steps"
            className={inputClass}
            type="number"
            min={1}
            max={100}
            value={maxSteps}
            onChange={(e) => setMaxSteps(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="max-retries" className={labelClass}>Max retries (optional)</label>
          <input
            id="max-retries"
            className={inputClass}
            type="number"
            min={0}
            max={10}
            value={maxRetries}
            onChange={(e) => setMaxRetries(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="default-tool" className={labelClass}>Default tool (optional)</label>
          <input
            id="default-tool"
            className={inputClass}
            value={defaultTool}
            onChange={(e) => setDefaultTool(e.target.value)}
            placeholder="e.g. upper"
          />
        </div>
      </div>
      {formError && (
        <p role="alert" className="text-sm text-[#F87171]">
          {formError}
        </p>
      )}
      <button
        type="submit"
        disabled={submitting}
        className="rounded-lg bg-[#00A3FE] px-5 py-2 text-sm font-semibold text-black transition hover:bg-[#38BDF8] disabled:cursor-not-allowed disabled:opacity-50"
      >
        {submitting ? "Running agent…" : "Run agent"}
      </button>
    </form>
  );
}
