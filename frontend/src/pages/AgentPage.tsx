import { AgentResult } from "../components/AgentResult";
import { AgentTaskForm } from "../components/AgentTaskForm";
import { useAgentRun } from "../hooks/useAgentRun";

/** Agent page: task form + loading/error/result states. */
export function AgentPage() {
  const { state, run } = useAgentRun();
  const submitting = state.kind === "loading";

  return (
    <main className="page">
      <h1>TOKENFUSE Autonomous Agent</h1>
      <p className="page-intro">
        Submit a task (one step per line; prefix a line with a registered tool
        such as <code>echo:</code> / <code>upper:</code>, or leave it for an LLM
        step through the TOKENFUSE gateway).
      </p>
      <AgentTaskForm submitting={submitting} onSubmit={run} />

      {submitting && (
        <p role="status" className="loading-text">
          Agent is running — planning and executing steps through the gateway…
        </p>
      )}

      {state.kind === "error" && (
        <section role="alert" className="error-box">
          <h2>Could not run the agent</h2>
          <p>{state.error.message}</p>
          {state.error.fieldErrors.length > 0 && (
            <ul>
              {state.error.fieldErrors.map((err, i) => (
                <li key={i}>{err}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      {state.kind === "success" && <AgentResult result={state.result} />}
    </main>
  );
}
