import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Calculator,
  CheckCircle2,
  Coins,
  Cpu,
  Info,
  Repeat2,
  ShieldCheck,
  Timer,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge } from '@/components/cards/Badge';
import { CHART_COLORS, ChartFrame } from '@/components/charts/ChartFrame';
import { ChartTooltip } from '@/components/charts/ChartTooltip';
import { DEMO_COMPARISON_SCENARIOS } from '@/services/comparisonMockData';
import { fetchBackendComparison } from '@/services/telemetryService';
import { useAppState } from '@/hooks/useAppState';
import {
  evaluateComparison,
  formatImprovementBadge,
  type ImprovementResult,
} from '@/utils/comparison';
import {
  formatCompactNumber,
  formatCurrency,
  formatLatency,
  formatPercent,
} from '@/utils/format';
import { cn } from '@/utils/cn';
import type { ComparisonMetrics } from '@/types/api';

function parseOptionalNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const num = Number(trimmed);
  return Number.isFinite(num) && num >= 0 ? num : null;
}

function ImprovementPill({ result }: { result: ImprovementResult }) {
  const tone =
    result.status === 'improved'
      ? 'bg-[#22C55E]/15 text-[#4ADE80] border-[#22C55E]/35'
      : result.status === 'regressed'
        ? 'bg-tf-secondary/15 text-tf-secondary-text border-tf-secondary/35'
        : 'bg-slate-800/80 text-[#A1A1AA] border-slate-700/60';

  const Icon =
    result.status === 'improved'
      ? ArrowUpRight
      : result.status === 'regressed'
        ? ArrowDownRight
        : Info;

  return (
    <span
      title={result.reason}
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums',
        tone,
      )}
    >
      <Icon className="h-3 w-3" />
      {formatImprovementBadge(result)}
    </span>
  );
}

interface CustomDraft {
  beforeTokens: string;
  afterTokens: string;
  beforeCost: string;
  afterCost: string;
  beforeLatency: string;
  afterLatency: string;
  beforeSuccess: string;
  afterSuccess: string;
  beforeLoops: string;
  afterLoops: string;
  preventedLoops: string;
}

const INITIAL_DRAFT: CustomDraft = {
  beforeTokens: '',
  afterTokens: '',
  beforeCost: '',
  afterCost: '',
  beforeLatency: '',
  afterLatency: '',
  beforeSuccess: '',
  afterSuccess: '',
  beforeLoops: '',
  afterLoops: '',
  preventedLoops: '',
};

