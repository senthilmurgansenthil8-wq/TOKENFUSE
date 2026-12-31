import type { AgentRunResponse } from "@/types/agent";

interface AgentResultProps {
  result: AgentRunResponse;
}

function decisionLabel(step: AgentRunResponse["history"][number]): string {
  if (!step.decision) return "tool";
  const authoritative = step.decision_source === "gateway_blocked";
  return authoritative ? `${step.decision} (blocked)` : step.decision;
}

const headingClass = "text-sm font-semibold text-white";
const thClass = "px-3 py-2 text-left text-[10px] uppercase tracking-wider text-[#A1A1AA]";
const tdClass = "px-3 py-2 align-top text-sm text-[#E4E4E7]";

/**
 * Renders a finished run: status banner, progress, outputs, warnings,
 * per-step execution history (incl. attempts + attempt errors) and the
 * final plan state. Failed/stopped runs are shown with their reason;
 * unexecuted steps remain listed as pending.
 */
export function AgentResult({ result }: AgentResultProps) {
  const percent = Math.round(result.progress * 100);
  const badgeTone =
    result.status === "completed"
      ? "border-[#22C55E]/40 text-[#4ADE80]"
      : result.status === "stopped"
        ? "border-[#F59E0B]/40 text-[#FCD34D]"
        : "border-[#F87171]/40 text-[#F87171]";
  return (
    <section aria-live="polite" className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-base font-semibold text-white">
          Run {result.status}
        </h2>
        <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${badgeTone}`}>
          {result.status}
        </span>
      </div>
      <p className="font-mono text-xs text-[#A1A1AA]">
        agent <code className="text-white">{result.agent_id}</code> · task{" "}
        <code className="text-white">{result.task_id}</code>
      </p>

      <div>
        <div
          className="h-2 overflow-hidden rounded-full bg-white/10"
          role="progressbar"
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div className="h-full rounded-full bg-[#00A3FE]" style={{ width: `${percent}%` }} />
        </div>
        <p className="mt-1 text-xs text-[#A1A1AA]">{percent}% complete</p>
      </div>

      {result.reason && (
        <p
          role="alert"
          className={`rounded-lg border px-3 py-2 text-sm ${
            result.status === "stopped"
              ? "border-[#F59E0B]/30 bg-[#F59E0B]/10 text-[#FCD34D]"
              : "border-[#F87171]/30 bg-[#F87171]/10 text-[#F87171]"
          }`}
        >
          {result.reason}
        </p>
      )}

      {result.warnings.length > 0 && (
        <div>
          <h3 className={headingClass}>Warnings</h3>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-[#FCD34D]">
            {result.warnings.map((warning, i) => (
              <li key={i}>{warning}</li>
            ))}
          </ul>
        </div>
      )}

      <h3 className={headingClass}>Outputs</h3>
      {result.outputs.length > 0 ? (
        <ul className="space-y-2">
          {result.outputs.map((output, i) => (
            <li key={i}>
              <pre className="overflow-x-auto rounded-lg border border-white/10 bg-[#0A0A0A] p-3 text-sm text-white">{output}</pre>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-[#A1A1AA]">No successful step outputs.</p>
      )}

      <h3 className={headingClass}>Execution history</h3>
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="w-full border-collapse">
          <thead className="bg-white/[0.03]">
            <tr>
              <th className={thClass}>Step</th>
              <th className={thClass}>Tool / LLM</th>
              <th className={thClass}>Attempts</th>
              <th className={thClass}>Result</th>
              <th className={thClass}>Decision</th>
            </tr>
          </thead>
          <tbody>
            {result.history.map((step) => (
              <tr key={step.subtask_id} className="border-t border-white/5">
                <td className={tdClass}>
                  {step.description}
                  {step.attempt_errors.length > 0 && (
                    <details className="mt-1 text-xs text-[#F87171]">
                      <summary className="cursor-pointer">{step.attempt_errors.length} attempt error(s)</summary>
                      <ul className="mt-1 list-disc pl-5">
                        {step.attempt_errors.map((err, i) => (
                          <li key={i}>{err}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </td>
                <td className={tdClass}>{step.tool_name ?? "llm"}</td>
                <td className={tdClass}>{step.attempts}</td>
                <td className={tdClass}>{step.success ? (step.output ?? "ok") : (step.error ?? "failed")}</td>
                <td className={tdClass}>{decisionLabel(step)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3 className={headingClass}>Plan steps</h3>
      <ul className="space-y-1 text-sm text-[#E4E4E7]">
        {result.steps.map((step) => (
          <li key={step.id}>
            <code className="font-mono text-white">{step.id}</code> {step.description} —{" "}
            <strong className="text-white">{step.status}</strong>
            {step.error ? ` (${step.error})` : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}
