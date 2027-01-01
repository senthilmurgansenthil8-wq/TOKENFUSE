import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AgentResult } from "@/components/AgentResult";
import { AgentTaskForm } from "@/components/AgentTaskForm";
import { SurfaceCard } from "@/components/cards/SurfaceCard";
import { useAgentRun } from "@/hooks/useAgentRun";
import { ENV_CONFIG } from "@/services/config";
import type { AgentRunRequest, AgentRunResponse } from "@/types/agent";

/**
 * Autonomous agent page: task form + loading/error/result states.
 * Runs execute server-side via POST /api/v1/agent/runs (mock-v1 provider
 * and deterministic mock tools until real providers are integrated).
 */
export function AgentPage() {
  const queryClient = useQueryClient();
  const { state, run } = useAgentRun();
  const [demoResult, setDemoResult] = useState<AgentRunResponse | null>(null);
  const submitting = state.kind === "loading";

  const handleSubmit = async (req: AgentRunRequest) => {
    if (!ENV_CONFIG.hasConfiguredBackend) {
      const lines = req.task
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
      const steps = lines.map((line, idx) => ({
        id: `demo-step-${idx + 1}`,
        description: line,
        tool_name: line.startsWith("echo:") ? "echo" : line.startsWith("upper:") ? "upper" : "demo-llm",
        status: "completed" as const,
        attempts: 1,
        result: line.startsWith("upper:")
          ? line.slice(6).trim().toUpperCase()
          : line.startsWith("echo:")
            ? line.slice(5).trim()
            : `Static Demo Preview (no backend connected): ${line}`,
        error: null,
      }));
      setDemoResult({
        agent_id: req.agent_id || "static-demo-agent",
        task_id: req.task_id || `demo-task-${Date.now()}`,
        status: "completed",
        progress: 1,
        outputs: steps.map((s) => s.result ?? ""),
        warnings: ["Static Demo Mode: simulated locally; connect a live backend to execute POST /api/v1/agent/runs."],
        reason: '',
        history: steps.map((s) => ({
          subtask_id: s.id,
          description: s.description,
          tool_name: s.tool_name,
          attempts: 1,
          success: true,
          output: s.result,
          error: null,
          decision: "allow",
          decision_source: "static-demo",
          attempt_errors: [],
        })),
        steps,
        plan: {
          task: req.task,
          progress: 1,
          subtasks: steps,
        },
      });
      return;
    }
    setDemoResult(null);
    await run(req);
    void queryClient.invalidateQueries({ queryKey: ["telemetry"], refetchType: "all" });
  };

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-xl font-semibold tracking-tight text-white">
          TOKENFUSE Autonomous Agent
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-[#A1A1AA]">
          Submit a task (one step per line; prefix a line with a registered tool
          such as <code className="font-mono text-white">echo:</code> /{" "}
          <code className="font-mono text-white">upper:</code>, or leave it for an LLM
          step through the TOKENFUSE gateway).
        </p>
        {!ENV_CONFIG.hasConfiguredBackend && (
          <p className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
            Static Demo Mode: Connect a live FastAPI backend in Settings to execute{' '}
            <code>POST /api/v1/agent/runs</code>.
          </p>
        )}
      </div>

      <SurfaceCard title="Run agent task" subtitle="POST /api/v1/agent/runs · supports mock-v1 and ollama-local">
        <AgentTaskForm submitting={submitting} onSubmit={handleSubmit} />

        {submitting && (
          <p role="status" className="mt-4 text-sm text-[#A1A1AA]">
            Agent is running — planning and executing steps through the gateway…
          </p>
        )}

        {state.kind === "error" && (
          <section
            role="alert"
            className="mt-4 rounded-lg border border-[#F87171]/30 bg-[#F87171]/10 px-4 py-3 text-sm text-[#F87171]"
          >
            <h2 className="font-semibold">Could not run the agent</h2>
            <p className="mt-1">{state.error.message}</p>
            {state.error.fieldErrors.length > 0 && (
              <ul className="mt-2 list-disc pl-5">
                {state.error.fieldErrors.map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            )}
          </section>
        )}
      </SurfaceCard>

      {state.kind === "success" && (
        <SurfaceCard title="Run result" accentTop>
          <AgentResult result={state.result} />
        </SurfaceCard>
      )}

      {demoResult && (
        <SurfaceCard title="Run result (Static Demo Preview)" accentTop>
          <AgentResult result={demoResult} />
        </SurfaceCard>
      )}
    </div>
  );
}