export function ComparisonPage() {
  const { useMockData } = useAppState();
  const [mode, setMode] = useState<'demo' | 'custom'>('demo');
  const [scenarioId, setScenarioId] = useState<string>(DEMO_COMPARISON_SCENARIOS[0].id);
  const [draft, setDraft] = useState<CustomDraft>(INITIAL_DRAFT);

  const liveComparisonQuery = useQuery({
    queryKey: ['telemetry', 'comparison', useMockData],
    queryFn: fetchBackendComparison,
    enabled: !useMockData,
    staleTime: 15_000,
  });

  const selectedScenario =
    DEMO_COMPARISON_SCENARIOS.find((s) => s.id === scenarioId) ?? DEMO_COMPARISON_SCENARIOS[0];

  const activeBefore: ComparisonMetrics = useMemo(() => {
    if (mode === 'demo') return selectedScenario.before;
    return {
      tokens: parseOptionalNumber(draft.beforeTokens),
      costUsd: parseOptionalNumber(draft.beforeCost),
      latencyMs: parseOptionalNumber(draft.beforeLatency),
      successRatePercent: parseOptionalNumber(draft.beforeSuccess),
      loopEvents: parseOptionalNumber(draft.beforeLoops),
      preventedLoopEvents: 0,
    };
  }, [mode, selectedScenario, draft]);

  const activeAfter: ComparisonMetrics = useMemo(() => {
    if (mode === 'demo') return selectedScenario.after;
    return {
      tokens: parseOptionalNumber(draft.afterTokens),
      costUsd: parseOptionalNumber(draft.afterCost),
      latencyMs: parseOptionalNumber(draft.afterLatency),
      successRatePercent: parseOptionalNumber(draft.afterSuccess),
      loopEvents: parseOptionalNumber(draft.afterLoops),
      preventedLoopEvents: parseOptionalNumber(draft.preventedLoops),
    };
  }, [mode, selectedScenario, draft]);

  const summary = useMemo(
    () => evaluateComparison(activeBefore, activeAfter),
    [activeBefore, activeAfter],
  );

  const tokenSavings =
    activeBefore.tokens !== null && activeAfter.tokens !== null
      ? activeBefore.tokens - activeAfter.tokens
      : null;

  const costReduction =
    activeBefore.costUsd !== null && activeAfter.costUsd !== null
      ? activeBefore.costUsd - activeAfter.costUsd
      : null;

  const normalizedChartData = useMemo(
    () => [
      {
        metric: 'Tokens',
        before: activeBefore.tokens !== null && activeBefore.tokens > 0 ? 100 : 0,
        after:
          activeBefore.tokens !== null && activeBefore.tokens > 0 && activeAfter.tokens !== null
            ? Number(((activeAfter.tokens / activeBefore.tokens) * 100).toFixed(1))
            : 0,
      },
      {
        metric: 'Cost',
        before: activeBefore.costUsd !== null && activeBefore.costUsd > 0 ? 100 : 0,
        after:
          activeBefore.costUsd !== null && activeBefore.costUsd > 0 && activeAfter.costUsd !== null
            ? Number(((activeAfter.costUsd / activeBefore.costUsd) * 100).toFixed(1))
            : 0,
      },
      {
        metric: 'Latency',
        before: activeBefore.latencyMs !== null && activeBefore.latencyMs > 0 ? 100 : 0,
        after:
          activeBefore.latencyMs !== null &&
          activeBefore.latencyMs > 0 &&
          activeAfter.latencyMs !== null
            ? Number(((activeAfter.latencyMs / activeBefore.latencyMs) * 100).toFixed(1))
            : 0,
      },
      {
        metric: 'Loop Events',
        before: activeBefore.loopEvents !== null && activeBefore.loopEvents > 0 ? 100 : 0,
        after:
          activeBefore.loopEvents !== null &&
          activeBefore.loopEvents > 0 &&
          activeAfter.loopEvents !== null
            ? Number(((activeAfter.loopEvents / activeBefore.loopEvents) * 100).toFixed(1))
            : 0,
      },
    ],
    [activeBefore, activeAfter],
  );

  const successChartData = [
    {
      label: 'Success Rate (%)',
      before: activeBefore.successRatePercent ?? 0,
      after: activeAfter.successRatePercent ?? 0,
    },
  ];

  const comparisonRows = [
    {
      key: 'tokens',
      label: 'Token Consumption',
      direction: 'Lower is better',
      icon: Cpu,
      before: activeBefore.tokens !== null ? formatCompactNumber(activeBefore.tokens) : '—',
      after: activeAfter.tokens !== null ? formatCompactNumber(activeAfter.tokens) : '—',
      result: summary.tokens,
    },
    {
      key: 'cost',
      label: 'API Expenditure',
      direction: 'Lower is better',
      icon: Coins,
      before: activeBefore.costUsd !== null ? formatCurrency(activeBefore.costUsd) : '—',
      after: activeAfter.costUsd !== null ? formatCurrency(activeAfter.costUsd) : '—',
      result: summary.cost,
    },
    {
      key: 'latency',
      label: 'Request Latency',
      direction: 'Lower is better',
      icon: Timer,
      before: activeBefore.latencyMs !== null ? formatLatency(activeBefore.latencyMs) : '—',
      after: activeAfter.latencyMs !== null ? formatLatency(activeAfter.latencyMs) : '—',
      result: summary.latency,
    },
    {
      key: 'success',
      label: 'Request Success Rate',
      direction: 'Higher is better',
      icon: CheckCircle2,
      before:
        activeBefore.successRatePercent !== null
          ? formatPercent(activeBefore.successRatePercent)
          : '—',
      after:
        activeAfter.successRatePercent !== null
          ? formatPercent(activeAfter.successRatePercent)
          : '—',
      result: summary.successRate,
    },
    {
      key: 'loops',
      label: 'Agent Loop Events',
      direction: 'Lower is better',
      icon: Repeat2,
      before: activeBefore.loopEvents !== null ? String(activeBefore.loopEvents) : '—',
      after: activeAfter.loopEvents !== null ? String(activeAfter.loopEvents) : '—',
      result: summary.loops,
    },
  ];

  const updateDraftField = (key: keyof CustomDraft, value: string) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
  };

  return (
    <div className="space-y-6">
      {/* Live recorded optimization comparison status (GET /api/v1/comparison) */}
      {!useMockData && liveComparisonQuery.data && (
        <div
          className={cn(
            'flex flex-wrap items-start justify-between gap-3 rounded-2xl border px-4 py-3 text-xs',
            liveComparisonQuery.data.has_real_data
              ? 'border-[#22C55E]/35 bg-[#22C55E]/8 text-[#86EFAC]'
              : 'border-tf-primary/30 bg-tf-primary/8 text-tf-text',
          )}
        >
          <div className="flex items-start gap-2.5">
            <Info className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p className="font-semibold">
                {liveComparisonQuery.data.has_real_data
                  ? `Real Optimization Data Recorded (${liveComparisonQuery.data.summary.total_runs} runs • ${liveComparisonQuery.data.summary.tokens_saved} tokens / ${liveComparisonQuery.data.summary.token_savings_pct}% saved)`
                  : 'Live Optimization Comparison Pending — No Recorded Optimization Runs Yet'}
              </p>
              <p className="mt-0.5 opacity-85">{liveComparisonQuery.data.note}</p>
            </div>
          </div>
          <Badge tone={liveComparisonQuery.data.has_real_data ? 'green' : 'cyan'} dot>
            {liveComparisonQuery.data.has_real_data ? 'Live Data' : 'Pending'}
          </Badge>
        </div>
      )}
      {/* Honesty Banner */}
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#F59E0B]/35 bg-[#F59E0B]/8 px-4 py-3 text-xs text-[#FCD34D]">
        <div className="flex items-start gap-2.5">
          <Info className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-0.5">
            <p>
              <strong>
                {mode === 'demo' ? 'DEMO DATA — Illustrative Benchmark Sample:' : 'User-Entered Measurements:'}
              </strong>{' '}
              {mode === 'demo'
                ? 'A dedicated Before-vs-After benchmark API is not yet implemented on the backend. Values below demonstrate the comparison engine and formulas only.'
                : 'Calculations reflect only the comparable values you entered below. No metrics are fabricated or assumed.'}
            </p>
            <p className="text-[11px] text-[#FDE68A]/80">
              Formulas: Lower-is-better = <code>((Before - After) / Before) × 100</code> •
              Higher-is-better = <code>((After - Before) / Before) × 100</code>.
            </p>
          </div>
        </div>
        <Badge tone={mode === 'demo' ? 'orange' : 'cyan'} dot>
          {mode === 'demo' ? 'DEMO DATA' : 'MANUAL BENCHMARK'}
        </Badge>
      </div>

      {/* Mode Switcher & Scenario Picker */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="inline-flex w-fit rounded-xl border border-slate-700/60 bg-[#0A0A0A] p-1">
          <button
            type="button"
            onClick={() => setMode('demo')}
            className={cn(
              'rounded-lg px-3 py-1.5 text-xs font-medium transition',
              mode === 'demo'
                ? 'bg-tf-primary/25 text-[#FFFFFF] border border-tf-primary/40'
                : 'text-[#A1A1AA] hover:text-[#FFFFFF]',
            )}
          >
            Demo Workload Samples
          </button>
          <button
            type="button"
            onClick={() => setMode('custom')}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition',
              mode === 'custom'
                ? 'bg-tf-primary/20 text-tf-text border border-tf-primary/40'
                : 'text-[#A1A1AA] hover:text-[#FFFFFF]',
            )}
          >
            <Calculator className="h-3.5 w-3.5" />
            Enter Measured Values
          </button>
        </div>

        {mode === 'demo' && (
          <select
            value={scenarioId}
            onChange={(e) => setScenarioId(e.target.value)}
            aria-label="Select demo benchmark scenario"
            className="rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF]"
          >
            {DEMO_COMPARISON_SCENARIOS.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} (Demo)
              </option>
            ))}
          </select>
        )}
      </div>

      {/* Custom benchmark calculator inputs */}
      {mode === 'custom' && (
        <SurfaceCard
          title="Enter Comparable Benchmark Measurements"
          subtitle="Provide Before and After values from equivalent workloads and test conditions. Leave blank for unavailable metrics."
          action={
            <button
              type="button"
              onClick={() => setDraft(INITIAL_DRAFT)}
              className="rounded-lg border border-slate-700/70 bg-slate-800/60 px-2.5 py-1 text-[11px] text-[#A1A1AA] hover:text-[#FFFFFF]"
            >
              Clear inputs
            </button>
          }
        >
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {([
              ['Tokens (Before)', 'beforeTokens', 'e.g. 1800000'],
              ['Tokens (After)', 'afterTokens', 'e.g. 1200000'],
              ['Cost USD (Before)', 'beforeCost', 'e.g. 16.40'],
              ['Cost USD (After)', 'afterCost', 'e.g. 10.65'],
              ['Latency ms (Before)', 'beforeLatency', 'e.g. 740'],
              ['Latency ms (After)', 'afterLatency', 'e.g. 495'],
              ['Success % (Before)', 'beforeSuccess', 'e.g. 86.5'],
              ['Success % (After)', 'afterSuccess', 'e.g. 97.2'],
              ['Loop Events (Before)', 'beforeLoops', 'e.g. 28'],
              ['Loop Events (After)', 'afterLoops', 'e.g. 4'],
              ['Prevented Loops (After)', 'preventedLoops', 'e.g. 24'],
            ] as Array<[string, keyof CustomDraft, string]>).map(([label, key, placeholder]) => (
              <label key={key} className="block space-y-1 text-xs">
                <span className="font-medium text-[#A1A1AA]">{label}</span>
                <input
                  type="number"
                  min={0}
                  step="any"
                  value={draft[key]}
                  onChange={(e) => updateDraftField(key, e.target.value)}
                  placeholder={placeholder}
                  className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-[#FFFFFF] placeholder:text-slate-600 focus:border-tf-primary/60"
                />
              </label>
            ))}
          </div>
        </SurfaceCard>
      )}

      {/* Savings & Protection Effectiveness Summary Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="tf-surface rounded-2xl border border-tf-primary/25 p-5">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
            Token Savings
          </p>
          <p className="mt-2 font-mono text-2xl font-bold text-[#FFFFFF] tabular-nums">
            {tokenSavings !== null ? formatCompactNumber(tokenSavings) : '—'}
          </p>
          <div className="mt-2.5">
            <ImprovementPill result={summary.tokens} />
          </div>
        </div>

        <div className="tf-surface rounded-2xl border border-[#22C55E]/25 p-5">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
            Cost Reduction
          </p>
          <p className="mt-2 font-mono text-2xl font-bold text-[#FFFFFF] tabular-nums">
            {costReduction !== null ? formatCurrency(costReduction) : '—'}
          </p>
          <div className="mt-2.5">
            <ImprovementPill result={summary.cost} />
          </div>
        </div>

        <div className="tf-surface rounded-2xl border border-tf-primary/25 p-5">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
            Latency Improvement
          </p>
          <p className="mt-2 font-mono text-2xl font-bold text-[#FFFFFF] tabular-nums">
            {summary.latency.delta !== null ? formatLatency(Math.abs(summary.latency.delta)) : '—'}
          </p>
          <div className="mt-2.5">
            <ImprovementPill result={summary.latency} />
          </div>
        </div>

        <div className="tf-surface rounded-2xl border border-[#F59E0B]/25 p-5">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
            Protection Effectiveness
          </p>
          <p className="mt-2 font-mono text-2xl font-bold text-[#FFFFFF] tabular-nums">
            {summary.preventionRatePercent !== null
              ? formatPercent(summary.preventionRatePercent)
              : '—'}
          </p>
          <p className="mt-2.5 text-[11px] text-[#A1A1AA]">
            {activeAfter.preventedLoopEvents !== null && activeBefore.loopEvents !== null
              ? `${activeAfter.preventedLoopEvents} prevented of ${activeBefore.loopEvents} baseline loops`
              : 'Enter loop counts to compute'}
          </p>
        </div>
      </div>

      {/* Side-by-Side BEFORE vs AFTER panels */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <SurfaceCard
          title="BEFORE TOKENFUSE"
          subtitle="Unprotected baseline execution metrics"
          action={<Badge tone="orange">Baseline</Badge>}
        >
          <div className="space-y-3">
            {comparisonRows.map((row) => {
              const Icon = row.icon;
              return (
                <div
                  key={`before-${row.key}`}
                  className="flex items-center justify-between gap-3 rounded-xl border border-slate-700/40 bg-[#0A0A0A]/80 px-4 py-3"
                >
                  <div className="flex items-center gap-3">
                    <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#F59E0B]/12 text-[#FBBF24]">
                      <Icon className="h-4 w-4" />
                    </div>
                    <div>
                      <p className="text-xs font-medium text-[#FFFFFF]">{row.label}</p>
                      <p className="text-[10px] text-[#A1A1AA]">{row.direction}</p>
                    </div>
                  </div>
                  <span className="font-mono text-base font-bold text-[#FFFFFF] tabular-nums">
                    {row.before}
                  </span>
                </div>
              );
            })}
          </div>
        </SurfaceCard>

        <SurfaceCard
          title="AFTER TOKENFUSE"
          subtitle="Protected execution with metering & loop guardrails"
          accentTop
          action={<Badge tone="green" dot>Protected</Badge>}
        >
          <div className="space-y-3">
            {comparisonRows.map((row) => {
              const Icon = row.icon;
              return (
                <div
                  key={`after-${row.key}`}
                  className="flex items-center justify-between gap-3 rounded-xl border border-[#22C55E]/20 bg-[#0A0A0A]/90 px-4 py-3"
                >
                  <div className="flex items-center gap-3">
                    <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#22C55E]/12 text-[#4ADE80]">
                      <Icon className="h-4 w-4" />
                    </div>
                    <div>
                      <p className="text-xs font-medium text-[#FFFFFF]">{row.label}</p>
                      <div className="mt-0.5 flex items-center gap-2">
                        <ImprovementPill result={row.result} />
                      </div>
                    </div>
                  </div>
                  <span className="font-mono text-base font-bold text-[#4ADE80] tabular-nums">
                    {row.after}
                  </span>
                </div>
              );
            })}
          </div>
        </SurfaceCard>
      </div>

      {/* Interactive Comparison Charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <ChartFrame
          className="lg:col-span-2"
          title="Normalized Reduction Comparison (Baseline = 100%)"
          subtitle="Lower bars indicate greater reduction relative to unprotected baseline"
          legend={[
            { label: 'Before TOKENFUSE (Baseline 100%)', color: CHART_COLORS.orange },
            { label: 'After TOKENFUSE (% of Baseline)', color: CHART_COLORS.green },
          ]}
        >
          <div className="h-[265px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={normalizedChartData} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis
                  dataKey="metric"
                  tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  tickFormatter={(v: number) => `${v}%`}
                  tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  width={48}
                />
                <Tooltip content={<ChartTooltip valueFormatter={(val) => `${val.toFixed(1)}%`} />} />
                <Bar
                  dataKey="before"
                  name="Before TOKENFUSE"
                  fill={CHART_COLORS.orange}
                  radius={[5, 5, 0, 0]}
                  maxBarSize={38}
                />
                <Bar
                  dataKey="after"
                  name="After TOKENFUSE"
                  fill={CHART_COLORS.green}
                  radius={[5, 5, 0, 0]}
                  maxBarSize={38}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartFrame>

        <ChartFrame
          title="Success Rate Comparison"
          subtitle="Higher is better — reliability under identical workload"
          legend={[
            { label: 'Before (%)', color: CHART_COLORS.orange },
            { label: 'After (%)', color: CHART_COLORS.cyan },
          ]}
        >
          <div className="h-[265px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={successChartData} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
                <XAxis
                  dataKey="label"
                  tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  tickFormatter={(v: number) => `${v}%`}
                  tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  width={46}
                />
                <Tooltip content={<ChartTooltip valueFormatter={(val) => formatPercent(val)} />} />
                <Bar dataKey="before" name="Before TOKENFUSE" fill={CHART_COLORS.orange} radius={[6, 6, 0, 0]} maxBarSize={52} />
                <Bar dataKey="after" name="After TOKENFUSE" fill={CHART_COLORS.cyan} radius={[6, 6, 0, 0]} maxBarSize={52} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartFrame>
      </div>

      {/* Measurement Period, Conditions & Data Source Metadata */}
      <SurfaceCard
        title="Benchmark Metadata & Methodology"
        subtitle="Auditability details ensuring fair, comparable Before vs After evaluation"
        action={<ShieldCheck className="h-4 w-4 text-tf-primary" />}
      >
        <div className="grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3.5">
            <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Workload</p>
            <p className="mt-1 font-medium text-[#FFFFFF]">
              {mode === 'demo' ? selectedScenario.name : 'Custom User Benchmark'}
            </p>
          </div>
          <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3.5">
            <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Measurement Period</p>
            <p className="mt-1 font-medium text-[#FFFFFF]">
              {mode === 'demo' ? selectedScenario.measurementPeriod : 'Entered manually (local)'}
            </p>
          </div>
          <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3.5">
            <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Data Source</p>
            <p className="mt-1 font-medium text-[#FCD34D]">
              {mode === 'demo' ? selectedScenario.sourceLabel : 'Manual user input'}
            </p>
          </div>
          <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3.5">
            <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Test Conditions</p>
            <p className="mt-1 text-[#A1A1AA]">
              {mode === 'demo'
                ? selectedScenario.testConditions
                : 'Ensure identical prompts, models, and traffic volume for fair comparison.'}
            </p>
          </div>
        </div>
        {mode === 'demo' && (
          <p className="mt-3 flex items-center gap-2 text-[11px] text-[#A1A1AA]">
            <Activity className="h-3.5 w-3.5 text-tf-soft" />
            {selectedScenario.workloadDescription}
          </p>
        )}
      </SurfaceCard>
    </div>
  );
}
