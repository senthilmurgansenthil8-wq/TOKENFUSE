import { useMemo, useState } from 'react';
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  Repeat2,
  ShieldAlert,
  X,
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
import { MetricCard } from '@/components/cards/MetricCard';
import {
  Badge,
  LoopClassificationBadge,
  LoopStatusBadge,
  SeverityBadge,
} from '@/components/cards/Badge';
import {
  ChartSkeleton,
  EmptyState,
  ErrorState,
  KpiSkeletonGrid,
  TableSkeleton,
} from '@/components/cards/StateViews';
import { CHART_COLORS, ChartFrame } from '@/components/charts/ChartFrame';
import { ChartTooltip } from '@/components/charts/ChartTooltip';
import { DataTableShell } from '@/components/tables/DataTableShell';
import { useAppState } from '@/hooks/useAppState';
import { useLoops } from '@/hooks/useTelemetry';
import { updateLoopConfig } from '@/services/telemetryService';
import {
  formatCompactNumber,
  formatCurrency,
  formatTimestamp,
} from '@/utils/format';
import type { LoopClassification, LoopDetectionEvent, LoopStatus } from '@/types/api';

function getPreventionLabel(ev: LoopDetectionEvent): { label: string; tone: 'green' | 'orange' | 'cyan' | 'slate' } {
  if (ev.status === 'resolved') return { label: 'Resolved', tone: 'green' };
  if (ev.classification === 'confirmed_loop' && ev.status === 'active') {
    return { label: 'Alert Only (Pending CB)', tone: 'orange' };
  }
  if (ev.status === 'investigating') return { label: 'Under Review', tone: 'cyan' };
  return { label: 'Monitoring', tone: 'slate' };
}

