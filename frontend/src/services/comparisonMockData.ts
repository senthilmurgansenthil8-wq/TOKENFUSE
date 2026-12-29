import type { ComparisonScenario } from '@/types/api';

/**
 * IMPORTANT:
 * DEMO DATA ONLY — Dedicated Before-vs-After benchmark API does not yet exist in the backend.
 * Numbers below are illustrative sample workloads so judges can inspect the comparison UI
 * and calculation logic. Never present these values as verified live production savings.
 */
export const DEMO_COMPARISON_SCENARIOS: ComparisonScenario[] = [
  {
    id: 'support-agent',
    name: 'Support Agent Retry Workload',
    workloadDescription: '1,000 simulated multi-turn customer support tickets with intermittent tool errors.',
    measurementPeriod: 'Illustrative 24h Sample Window (Demo)',
    testConditions: 'Same prompt suite, same model mix (gpt-4o / gpt-4o-mini), synthetic retry faults injected.',
    sourceLabel: 'DEMO DATA (Illustrative Sample — Pending Benchmark API)',
    isDemo: true,
    before: {
      tokens: 1_840_000,
      costUsd: 16.4,
      latencyMs: 740,
      successRatePercent: 86.5,
      loopEvents: 28,
      preventedLoopEvents: 0,
    },
    after: {
      tokens: 1_195_000,
      costUsd: 10.65,
      latencyMs: 495,
      successRatePercent: 97.2,
      loopEvents: 4,
      preventedLoopEvents: 24,
    },
  },
  {
    id: 'code-reviewer',
    name: 'Autonomous Code Review Agent',
    workloadDescription: '250 automated pull-request review runs with recursive diff-validation steps.',
    measurementPeriod: 'Illustrative 7d Sample Window (Demo)',
    testConditions: 'Identical PR fixtures, max-step depth 12, identical upstream provider endpoints.',
    sourceLabel: 'DEMO DATA (Illustrative Sample — Pending Benchmark API)',
    isDemo: true,
    before: {
      tokens: 3_420_000,
      costUsd: 38.9,
      latencyMs: 920,
      successRatePercent: 89.0,
      loopEvents: 19,
      preventedLoopEvents: 0,
    },
    after: {
      tokens: 2_310_000,
      costUsd: 26.25,
      latencyMs: 635,
      successRatePercent: 96.4,
      loopEvents: 3,
      preventedLoopEvents: 16,
    },
  },
  {
    id: 'research-copilot',
    name: 'Research Copilot Pipeline',
    workloadDescription: '500 document synthesis & citation queries with high context reuse.',
    measurementPeriod: 'Illustrative 24h Sample Window (Demo)',
    testConditions: 'Equivalent document corpus and query distribution, evaluated under normal load.',
    sourceLabel: 'DEMO DATA (Illustrative Sample — Pending Benchmark API)',
    isDemo: true,
    before: {
      tokens: 2_650_000,
      costUsd: 21.8,
      latencyMs: 680,
      successRatePercent: 92.8,
      loopEvents: 12,
      preventedLoopEvents: 0,
    },
    after: {
      tokens: 1_960_000,
      costUsd: 16.1,
      latencyMs: 510,
      successRatePercent: 98.1,
      loopEvents: 2,
      preventedLoopEvents: 10,
    },
  },
];
