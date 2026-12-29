import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Info,
  Shield,
  ShieldAlert,
  ShieldOff,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { MetricCard } from '@/components/cards/MetricCard';
import { Badge, SeverityBadge } from '@/components/cards/Badge';
import { EmptyState } from '@/components/cards/StateViews';
import { DataTableShell } from '@/components/tables/DataTableShell';
import { getDemoProtectionSnapshot } from '@/services/protectionMockData';
import { PLANNED_BACKEND_FEATURES } from '@/services/config';
import { useAppState } from '@/hooks/useAppState';
import {
  formatCompactNumber,
  formatCurrency,
  formatTimestamp,
} from '@/utils/format';
import { cn } from '@/utils/cn';
import type {
  PreventionAction,
  ProtectionEvent,
  ProtectionState,
} from '@/types/api';

const STATE_META: Record<
  ProtectionState,
  { label: string; badgeTone: 'green' | 'slate' | 'orange' | 'red'; icon: typeof Shield; desc: string }
> = {
  active: {
    label: 'Active (Verified)',
    badgeTone: 'green',
    icon: Shield,
    desc: 'Backend confirmed enforcement policies are actively protecting AI traffic.',
  },
  inactive: {
    label: 'Inactive',
    badgeTone: 'slate',
    icon: ShieldOff,
    desc: 'Runtime enforcement is paused. Telemetry may still be observed.',
  },
  warning: {
    label: 'Warning',
    badgeTone: 'orange',
    icon: ShieldAlert,
    desc: 'One or more policies degraded or approaching enforcement threshold.',
  },
  unavailable: {
    label: 'Unavailable / Unverified',
    badgeTone: 'red',
    icon: AlertTriangle,
    desc: 'No verified backend runtime protection API responded. Enforcement status cannot be claimed as active.',
  },
};

function actionBadge(action: PreventionAction) {
  const map: Record<PreventionAction, { label: string; tone: 'red' | 'orange' | 'purple' | 'cyan' }> = {
    blocked: { label: 'Blocked', tone: 'red' },
    throttled: { label: 'Throttled', tone: 'orange' },
    alert_only: { label: 'Alert Only', tone: 'purple' },
    monitoring: { label: 'Monitoring', tone: 'cyan' },
  };
  const cfg = map[action];
  return <Badge tone={cfg.tone} dot>{cfg.label}</Badge>;
}

