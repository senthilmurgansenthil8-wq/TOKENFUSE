import type { AgentRunResponse } from "../types/agent";

interface AgentResultProps {
  result: AgentRunResponse;
}

function decisionLabel(step: AgentRunResponse["history"][number]): string {
  if (!step.decision) return "tool";
  const authoritative = step.decision_source === "gateway_blocked";
  return authoritative ? `${step.decision} (blocked)` : step.decision;
}

/**
 * Renders a finished run: status banner, progress, outputs, warnings,
 * per-step execution history (incl. attempts + attempt errors) and the
 * final plan state. Failed/stopped runs are shown with their reason;
 * unexecuted steps remain listed as pending.
 */
export function AgentResult({ result }: AgentResultProps) {
  const percent = Math.round(result.progress * 100);
  return (
    <section className="agent-result" aria-live="polite">
      <h2>
        Run {result.status}
        <span className={`status-badge status-${result.status}`}>{result.status}</span>
      </h2>
      <p className="run-meta">
        agent <code>{result.agent_id}</code> · task <code>{result.task_id}</code>
      </p>

      <div className="progress-track" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
        <div className="progress-fill" style={{ width: `${percent}%` }} />
      </div>
      <p>{percent}% complete</p>

      {result.reason && (
        <p role="alert" className={result.status === "stopped" ? "stopped-text" : "error-text"}>
          {result.reason}
        </p>
      )}

      {result.warnings.length > 0 && (
        <div className="warnings">
          <h3>Warnings</h3>
          <ul>
            {result.warnings.map((warning, i) => (
              <li key={i}>{warning}</li>
            ))}
          </ul>
        </div>
      )}

      <h3>Outputs</h3>
      {result.outputs.length > 0 ? (
        <ul className="outputs">
          {result.outputs.map((output, i) => (
            <li key={i}>
              <pre>{output}</pre>
            </li>
          ))}
        </ul>
      ) : (
        <p>No successful step outputs.</p>
      )}

      <h3>Execution history</h3>
      <table className="history-table">
        <thead>
          <tr>
            <th>Step</th>
            <th>Tool / LLM</th>
            <th>Attempts</th>
            <th>Result</th>
            <th>Decision</th>
          </tr>
        </thead>
        <tbody>
          {result.history.map((step) => (
            <tr key={step.subtask_id}>
              <td>
                {step.description}
                {step.attempt_errors.length > 0 && (
                  <details>
                    <summary>{step.attempt_errors.length} attempt error(s)</summary>
                    <ul>
                      {step.attempt_errors.map((err, i) => (
                        <li key={i}>{err}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </td>
              <td>{step.tool_name ?? "llm"}</td>
              <td>{step.attempts}</td>
              <td>{step.success ? (step.output ?? "ok") : (step.error ?? "failed")}</td>
              <td>{decisionLabel(step)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Plan steps</h3>
      <ul className="steps-list">
        {result.steps.map((step) => (
          <li key={step.id}>
            <code>{step.id}</code> {step.description} — <strong>{step.status}</strong>
            {step.error ? ` (${step.error})` : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}
