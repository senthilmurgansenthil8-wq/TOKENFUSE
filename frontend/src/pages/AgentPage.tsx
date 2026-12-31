import { AgentResult } from "@/components/AgentResult";
import { AgentTaskForm } from "@/components/AgentTaskForm";
import { SurfaceCard } from "@/components/cards/SurfaceCard";
import { useAgentRun } from "@/hooks/useAgentRun";

/**
 * Autonomous agent page: task form + loading/error/result states.
 * Runs execute server-side via POST /api/v1/agent/runs (mock-v1 provider
 * and deterministic mock tools until real providers are integrated).
 */
export function AgentPage() {
  const { state, run } = useAgentRun();
  const submitting = state.kind === "loading";

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white">
          TOKENFUSE Autonomous Agent
        </h1>
        <p className="mt-1 max-w-3xl text-sm text-[#A1A1AA]">
          Submit a task (one step per line; prefix a line with a registered tool
          such as <code className="font-mono text-white">echo:</code> /{" "}
          <code className="font-mono text-white">upper:</code>, or leave it for an LLM
          step through the TOKENFUSE gateway).
        </p>
      </div>

      <SurfaceCard title="Run agent task" subtitle="POST /api/v1/agent/runs · model mock-v1 (mock provider/tools)">
        <AgentTaskForm submitting={submitting} onSubmit={run} />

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
    </div>
  );
}
