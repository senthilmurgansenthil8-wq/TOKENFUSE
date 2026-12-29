import { useMemo, useState } from 'react';
import {
  AlertOctagon,
  AlertTriangle,
  Bell,
  CheckCheck,
  Info,
} from 'lucide-react';
import { MetricCard } from '@/components/cards/MetricCard';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import {
  EmptyState,
  ErrorState,
  KpiSkeletonGrid,
  TableSkeleton,
} from '@/components/cards/StateViews';
import { AlertItem } from '@/components/alerts/AlertItem';
import { useAppState } from '@/hooks/useAppState';
import { useAlerts } from '@/hooks/useTelemetry';
import { cn } from '@/utils/cn';
import type { AlertSeverity } from '@/types/api';

export function SystemAlertsPage() {
  const {
    globalSearch,
    alertOverrides,
    toggleAlertRead,
    acknowledgeAlert,
    markAllAlertsRead,
  } = useAppState();
  const { data, isLoading, isError, error, refetch } = useAlerts();

  const [severityFilter, setSeverityFilter] = useState<'all' | AlertSeverity>('all');
  const [readFilter, setReadFilter] = useState<'all' | 'unread' | 'read'>('all');

  const effectiveAlerts = useMemo(() => {
    const raw = data?.data.alerts ?? [];
    return raw.map((a) => ({
      ...a,
      read: alertOverrides[a.id]?.read ?? a.read,
      acknowledged: alertOverrides[a.id]?.acknowledged ?? a.acknowledged,
    }));
  }, [data?.data.alerts, alertOverrides]);

  const filteredAlerts = useMemo(() => {
    const q = globalSearch.trim().toLowerCase();
    return effectiveAlerts.filter((a) => {
      const matchSev = severityFilter === 'all' || a.severity === severityFilter;
      const matchRead =
        readFilter === 'all' || (readFilter === 'unread' ? !a.read : a.read);
      const matchSearch =
        !q ||
        a.title.toLowerCase().includes(q) ||
        a.description.toLowerCase().includes(q) ||
        a.source.toLowerCase().includes(q) ||
        a.category.toLowerCase().includes(q);
      return matchSev && matchRead && matchSearch;
    });
  }, [effectiveAlerts, severityFilter, readFilter, globalSearch]);

  if (isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <TableSkeleton rows={5} />
      </div>
    );
  }

  if (isError) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : undefined}
        onRetry={() => void refetch()}
      />
    );
  }

  const countBy = (sev: AlertSeverity) => effectiveAlerts.filter((a) => a.severity === sev).length;
  const unreadCount = effectiveAlerts.filter((a) => !a.read).length;

  const severityTabs: Array<{ value: 'all' | AlertSeverity; label: string }> = [
    { value: 'all', label: `All (${effectiveAlerts.length})` },
    { value: 'critical', label: `Critical (${countBy('critical')})` },
    { value: 'high', label: `High (${countBy('high')})` },
    { value: 'medium', label: `Medium (${countBy('medium')})` },
    { value: 'low', label: `Low (${countBy('low')})` },
  ];

  return (
    <div className="space-y-6">
      {/* KPI row — clickable quick filters */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === 'critical' ? 'all' : 'critical')}
          className="text-left"
        >
          <MetricCard
            title="Critical Alerts"
            value={String(countBy('critical'))}
            icon={AlertOctagon}
            accent="red"
            footer="Click to filter critical"
          />
        </button>
        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === 'high' ? 'all' : 'high')}
          className="text-left"
        >
          <MetricCard
            title="High Priority"
            value={String(countBy('high'))}
            icon={AlertTriangle}
            accent="orange"
            footer="Click to filter high priority"
          />
        </button>
        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === 'medium' ? 'all' : 'medium')}
          className="text-left"
        >
          <MetricCard
            title="Medium Priority"
            value={String(countBy('medium'))}
            icon={Bell}
            accent="purple"
            footer="Click to filter medium priority"
          />
        </button>
        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === 'low' ? 'all' : 'low')}
          className="text-left"
        >
          <MetricCard
            title="Low Priority"
            value={String(countBy('low'))}
            icon={Info}
            accent="cyan"
            footer={`${unreadCount} total unread alerts`}
          />
        </button>
      </div>

      {/* Alert feed */}
      <SurfaceCard
        title="Alert History & Triage"
        subtitle="Filter by severity or read status, mark read, or acknowledge incidents"
        action={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={readFilter}
              onChange={(e) => setReadFilter(e.target.value as 'all' | 'unread' | 'read')}
              aria-label="Filter by read status"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Status</option>
              <option value="unread">Unread Only</option>
              <option value="read">Read Only</option>
            </select>
            <button
              type="button"
              onClick={() => markAllAlertsRead(effectiveAlerts.map((a) => a.id))}
              disabled={unreadCount === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#00A3FE]/40 bg-[#00A3FE]/15 px-3 py-1.5 text-xs font-medium text-[#7DD3FC] transition hover:bg-[#00A3FE]/25 disabled:opacity-40"
            >
              <CheckCheck className="h-3.5 w-3.5" />
              Mark All Read
            </button>
          </div>
        }
      >
        <div className="mb-4 flex flex-wrap gap-2">
          {severityTabs.map((tab) => (
            <button
              key={tab.value}
              type="button"
              onClick={() => setSeverityFilter(tab.value)}
              className={cn(
                'rounded-full border px-3 py-1 text-xs font-medium transition',
                severityFilter === tab.value
                  ? 'border-[#00A3FE]/60 bg-[#00A3FE]/20 text-[#FFFFFF]'
                  : 'border-slate-700/50 bg-[#0A0A0A] text-[#A1A1AA] hover:text-[#FFFFFF]',
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {filteredAlerts.length === 0 ? (
          <EmptyState
            title="No alerts match your filters"
            description="Try switching severity or read filters back to All."
          />
        ) : (
          <div className="space-y-3">
            {filteredAlerts.map((alert) => (
              <AlertItem
                key={alert.id}
                alert={alert}
                onToggleRead={() => toggleAlertRead(alert.id, alert.read)}
                onAcknowledge={acknowledgeAlert}
              />
            ))}
          </div>
        )}
      </SurfaceCard>
    </div>
  );
}