export function RuntimeProtectionPage() {
  const { globalSearch } = useAppState();
  const baseSnapshot = useMemo(() => getDemoProtectionSnapshot(), []);

  // Local preview policy toggles — never claimed as persisted backend enforcement.
  const [policyEnabled, setPolicyEnabled] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(baseSnapshot.policies.map((p) => [p.id, p.enabled])),
  );
  const [actionFilter, setActionFilter] = useState<'all' | PreventionAction>('all');
  const [selectedEvent, setSelectedEvent] = useState<ProtectionEvent | null>(null);
  const [previewNotice, setPreviewNotice] = useState<string | null>(null);

  // Honest status: never report `active` unless backendVerified === true.
  const effectiveStatus: ProtectionState = baseSnapshot.backendVerified
    ? baseSnapshot.status
    : 'unavailable';

  const statusInfo = STATE_META[effectiveStatus];
  const StatusIcon = statusInfo.icon;

  const filteredEvents = useMemo(() => {
    const q = globalSearch.trim().toLowerCase();
    return baseSnapshot.events.filter((ev) => {
      const matchAction = actionFilter === 'all' || ev.action === actionFilter;
      const matchSearch =
        !q ||
        ev.agent.toLowerCase().includes(q) ||
        ev.provider.toLowerCase().includes(q) ||
        ev.model.toLowerCase().includes(q) ||
        ev.policyName.toLowerCase().includes(q) ||
        ev.reason.toLowerCase().includes(q);
      return matchAction && matchSearch;
    });
  }, [baseSnapshot.events, actionFilter, globalSearch]);

  const enabledPoliciesCount = Object.values(policyEnabled).filter(Boolean).length;
  const blockedCount = baseSnapshot.events.filter((e) => e.action === 'blocked').length;

  const handleTogglePolicy = (id: string, name: string) => {
    setPolicyEnabled((prev) => {
      const next = !prev[id];
      setPreviewNotice(
        `Local preview updated: "${name}" set to ${next ? 'Enabled' : 'Disabled'}. Not sent to backend (API pending).`,
      );
      return { ...prev, [id]: next };
    });
  };

  return (
    <div className="space-y-6">
      {/* Honest Backend Availability Banner */}
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#FF2E88]/35 bg-[#FF2E88]/8 px-4 py-3 text-xs text-[#FF6EB0]">
        <div className="flex items-start gap-2.5">
          <StatusIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-0.5">
            <p className="font-semibold">
              Protection Status: {statusInfo.label} — Backend Verification Pending
            </p>
            <p className="text-[#FF6EB0]/85">
              {PLANNED_BACKEND_FEATURES.runtimeProtection}. Policies and events below are clearly
              labelled <strong>DEMO PREVIEW</strong> records and do not enforce live blocking.
            </p>
          </div>
        </div>
        <Badge tone={statusInfo.badgeTone} dot>
          {statusInfo.label}
        </Badge>
      </div>

      {/* KPI cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Protection Status"
          value="Unverified"
          icon={ShieldOff}
          accent="red"
          footer="Waiting for backend enforcement API"
        />
        <MetricCard
          title="Policies (Preview)"
          value={`${enabledPoliciesCount}/${baseSnapshot.policies.length}`}
          icon={SlidersHorizontal}
          accent="purple"
          footer="Local toggle preview only"
        />
        <MetricCard
          title="Sample Interventions"
          value={String(baseSnapshot.events.length)}
          icon={ShieldAlert}
          accent="orange"
          footer={`${blockedCount} blocked in demo history`}
        />
        <MetricCard
          title="Backend Sync"
          value="Pending"
          icon={CheckCircle2}
          accent="cyan"
          footer="Requires policy & event endpoints"
        />
      </div>

      {/* Status state reference strip */}
      <SurfaceCard
        title="Protection State Definitions"
        subtitle="Explicit state model rendered once backend verification is connected"
      >
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {(['active', 'inactive', 'warning', 'unavailable'] as ProtectionState[]).map((st) => {
            const meta = STATE_META[st];
            const Icon = meta.icon;
            const current = effectiveStatus === st;
            return (
              <div
                key={st}
                className={cn(
                  'rounded-xl border p-3.5 text-xs transition',
                  current
                    ? 'border-[#FF2E88]/45 bg-[#FF2E88]/10'
                    : 'border-slate-700/40 bg-[#0A0A0A]/70',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 font-semibold text-[#FFFFFF]">
                    <Icon className="h-3.5 w-3.5" />
                    {meta.label}
                  </span>
                  {current && <Badge tone="red">Current</Badge>}
                </div>
                <p className="mt-1.5 text-[11px] leading-relaxed text-[#A1A1AA]">{meta.desc}</p>
              </div>
            );
          })}
        </div>
      </SurfaceCard>

      {previewNotice && (
        <div
          role="status"
          className="flex items-center justify-between gap-3 rounded-xl border border-[#00A3FE]/30 bg-[#00A3FE]/10 px-4 py-2.5 text-xs text-[#7DD3FC]"
        >
          <span className="flex items-center gap-2">
            <Info className="h-4 w-4 shrink-0" />
            {previewNotice}
          </span>
          <button
            type="button"
            onClick={() => setPreviewNotice(null)}
            aria-label="Dismiss notice"
            className="text-[#7DD3FC] hover:text-white"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Policy overview + local configuration preview */}
      <SurfaceCard
        title="Policy Overview (Local Configuration Preview)"
        subtitle="Inspect guardrails and preview toggles before backend persistence is connected"
        action={<Badge tone="orange">DEMO PREVIEW</Badge>}
      >
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {baseSnapshot.policies.map((policy) => {
            const enabled = policyEnabled[policy.id] ?? policy.enabled;
            return (
              <div
                key={policy.id}
                className="flex flex-col justify-between gap-4 rounded-xl border border-slate-700/45 bg-[#0A0A0A]/85 p-4"
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-[#FFFFFF]">{policy.name}</h3>
                      {actionBadge(policy.action)}
                    </div>
                    <p className="mt-1.5 text-xs leading-relaxed text-[#A1A1AA]">
                      {policy.description}
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={enabled}
                    aria-label={`Toggle ${policy.name} preview`}
                    onClick={() => handleTogglePolicy(policy.id, policy.name)}
                    className={cn(
                      'relative h-6 w-11 shrink-0 rounded-full border transition-colors',
                      enabled ? 'border-[#00A3FE]/60 bg-[#00A3FE]' : 'border-slate-600 bg-slate-800',
                    )}
                  >
                    <span
                      className={cn(
                        'absolute top-0.5 h-4.5 w-4.5 rounded-full bg-white shadow transition-transform',
                        enabled ? 'left-[22px]' : 'left-0.5',
                      )}
                    />
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-slate-700/35 pt-3 text-[11px] text-[#A1A1AA]">
                  <span>
                    Threshold: <strong className="font-mono text-[#FFFFFF]">{policy.threshold}</strong>
                  </span>
                  <span>
                    Scope: <strong className="text-[#FFFFFF]">{policy.scope}</strong>
                  </span>
                  <span>
                    Demo triggers:{' '}
                    <strong className="font-mono text-[#FBBF24]">{policy.triggeredCount}</strong>
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </SurfaceCard>

      {/* Protection Event History */}
      <DataTableShell
        title="Protection Event History (Demo Sample)"
        subtitle="Click any event to inspect policy reason, agent context, and saved token estimate"
        toolbar={
          <select
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value as 'all' | PreventionAction)}
            aria-label="Filter by protection action"
            className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
          >
            <option value="all">All Actions</option>
            <option value="blocked">Blocked</option>
            <option value="throttled">Throttled</option>
            <option value="alert_only">Alert Only</option>
            <option value="monitoring">Monitoring</option>
          </select>
        }
        footer={
          <span>
            Showing {filteredEvents.length} of {baseSnapshot.events.length} demo preview events
          </span>
        }
      >
        {filteredEvents.length === 0 ? (
          <div className="p-6">
            <EmptyState
              title="No matching protection events"
              description="Reset the action filter or search query."
            />
          </div>
        ) : (
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Event ID</th>
                <th className="px-5 py-3 font-medium">Policy</th>
                <th className="px-5 py-3 font-medium">Agent / Model</th>
                <th className="px-5 py-3 font-medium">Action</th>
                <th className="px-5 py-3 font-medium">Severity</th>
                <th className="px-5 py-3 text-right font-medium">Est. Saved</th>
                <th className="px-5 py-3 text-right font-medium">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filteredEvents.map((ev) => (
                <tr
                  key={ev.id}
                  onClick={() => setSelectedEvent(ev)}
                  className="cursor-pointer transition-colors hover:bg-[#171717]/70"
                >
                  <td className="px-5 py-3 font-mono text-[#38BDF8]">{ev.id}</td>
                  <td className="px-5 py-3 font-medium text-[#FFFFFF]">{ev.policyName}</td>
                  <td className="px-5 py-3">
                    <p className="font-mono text-[11px] text-[#FFFFFF]">{ev.agent}</p>
                    <p className="text-[11px] text-[#A1A1AA]">
                      {ev.provider} • {ev.model}
                    </p>
                  </td>
                  <td className="px-5 py-3">{actionBadge(ev.action)}</td>
                  <td className="px-5 py-3">
                    <SeverityBadge severity={ev.severity} />
                  </td>
                  <td className="px-5 py-3 text-right font-mono tabular-nums text-[#4ADE80]">
                    {ev.tokensSavedEstimate !== null
                      ? `${formatCompactNumber(ev.tokensSavedEstimate)} tok`
                      : '—'}
                  </td>
                  <td className="px-5 py-3 text-right text-[#A1A1AA]">
                    {formatTimestamp(ev.timestamp)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </DataTableShell>

      {/* Event Details Modal */}
      {selectedEvent && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="Protection event details"
        >
          <div className="w-full max-w-lg rounded-2xl border border-slate-700/70 bg-[#0A0A0A] p-6 shadow-2xl shadow-black/80">
            <div className="flex items-start justify-between gap-4 border-b border-slate-700/45 pb-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  {actionBadge(selectedEvent.action)}
                  <SeverityBadge severity={selectedEvent.severity} />
                  <Badge tone="orange">DEMO</Badge>
                </div>
                <p className="mt-2 font-mono text-xs text-[#38BDF8]">
                  {selectedEvent.id} • {selectedEvent.policyName}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedEvent(null)}
                aria-label="Close event details"
                className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-slate-800 hover:text-[#FFFFFF]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-4 space-y-3 text-xs">
              <div className="rounded-xl border border-slate-700/40 bg-[#111111]/80 p-3.5">
                <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Detection Reason</p>
                <p className="mt-1 leading-relaxed text-[#FFFFFF]">{selectedEvent.reason}</p>
              </div>
              <div className="rounded-xl border border-slate-700/40 bg-[#111111]/60 p-3.5">
                <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Preview Summary</p>
                <p className="mt-1 leading-relaxed text-[#A1A1AA]">{selectedEvent.summary}</p>
              </div>
              <div className="grid grid-cols-2 gap-3">
                {[
                  ['Agent', selectedEvent.agent],
                  ['Provider / Model', `${selectedEvent.provider} / ${selectedEvent.model}`],
                  [
                    'Est. Tokens Saved',
                    selectedEvent.tokensSavedEstimate !== null
                      ? formatCompactNumber(selectedEvent.tokensSavedEstimate)
                      : 'Unavailable',
                  ],
                  [
                    'Est. Cost Saved',
                    selectedEvent.costSavedEstimate !== null
                      ? formatCurrency(selectedEvent.costSavedEstimate)
                      : 'Unavailable',
                  ],
                ].map(([label, val]) => (
                  <div
                    key={label}
                    className="rounded-xl border border-slate-700/35 bg-[#111111]/60 p-3"
                  >
                    <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">{label}</p>
                    <p className="mt-1 font-mono text-[11px] font-medium text-[#FFFFFF]">{val}</p>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={() => setSelectedEvent(null)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-[#FFFFFF] hover:bg-slate-700"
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
