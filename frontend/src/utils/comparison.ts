import type { ComparisonMetrics } from '@/types/api';

export type MetricDirection = 'lower_is_better' | 'higher_is_better';

export interface ImprovementResult {
  percentChange: number | null;
  delta: number | null;
  status: 'improved' | 'regressed' | 'unchanged' | 'unavailable';
  reason?: string;
}

/**
 * Safely computes percentage improvement according to TOKENFUSE rules:
 * - lower_is_better:  ((Before - After) / Before) * 100
 * - higher_is_better: ((After - Before) / Before) * 100
 * Handles null, undefined, NaN, Infinity, and zero baselines without throwing.
 */
export function calculateImprovement(
  before: number | null | undefined,
  after: number | null | undefined,
  direction: MetricDirection,
): ImprovementResult {
  if (
    before === null ||
    before === undefined ||
    after === null ||
    after === undefined ||
    !Number.isFinite(before) ||
    !Number.isFinite(after)
  ) {
    return {
      percentChange: null,
      delta: null,
      status: 'unavailable',
      reason: 'Missing measurement',
    };
  }

  const delta = direction === 'lower_is_better' ? before - after : after - before;

  if (before === 0) {
    if (after === 0) {
      return { percentChange: 0, delta: 0, status: 'unchanged', reason: 'Both values are zero' };
    }
    return {
      percentChange: null,
      delta,
      status: delta > 0 ? 'improved' : 'regressed',
      reason: 'Baseline is zero (% undefined)',
    };
  }

  const rawPct = (delta / Math.abs(before)) * 100;
  if (!Number.isFinite(rawPct)) {
    return { percentChange: null, delta: null, status: 'unavailable', reason: 'Invalid ratio' };
  }

  const rounded = Number(rawPct.toFixed(1));
  return {
    percentChange: rounded,
    delta: Number(delta.toFixed(4)),
    status: rounded > 0 ? 'improved' : rounded < 0 ? 'regressed' : 'unchanged',
  };
}

export interface ComparisonSummary {
  tokens: ImprovementResult;
  cost: ImprovementResult;
  latency: ImprovementResult;
  successRate: ImprovementResult;
  loops: ImprovementResult;
  preventionRatePercent: number | null;
}

export function evaluateComparison(
  before: ComparisonMetrics,
  after: ComparisonMetrics,
): ComparisonSummary {
  const preventionRatePercent =
    before.loopEvents !== null &&
    before.loopEvents > 0 &&
    after.preventedLoopEvents !== null &&
    Number.isFinite(after.preventedLoopEvents)
      ? Number(Math.min(100, (Math.max(0, after.preventedLoopEvents) / before.loopEvents) * 100).toFixed(1))
      : null;

  return {
    tokens: calculateImprovement(before.tokens, after.tokens, 'lower_is_better'),
    cost: calculateImprovement(before.costUsd, after.costUsd, 'lower_is_better'),
    latency: calculateImprovement(before.latencyMs, after.latencyMs, 'lower_is_better'),
    successRate: calculateImprovement(
      before.successRatePercent,
      after.successRatePercent,
      'higher_is_better',
    ),
    loops: calculateImprovement(before.loopEvents, after.loopEvents, 'lower_is_better'),
    preventionRatePercent,
  };
}

export function validateApiBaseUrl(raw: string): { valid: boolean; normalized: string; error?: string } {
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) {
    return { valid: false, normalized: '', error: 'Backend URL is required.' };
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return { valid: false, normalized: trimmed, error: 'URL must start with http:// or https://.' };
    }
    if (parsed.search || parsed.hash) {
      return { valid: false, normalized: trimmed, error: 'Remove query strings or fragments from base URL.' };
    }
    return { valid: true, normalized: trimmed };
  } catch {
    return { valid: false, normalized: trimmed, error: 'Enter a valid URL (e.g., http://localhost:8000).' };
  }
}

export function formatImprovementBadge(result: ImprovementResult): string {
  if (result.percentChange === null) {
    return result.reason === 'Baseline is zero (% undefined)' ? 'N/A (0 base)' : 'N/A';
  }
  if (result.percentChange === 0) return '0.0%';
  return `${result.percentChange > 0 ? '+' : ''}${result.percentChange.toFixed(1)}%`;
}
