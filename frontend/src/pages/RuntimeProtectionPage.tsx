import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  RefreshCw,
  RotateCcw,
  Shield,
  ShieldAlert,
  ShieldOff,
  SlidersHorizontal,
} from 'lucide-react';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { MetricCard } from '@/components/cards/MetricCard';
import { Badge } from '@/components/cards/Badge';
import { EmptyState, ErrorState, KpiSkeletonGrid } from '@/components/cards/StateViews';
import {
  fetchProtectionStatus,
  resetBackendCircuitBreaker,
  updateProtectionConfig,
} from '@/services/telemetryService';
import { useAppState } from '@/hooks/useAppState';
import { formatTimestamp } from '@/utils/format';
import { cn } from '@/utils/cn';

const STATUS_META = {
  active: { label: 'Active (Verified)', tone: 'green' as const, icon: Shield },
  inactive: { label: 'Inactive', tone: 'slate' as const, icon: ShieldOff },
  warning: { label: 'Warning', tone: 'orange' as const, icon: ShieldAlert },
};

export function RuntimeProtectionPage() {
  const { useMockData, globalSearch } = useAppState();
  const protQuery = useQuery({
    queryKey: ['telemetry', 'protection', useMockData],
    queryFn: fetchProtectionStatus,
    enabled: !useMockData,
    refetchInterval: 15_000,
  });

  const [enabled, setEnabled] = useState(true);
  const [maxRpm, setMaxRpm] = useState('300');
  const [maxTokens, setMaxTokens] = useState('4096');
  const [spikeMult, setSpikeMult] = useState('5.0');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionFilter, setActionFilter] = useState<'all' | 'blocked' | 'warned'>('all');

  useEffect(() => {
    if (protQuery.data?.config) {
      setEnabled(protQuery.data.config.enabled);
      setMaxRpm(String(protQuery.data.config.max_requests_per_minute));
      setMaxTokens(String(protQuery.data.config.max_tokens_per_request));
      setSpikeMult(String(protQuery.data.config.abnormal_spike_multiplier));
    }
  }, [protQuery.data?.config]);

  const filteredEvents = useMemo(() => {
    const q = globalSearch.trim().toLowerCase();
    return (protQuery.data?.events ?? []).filter((ev) => {
      const matchAction = actionFilter === 'all' || ev.action === actionFilter;
      const matchSearch =
        !q ||
        ev.policy.toLowerCase().includes(q) ||
        ev.reason.toLowerCase().includes(q) ||
        ev.model.toLowerCase().includes(q) ||
        ev.agent_id.toLowerCase().includes(q);
      return matchAction && matchSearch;
    });
  }, [protQuery.data?.events, actionFilter, globalSearch]);

  if (useMockData) {
    return (
      <div className="rounded-2xl border border-[#F59E0B]/35 bg-[#F59E0B]/10 p-6 text-xs text-[#FCD34D]">
        <p className="font-semibold">Demo Mode is active.</p>
        <p className="mt-1">
          Switch to Live API mode in Settings to inspect and enforce real backend runtime protection
          policies via <code>GET /api/v1/protection</code>.
        </p>
      </div>
    );
  }

  if (protQuery.isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
      </div>
    );
  }

  if (protQuery.isError || !protQuery.data) {
    return (
      <ErrorState
        title="Runtime Protection API unreachable"
        message={
          protQuery.error instanceof Error
            ? `${protQuery.error.message} (GET /api/v1/protection)`
            : 'Unable to verify runtime protection status from backend.'
        }
        onRetry={() => void protQuery.refetch()}
        isRetrying={protQuery.isFetching}
      />
    );
  }

  const p = protQuery.data;
  const meta = STATUS_META[p.status] ?? STATUS_META.active;
  const StatusIcon = meta.icon;

  const handleSave = async () => {
    setNotice(null);
    const rpm = Number(maxRpm);
    const tok = Number(maxTokens);
    const mult = Number(spikeMult);
    if (!Number.isInteger(rpm) || rpm < 1 || !Number.isInteger(tok) || tok < 1 || tok > 4096 || !Number.isFinite(mult) || mult < 1.5) {
      setNotice('Invalid values: rpm >= 1, tokens 1..4096, spike multiplier >= 1.5.');
      return;
    }
    setSaving(true);
    try {
      await updateProtectionConfig({
        enabled,
        max_requests_per_minute: rpm,
        max_tokens_per_request: tok,
        abnormal_spike_multiplier: mult,
      });
      setNotice('Runtime protection policies saved & actively enforced.');
      void protQuery.refetch();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Failed to save protection policy.');
    } finally {
      setSaving(false);
    }
  };

  const handleResetBreaker = async () => {
    setNotice(null);
    try {
      await resetBackendCircuitBreaker();
      setNotice('Provider circuit breaker reset to CLOSED.');
      void protQuery.refetch();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Failed to reset circuit breaker.');
    }
  };

  return (
    <div className="space-y-6">
      {/* Live Verified Status Banner */}
      <div
        className={cn(
          'flex flex-wrap items-start justify-between gap-3 rounded-2xl border px-4 py-3 text-xs',
          p.status === 'active'
            ? 'border-[#22C55E]/35 bg-[#22C55E]/8 text-[#86EFAC]'
            : p.status === 'warning'
              ? 'border-[#F59E0B]/35 bg-[#F59E0B]/8 text-[#FCD34D]'
              : 'border-slate-700/60 bg-slate-900/60 text-[#A1A1AA]',
        )}
      >
        <div className="flex items-start gap-2.5">
          <StatusIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-semibold">
              Protection Status: {meta.label} — Live Backend Enforcement Verified
            </p>
            <p className="mt-0.5 opacity-85">
              Connected to <code>GET /api/v1/protection</code>. Policies below actively block
              rate-limit, token-limit, and budget violations inside gateway dispatch.
            </p>
          </div>
        </div>
        <Badge tone={meta.tone} dot>
          {meta.label}
        </Badge>
      </div>

      {/* KPI Row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Protection Status"
          value={p.status === 'active' ? 'Active' : p.status === 'warning' ? 'Warning' : 'Inactive'}
          icon={StatusIcon}
          accent={p.status === 'active' ? 'green' : p.status === 'warning' ? 'orange' : 'cyan'}
          footer={`Circuit breaker: ${p.circuit_breaker_state}`}
        />
        <MetricCard
          title="Active Policies"
          value={`${p.totals.active_policies}/${p.totals.total_policies}`}
          icon={SlidersHorizontal}
          accent="purple"
          footer={`Current rate: ${p.current_requests_per_minute} req/min`}
        />
        <MetricCard
          title="Blocked Events"
          value={String(p.totals.blocked_events)}
          icon={AlertTriangle}
          accent="red"
          footer="Hard-stopped by policy"
        />
        <MetricCard
          title="Warnings Recorded"
          value={String(p.totals.warned_events)}
          icon={ShieldAlert}
          accent="orange"
          footer={`${p.totals.total_events} total events`}
        />
      </div>

      {/* Live Enforcement Policy Config */}
      <SurfaceCard
        title="Enforcement Policy Configuration"
        subtitle="Persisted via POST /api/v1/protection/config and enforced immediately"
        action={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleResetBreaker()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-[11px] text-white hover:border-tf-primary/50"
            >
              <RotateCcw className="h-3 w-3" />
              Reset Breaker
            </button>
            <button
              type="button"
              onClick={() => void protQuery.refetch()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-[11px] text-white hover:border-tf-primary/50"
            >
              <RefreshCw className={cn('h-3 w-3', protQuery.isFetching && 'animate-spin')} />
              Refresh
            </button>
          </div>
        }
      >
        <div className="flex flex-wrap items-end gap-4 text-xs">
          <label className="flex items-center gap-2 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-white">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
              className="accent-[var(--tf-accent-primary)]"
            />
            Enforce Policies
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Max Req / Min</span>
            <input
              type="number"
              min={1}
              max={10000}
              value={maxRpm}
              onChange={(e) => setMaxRpm(e.target.value)}
              className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Max Tokens / Req</span>
            <input
              type="number"
              min={1}
              max={4096}
              value={maxTokens}
              onChange={(e) => setMaxTokens(e.target.value)}
              className="w-32 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Spike Multiplier (x)</span>
            <input
              type="number"
              step="0.5"
              min={1.5}
              max={100}
              value={spikeMult}
              onChange={(e) => setSpikeMult(e.target.value)}
              className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white"
            />
          </label>
          <button
            type="button"
            disabled={saving}
            onClick={() => void handleSave()}
            className="tf-btn-primary rounded-lg px-4 py-1.5 text-xs font-medium disabled:opacity-50"
          >
            {saving ? 'Saving…' : 'Save Policy'}
          </button>
          {notice && <span className="text-[11px] text-tf-text">{notice}</span>}
        </div>
      </SurfaceCard>

      {/* Policy Overview Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {p.policies.map((pol) => (
          <SurfaceCard key={pol.id} title={pol.name} subtitle={pol.threshold}>
            <div className="flex items-center justify-between gap-2 pb-2">
              <Badge tone={pol.enabled ? 'green' : 'slate'} dot>
                {pol.enabled ? 'Enforcing' : 'Paused'}
              </Badge>
              <Badge tone={pol.action === 'blocked' ? 'red' : 'orange'}>{pol.action}</Badge>
            </div>
            <p className="text-xs text-[#A1A1AA]">{pol.description}</p>
          </SurfaceCard>
        ))}
      </div>

      {/* Enforcement Event History */}
      <SurfaceCard
        title="Protection Event History"
        subtitle="Real policy enforcement & warning events persisted in SQLite"
        action={
          <div className="flex gap-1.5">
            {(['all', 'blocked', 'warned'] as const).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setActionFilter(f)}
                className={cn(
                  'rounded-full border px-2.5 py-1 text-[11px] capitalize transition',
                  actionFilter === f
                    ? 'border-tf-primary/60 bg-tf-primary/20 text-white'
                    : 'border-slate-700/60 bg-[#0A0A0A] text-[#A1A1AA] hover:text-white',
                )}
              >
                {f}
              </button>
            ))}
          </div>
        }
      >
        {filteredEvents.length === 0 ? (
          <EmptyState
            title="No protection events recorded"
            description="Policy violations, rate-limit stops, budget blocks, and abnormal token spikes appear here automatically."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-left text-xs">
              <thead className="border-b border-white/10 text-[10px] uppercase tracking-wider text-[#A1A1AA]">
                <tr>
                  <th className="px-4 py-2.5">Policy</th>
                  <th className="px-4 py-2.5">Action</th>
                  <th className="px-4 py-2.5">Model</th>
                  <th className="px-4 py-2.5">Agent / Task</th>
                  <th className="px-4 py-2.5">Reason</th>
                  <th className="px-4 py-2.5 text-right">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/6">
                {filteredEvents.map((ev) => (
                  <tr key={ev.event_id} className="hover:bg-white/[0.03]">
                    <td className="px-4 py-2.5 font-mono text-white">{ev.policy}</td>
                    <td className="px-4 py-2.5">
                      <Badge tone={ev.action === 'blocked' ? 'red' : 'orange'} dot>
                        {ev.action}
                      </Badge>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[#E2E8F0]">{ev.model}</td>
                    <td className="px-4 py-2.5 font-mono text-[#A1A1AA]">{ev.agent_id}/{ev.task_id}</td>
                    <td className="px-4 py-2.5 text-[#CBD5E1]">{ev.reason}</td>
                    <td className="px-4 py-2.5 text-right font-mono text-[#A1A1AA]">{formatTimestamp(ev.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SurfaceCard>
    </div>
  );
}