export function LoopDetectionPage() {
  const { globalSearch, loopStatusOverrides, setLoopStatus, useMockData } = useAppState();
  const { data, isLoading, isFetching, isError, error, refetch } = useLoops();

  const [classFilter, setClassFilter] = useState<'all' | LoopClassification>('all');
  const [statusFilter, setStatusFilter] = useState<'all' | LoopStatus>('all');
  const [selectedLoop, setSelectedLoop] = useState<LoopDetectionEvent | null>(null);
  const [cfgThreshold, setCfgThreshold] = useState('3');
  const [cfgWindow, setCfgWindow] = useState('300');
  const [cfgFailThreshold, setCfgFailThreshold] = useState('3');
  const [cfgMsg, setCfgMsg] = useState<string | null>(null);

  const handleSaveLoopConfig = async () => {
    setCfgMsg(null);
    const t = Number(cfgThreshold);
    const w = Number(cfgWindow);
    const f = Number(cfgFailThreshold);
    if (!Number.isInteger(t) || t < 2 || !Number.isInteger(w) || w < 1 || !Number.isInteger(f) || f < 2) {
      setCfgMsg('Thresholds must be integers (threshold >= 2, window >= 1s, failure threshold >= 2).');
      return;
    }
    try {
      await updateLoopConfig({ threshold: t, window_seconds: w, failure_threshold: f });
      setCfgMsg('Loop detection thresholds saved to backend SQLite.');
      void refetch();
    } catch (err) {
      setCfgMsg(err instanceof Error ? err.message : 'Failed to save loop config.');
    }
  };

  const loopsData = data?.data;

  const effectiveEvents = useMemo(() => {
    return (loopsData?.events ?? []).map((e) => ({
      ...e,
      status: loopStatusOverrides[e.id] ?? e.status,
    }));
  }, [loopsData?.events, loopStatusOverrides]);

  const filteredEvents = useMemo(() => {
    const q = globalSearch.trim().toLowerCase();
    return effectiveEvents.filter((e) => {
      const matchClass = classFilter === 'all' || e.classification === classFilter;
      const matchStatus = statusFilter === 'all' || e.status === statusFilter;
      const matchSearch =
        !q ||
        e.provider.toLowerCase().includes(q) ||
        e.model.toLowerCase().includes(q) ||
        e.clientApp.toLowerCase().includes(q) ||
        e.endpoint.toLowerCase().includes(q) ||
        e.signature.toLowerCase().includes(q);
      return matchClass && matchStatus && matchSearch;
    });
  }, [effectiveEvents, classFilter, statusFilter, globalSearch]);

  if (isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <ChartSkeleton height={240} />
        <TableSkeleton rows={5} />
      </div>
    );
  }

  if (isError || !loopsData) {
    return (
      <ErrorState
        title={useMockData ? 'Unable to load loop telemetry' : 'Loop detection API unavailable'}
        message={
          error instanceof Error
            ? `${error.message} Live loop detection history API is not yet exposed by the shared backend.`
            : 'Backend loop detection endpoint is currently unreachable.'
        }
        onRetry={() => void refetch()}
      />
    );
  }

  const confirmedCount = effectiveEvents.filter(
    (e) => e.classification === 'confirmed_loop' || (e.classification as string) === 'confirmed',
  ).length;
  const suspectedCount = effectiveEvents.filter(
    (e) => e.classification === 'suspected_pattern' || (e.classification as string) === 'suspected',
  ).length;
  const activeCount = effectiveEvents.filter((e) => e.status === 'active').length;

  return (
    <div className="space-y-6">
      {!useMockData && data?.meta.note && (
        <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#22C55E]/35 bg-[#22C55E]/8 px-4 py-3 text-xs text-[#86EFAC]">
          <div className="flex items-start gap-2.5">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p className="font-semibold">Loop Detection API Connected</p>
              <p className="mt-0.5 text-[#BBF7D0]/85">{data.meta.note}</p>
            </div>
          </div>
          <Badge tone="green" dot>Live</Badge>
        </div>
      )}
      {!useMockData && (
        <div className="tf-surface flex flex-wrap items-end gap-3 rounded-2xl p-4 text-xs">
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Repetition Threshold</span>
            <input type="number" min={2} max={50} value={cfgThreshold} onChange={(e) => setCfgThreshold(e.target.value)} className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Window (sec)</span>
            <input type="number" min={1} max={86400} value={cfgWindow} onChange={(e) => setCfgWindow(e.target.value)} className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Failure Threshold</span>
            <input type="number" min={2} max={50} value={cfgFailThreshold} onChange={(e) => setCfgFailThreshold(e.target.value)} className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
          </label>
          <button type="button" onClick={() => void handleSaveLoopConfig()} className="tf-btn-primary rounded-lg px-3.5 py-1.5 text-xs font-medium">
            Save Thresholds
          </button>
          {cfgMsg && <span className="text-[11px] text-tf-text">{cfgMsg}</span>}
        </div>
      )}
      {/* KPI cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Total Detected"
          value={String(effectiveEvents.length)}
          icon={Repeat2}
          accent="purple"
          footer={`${formatCompactNumber(loopsData.totals.totalWastedTokens)} est. repeated tokens`}
        />
        <MetricCard
          title="Active Alerts"
          value={String(activeCount)}
          icon={ShieldAlert}
          accent="red"
          footer={`${formatCurrency(loopsData.totals.totalWastedCost)} est. waste reported`}
        />
        <MetricCard
          title="Confirmed Loops"
          value={String(confirmedCount)}
          icon={AlertOctagon}
          accent="orange"
          footer="Exact payload / zero mutation match"
        />
        <MetricCard
          title="Suspected Patterns"
          value={String(suspectedCount)}
          icon={AlertTriangle}
          accent="cyan"
          footer="Needs review — may be benign retry"
        />
      </div>

      {/* Classification legend callout */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="flex items-start gap-3 rounded-2xl border border-tf-secondary/25 bg-tf-secondary/6 p-4">
          <AlertOctagon className="mt-0.5 h-5 w-5 shrink-0 text-tf-secondary" />
          <div className="text-xs">
            <h3 className="font-semibold text-tf-secondary-text">Confirmed Loops</h3>
            <p className="mt-1 text-[#A1A1AA]">
              High-confidence repetitive cycles where identical request signatures execute repeatedly
              inside a tight time window without progressing workflow state.
            </p>
          </div>
        </div>
        <div className="flex items-start gap-3 rounded-2xl border border-[#F59E0B]/25 bg-[#F59E0B]/6 p-4">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[#FBBF24]" />
          <div className="text-xs">
            <h3 className="font-semibold text-[#FCD34D]">Suspected Repeated-Request Patterns</h3>
            <p className="mt-1 text-[#A1A1AA]">
              Near-identical calls flagged heuristically. Not yet confirmed as infinite loops — may
              represent legitimate pagination, uncached queries, or transient backoff retries.
            </p>
          </div>
        </div>
      </div>

      {/* Frequency chart */}
      <ChartFrame
        title="Loop Detection Frequency"
        subtitle="Weekly count comparing confirmed loops against suspected repeated-request patterns"
        legend={[
          { label: 'Confirmed Loops', color: CHART_COLORS.red },
          { label: 'Suspected Patterns', color: CHART_COLORS.orange },
        ]}
      >
        <div className="h-[240px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={loopsData.frequencySeries} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey="label"
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
              />
              <YAxis
                allowDecimals={false}
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                width={36}
              />
              <Tooltip content={<ChartTooltip />} />
              <Bar dataKey="confirmed" name="Confirmed Loops" fill={CHART_COLORS.red} radius={[4, 4, 0, 0]} maxBarSize={28} />
              <Bar dataKey="suspected" name="Suspected Patterns" fill={CHART_COLORS.orange} radius={[4, 4, 0, 0]} maxBarSize={28} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </ChartFrame>

      {/* Loop history table */}
      <DataTableShell
        title="Detected Loop & Pattern History"
        subtitle="Inspect signatures or update triage status interactively"
        toolbar={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={classFilter}
              onChange={(e) => setClassFilter(e.target.value as 'all' | LoopClassification)}
              aria-label="Filter by classification"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Classifications</option>
              <option value="confirmed_loop">Confirmed Loops</option>
              <option value="suspected_pattern">Suspected Patterns</option>
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'all' | LoopStatus)}
              aria-label="Filter by loop status"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Statuses</option>
              <option value="active">Active</option>
              <option value="investigating">Investigating</option>
              <option value="resolved">Resolved</option>
            </select>
            <button
              type="button"
              onClick={() => void refetch()}
              disabled={isFetching}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF] hover:border-tf-primary/50 disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${isFetching ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        }
        footer={<span>Showing {filteredEvents.length} of {effectiveEvents.length} detection events</span>}
      >
        {filteredEvents.length === 0 ? (
          <div className="p-6">
            <EmptyState
              title="No matching loop events"
              description="Adjust your classification, status, or search filters."
            />
          </div>
        ) : (
          <table className="w-full min-w-[900px] text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Classification</th>
                <th className="px-5 py-3 font-medium">Agent &amp; Reason</th>
                <th className="px-5 py-3 font-medium">Provider / Model</th>
                <th className="px-5 py-3 text-right font-medium">Frequency</th>
                <th className="px-5 py-3 font-medium">Severity</th>
                <th className="px-5 py-3 font-medium">Prevention / Status</th>
                <th className="px-5 py-3 font-medium">Detected</th>
                <th className="px-5 py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filteredEvents.map((ev) => {
                const prev = getPreventionLabel(ev);
                return (
                <tr key={ev.id} className="transition-colors hover:bg-[#171717]/60">
                  <td className="px-5 py-3">
                    <LoopClassificationBadge classification={ev.classification} />
                    <p className="mt-1 font-mono text-[10px] text-slate-500">
                      {ev.confidencePercent}% confidence
                    </p>
                  </td>
                  <td className="max-w-[230px] px-5 py-3">
                    <p className="font-mono text-[11px] font-medium text-[#FFFFFF]">{ev.clientApp}</p>
                    <p className="mt-0.5 line-clamp-2 text-[11px] text-[#A1A1AA]" title={ev.summary}>
                      {ev.summary}
                    </p>
                    <p className="mt-0.5 font-mono text-[10px] text-slate-500">{ev.signature}</p>
                  </td>
                  <td className="px-5 py-3">
                    <p className="font-medium text-[#FFFFFF]">{ev.model}</p>
                    <p className="text-[11px] text-[#A1A1AA]">{ev.provider}</p>
                  </td>
                  <td className="px-5 py-3 text-right font-mono tabular-nums">
                    <p className="font-semibold text-[#FFFFFF]">{ev.repeatCount}x</p>
                    <p className="text-[10px] text-[#A1A1AA]">in {ev.windowSeconds}s</p>
                  </td>
                  <td className="px-5 py-3">
                    <SeverityBadge severity={ev.severity} />
                  </td>
                  <td className="px-5 py-3">
                    <div className="flex flex-col items-start gap-1">
                      <LoopStatusBadge status={ev.status} />
                      <Badge tone={prev.tone}>{prev.label}</Badge>
                    </div>
                  </td>
                  <td className="px-5 py-3 text-[#A1A1AA]">{formatTimestamp(ev.detectedAt)}</td>
                  <td className="px-5 py-3 text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setSelectedLoop(ev)}
                        className="rounded-lg border border-slate-700/70 bg-slate-800/60 px-2 py-1 text-[11px] text-[#FFFFFF] transition hover:border-tf-primary/50"
                      >
                        Inspect
                      </button>
                      {ev.status !== 'resolved' ? (
                        <button
                          type="button"
                          onClick={() => setLoopStatus(ev.id, 'resolved')}
                          className="inline-flex items-center gap-1 rounded-lg border border-[#22C55E]/35 bg-[#22C55E]/10 px-2 py-1 text-[11px] text-[#4ADE80] transition hover:bg-[#22C55E]/20"
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          Resolve
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setLoopStatus(ev.id, 'active')}
                          className="rounded-lg border border-[#F59E0B]/35 bg-[#F59E0B]/10 px-2 py-1 text-[11px] text-[#FCD34D] transition hover:bg-[#F59E0B]/20"
                        >
                          Reopen
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </DataTableShell>

      {/* Loop inspector modal */}
      {selectedLoop && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="Loop detection details"
        >
          <div className="w-full max-w-lg rounded-2xl border border-slate-700/70 bg-[#0A0A0A] p-6 shadow-2xl shadow-black/80">
            <div className="flex items-start justify-between gap-4 border-b border-slate-700/45 pb-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <LoopClassificationBadge classification={selectedLoop.classification} />
                  <SeverityBadge severity={selectedLoop.severity} />
                </div>
                <p className="mt-2 font-mono text-xs text-tf-soft">
                  {selectedLoop.id} • {selectedLoop.signature}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedLoop(null)}
                aria-label="Close loop details"
                className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-slate-800 hover:text-[#FFFFFF]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="mt-4 rounded-xl border border-slate-700/40 bg-[#111111]/80 p-3.5 text-xs leading-relaxed text-[#E2E8F0]">
              {selectedLoop.summary}
            </p>

            <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
              {[
                ['Provider / Model', `${selectedLoop.provider} / ${selectedLoop.model}`],
                ['Client App', selectedLoop.clientApp],
                ['Endpoint', selectedLoop.endpoint],
                ['Confidence', `${selectedLoop.confidencePercent}%`],
                ['Repeat Frequency', `${selectedLoop.repeatCount}x in ${selectedLoop.windowSeconds}s`],
                ['Est. Wasted Tokens', formatCompactNumber(selectedLoop.estimatedWastedTokens)],
                ['Est. Wasted Cost', formatCurrency(selectedLoop.estimatedWastedCost)],
                ['Last Seen', formatTimestamp(selectedLoop.lastSeenAt)],
              ].map(([label, val]) => (
                <div key={label} className="rounded-xl border border-slate-700/35 bg-[#111111]/60 p-3">
                  <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">{label}</p>
                  <p className="mt-1 break-all font-mono text-[11px] font-medium text-[#FFFFFF]">{val}</p>
                </div>
              ))}
            </div>

            <div className="mt-5 flex flex-wrap justify-between gap-2">
              <div className="flex gap-2">
                {(['active', 'investigating', 'resolved'] as LoopStatus[]).map((st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => {
                      setLoopStatus(selectedLoop.id, st);
                      setSelectedLoop({ ...selectedLoop, status: st });
                    }}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-medium capitalize transition ${
                      selectedLoop.status === st
                        ? 'border-tf-primary bg-tf-primary/20 text-[#FFFFFF]'
                        : 'border-slate-700 bg-slate-800/60 text-[#A1A1AA] hover:text-[#FFFFFF]'
                    }`}
                  >
                    {st}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => setSelectedLoop(null)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-1.5 text-xs font-medium text-[#FFFFFF] hover:bg-slate-700"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
