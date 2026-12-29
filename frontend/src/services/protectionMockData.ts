import type { ProtectionSnapshot } from '@/types/api';

function minsAgo(m: number): string {
  return new Date(Date.now() - m * 60_000).toISOString();
}

/**
 * IMPORTANT:
 * DEMO PREVIEW ONLY — No dedicated Runtime Protection policy/event API exists in the backend yet.
 * `backendVerified` is intentionally `false` so the UI NEVER claims live protection is active.
 */
export function getDemoProtectionSnapshot(): ProtectionSnapshot {
  return {
    status: 'unavailable',
    backendVerified: false,
    statusNote:
      'Runtime Protection API is not yet implemented on the backend. Below is an honest demo preview of policy controls and sample protection events.',
    policies: [
      {
        id: 'pol_loop_cb',
        name: 'Loop Circuit Breaker',
        description: 'Halts identical request signatures repeating beyond threshold inside a short window.',
        enabled: true,
        threshold: '15 repeats / 180s',
        action: 'blocked',
        scope: 'All AI agents',
        triggeredCount: 3,
      },
      {
        id: 'pol_budget_cap',
        name: 'Token Spike Guard',
        description: 'Throttles sudden burst traffic when per-agent token consumption spikes above baseline.',
        enabled: true,
        threshold: '120K tokens / 5m',
        action: 'throttled',
        scope: 'Production agents',
        triggeredCount: 2,
      },
      {
        id: 'pol_cost_guard',
        name: 'Expenditure Threshold Alert',
        description: 'Emits high-priority alert when daily or monthly spend approaches configured budget ceiling.',
        enabled: true,
        threshold: '75% of monthly budget',
        action: 'alert_only',
        scope: 'Workspace billing',
        triggeredCount: 1,
      },
      {
        id: 'pol_timeout',
        name: 'Upstream Timeout Guard',
        description: 'Flags slow upstream providers and advises retry backoff before wasting duplicate tokens.',
        enabled: false,
        threshold: '2,000ms latency',
        action: 'monitoring',
        scope: 'External providers',
        triggeredCount: 4,
      },
    ],
    events: [
      {
        id: 'prot_901',
        timestamp: minsAgo(11),
        agent: 'billing-retry-worker',
        provider: 'OpenAI',
        model: 'gpt-4o',
        policyName: 'Loop Circuit Breaker',
        reason: 'Identical tool-error payload repeated 47x in 180s with no state mutation.',
        action: 'blocked',
        severity: 'critical',
        tokensSavedEstimate: 112_400,
        costSavedEstimate: 0.94,
        summary: 'Sample protection event: subsequent retries would be blocked until cooldown expires (preview only).',
      },
      {
        id: 'prot_900',
        timestamp: minsAgo(44),
        agent: 'code-reviewer',
        provider: 'Anthropic',
        model: 'claude-3.7-sonnet',
        policyName: 'Loop Circuit Breaker',
        reason: 'Recursive diff-validation cycle reached repeat ceiling across 4 minutes.',
        action: 'throttled',
        severity: 'high',
        tokensSavedEstimate: 64_200,
        costSavedEstimate: 0.54,
        summary: 'Sample protection event: agent invocation rate reduced to protect context budget.',
      },
      {
        id: 'prot_899',
        timestamp: minsAgo(92),
        agent: 'research-copilot',
        provider: 'Google',
        model: 'gemini-2.5-pro',
        policyName: 'Token Spike Guard',
        reason: 'Token volume rose 42% above rolling baseline inside a 5-minute burst.',
        action: 'alert_only',
        severity: 'medium',
        tokensSavedEstimate: null,
        costSavedEstimate: null,
        summary: 'Sample protection event: emitted alert only to avoid disrupting legitimate batch synthesis.',
      },
      {
        id: 'prot_898',
        timestamp: minsAgo(168),
        agent: 'doc-indexer',
        provider: 'Groq',
        model: 'llama-3.3-70b',
        policyName: 'Upstream Timeout Guard',
        reason: 'Intermittent HTTP 503 timeouts triggered retry burst.',
        action: 'monitoring',
        severity: 'low',
        tokensSavedEstimate: 14_800,
        costSavedEstimate: 0.04,
        summary: 'Sample protection event: monitored only while policy toggle is disabled.',
      },
    ],
  };
}
