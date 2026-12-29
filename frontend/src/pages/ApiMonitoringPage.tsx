import { useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Clock,
  Download,
  RefreshCw,
  Send,
  Timer,
  X,
  XCircle,
} from 'lucide-react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { MetricCard } from '@/components/cards/MetricCard';
import { RequestStatusBadge } from '@/components/cards/Badge';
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
import { ChatTesterPanel } from '@/components/gateway/ChatTesterPanel';
import { useAppState } from '@/hooks/useAppState';
import { useMonitoringRequests } from '@/hooks/useTelemetry';
import { cn } from '@/utils/cn';
import {
  exportToCsv,
  formatCurrency,
  formatLatency,
  formatPercent,
  formatTimestamp,
} from '@/utils/format';
import type { ApiRequestLog, RequestStatus } from '@/types/api';

export function ApiMonitoringPage() {
  const { globalSearch, timeRange, refreshModeLabel } = useAppState();
  const { data, isLoading, isFetching, isError, error, refetch } = useMonitoringRequests();

  const [activeTab, setActiveTab] = useState<'requests' | 'chat'>('requests');
  const [statusFilter, setStatusFilter] = useState<'all' | RequestStatus>('all');
  const [providerFilter, setProviderFilter] = useState('all');
  const [agentFilter, setAgentFilter] = useState('all');
  const [selectedReq, setSelectedReq] = useState<ApiRequestLog | null>(null);

  const monitoring = data?.data;

  const agents = useMemo(() => {
    const list = monitoring?.requests ?? [];
    return Array.from(new Set(list.map((r) => r.clientApp))).sort();
  }, [monitoring?.requests]);

  const filteredRequests = useMemo(() => {
    const list = monitoring?.requests ?? [];
    const q = globalSearch.trim().toLowerCase();
    return list.filter((r) => {
      const matchStatus = statusFilter === 'all' || r.status === statusFilter;
      const matchProvider = providerFilter === 'all' || r.provider === providerFilter;
      const matchAgent = agentFilter === 'all' || r.clientApp === agentFilter;
      const matchSearch =
        !q ||
        r.id.toLowerCase().includes(q) ||
        r.provider.toLowerCase().includes(q) ||
        r.model.toLowerCase().includes(q) ||
        r.endpoint.toLowerCase().includes(q) ||
        r.clientApp.toLowerCase().includes(q) ||
        r.traceId.toLowerCase().includes(q);
      return matchStatus && matchProvider && matchAgent && matchSearch;
    });
  }, [monitoring?.requests, statusFilter, providerFilter, agentFilter, globalSearch]);

  if (isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <ChartSkeleton height={250} />
        <TableSkeleton rows={6} />
      </div>
    );
  }

  if (isError || !monitoring) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : undefined}
        onRetry={() => void refetch()}
      />
    );
  }

  const { totals, latencySeries, providers } = monitoring;

  const handleExport = () => {
    exportToCsv(
      `tokenfuse-api-requests-${timeRange}.csv`,
      filteredRequests.map((r) => ({
        id: r.id,
        timestamp: r.timestamp,
        provider: r.provider,
        model: r.model,
        endpoint: r.endpoint,
        totalTokens: r.totalTokens,
        latencyMs: r.latencyMs,
        status: r.status,
        httpStatus: r.httpStatus,
        cost: r.cost,
        clientApp: r.clientApp,
        traceId: r.traceId,
      })),
      [
        { key: 'id', label: 'Request ID' },
        { key: 'timestamp', label: 'Timestamp' },
        { key: 'provider', label: 'Provider' },
        { key: 'model', label: 'Model' },
        { key: 'endpoint', label: 'Endpoint' },
        { key: 'totalTokens', label: 'Total Tokens' },
        { key: 'latencyMs', label: 'Latency (ms)' },
        { key: 'status', label: 'Status' },
        { key: 'httpStatus', label: 'HTTP' },
        { key: 'cost', label: 'Cost (USD)' },
        { key: 'clientApp', label: 'Client App' },
        { key: 'traceId', label: 'Trace ID' },
      ],
    );
  };

  return (
    <div className="space-y-6">
      {/* Mode switcher & honest refresh indicator */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="inline-flex w-fit rounded-xl border border-slate-700/60 bg-[#0A0A0A] p-1">
          <button
            type="button"
            onClick={() => setActiveTab('requests')}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition',
              activeTab === 'requests'
                ? 'border border-tf-primary/40 bg-tf-primary/20 text-[#FFFFFF]'
                : 'text-[#A1A1AA] hover:text-[#FFFFFF]',
            )}
          >
            <Activity className="h-3.5 w-3.5" />
            Request History
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('chat')}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition',
              activeTab === 'chat'
                ? 'border border-tf-primary/40 bg-tf-primary/20 text-tf-text'
                : 'text-[#A1A1AA] hover:text-[#FFFFFF]',
            )}
          >
            <Send className="h-3.5 w-3.5" />
            Live Chat Tester
          </button>
        </div>

        <div className="flex items-center gap-2 text-[11px] text-[#A1A1AA]">
          <span className="rounded-full border border-slate-700/50 bg-[#0A0A0A] px-2.5 py-1">
            {refreshModeLabel}
          </span>
          <button
            type="button"
            onClick={() => void refetch()}
            disabled={isFetching}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1 text-[11px] font-medium text-[#FFFFFF] transition hover:border-tf-primary/50 disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3 w-3', isFetching && 'animate-spin')} />
            Refresh
          </button>
        </div>
      </div>

      {activeTab === 'chat' ? (
        <ChatTesterPanel />
      ) : (
        <>
          {/* KPI row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Total Requests"
          value={String(totals.total)}
          icon={Activity}
          accent="purple"
          footer={`Avg latency ${formatLatency(totals.avgLatencyMs)} • P95 ${formatLatency(totals.p95LatencyMs)}`}
        />
        <MetricCard
          title="Successful"
          value={String(totals.successful)}
          icon={CheckCircle2}
          accent="green"
          footer={`${formatPercent(totals.successRatePercent)} success rate`}
        />
        <MetricCard
          title="Failed / Rate Limited"
          value={String(totals.failed + totals.rateLimited)}
          icon={XCircle}
          accent="red"
          footer={`${totals.failed} failed • ${totals.rateLimited} rate limited`}
        />
        <MetricCard
          title="Pending"
          value={String(totals.pending)}
          icon={Clock}
          accent="cyan"
          footer="In-flight streaming / queued requests"
        />
      </div>

      {/* Latency trend chart */}
      <ChartFrame
        title="API Response Time Trend"
        subtitle="Average end-to-end provider response latency across intervals"
        action={
          <span className="inline-flex items-center gap-1.5 rounded-full border border-tf-primary/30 bg-tf-primary/10 px-2.5 py-1 font-mono text-[11px] text-tf-text">
            <Timer className="h-3.5 w-3.5" />
            P95: {formatLatency(totals.p95LatencyMs)}
          </span>
        }
        legend={[{ label: 'Avg Latency (ms)', color: CHART_COLORS.cyan }]}
      >
        <div className="h-[250px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={latencySeries} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey="label"
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
              />
              <YAxis
                tickFormatter={(v: number) => `${v}ms`}
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                width={56}
              />
              <Tooltip content={<ChartTooltip valueFormatter={(val) => formatLatency(val)} />} />
              <Line
                type="monotone"
                dataKey="avgLatencyMs"
                name="Avg Latency"
                stroke={CHART_COLORS.cyan}
                strokeWidth={2.4}
                dot={{ r: 3, fill: CHART_COLORS.cyan, strokeWidth: 0 }}
                activeDot={{ r: 5, fill: '#FFFFFF', stroke: CHART_COLORS.cyan, strokeWidth: 2 }}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </ChartFrame>

      {/* Request history table */}
      <DataTableShell
        title="Request History Log"
        subtitle="Click any row to inspect full trace metadata, token usage, and error details"
        toolbar={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'all' | RequestStatus)}
              aria-label="Filter by request status"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Statuses</option>
              <option value="success">Success</option>
              <option value="failed">Failed</option>
              <option value="pending">Pending</option>
              <option value="rate_limited">Rate Limited</option>
            </select>
            <select
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
              aria-label="Filter by provider"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Providers</option>
              {providers.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
            <select
              value={agentFilter}
              onChange={(e) => setAgentFilter(e.target.value)}
              aria-label="Filter by agent"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Agents</option>
              {agents.map((ag) => (
                <option key={ag} value={ag}>
                  {ag}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={handleExport}
              disabled={filteredRequests.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-tf-primary/40 bg-tf-primary/15 px-3 py-1.5 text-xs font-medium text-[#FFFFFF] transition hover:bg-tf-primary/25 disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              Export CSV
            </button>
          </div>
        }
        footer={
          <span>
            Showing {filteredRequests.length} of {monitoring.requests.length} captured requests
          </span>
        }
      >
        {filteredRequests.length === 0 ? (
          <div className="p-6">
            <EmptyState
              title="No requests match your filters"
              description="Try switching status or provider filters back to All."
            />
          </div>
        ) : (
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">ID / Trace</th>
                <th className="px-5 py-3 font-medium">Agent / Endpoint</th>
                <th className="px-5 py-3 font-medium">Provider / Model</th>
                <th className="px-5 py-3 text-right font-medium">Tokens</th>
                <th className="px-5 py-3 text-right font-medium">Latency</th>
                <th className="px-5 py-3 font-medium">Status</th>
                <th className="px-5 py-3 text-right font-medium">Cost</th>
                <th className="px-5 py-3 text-right font-medium">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filteredRequests.map((req) => (
                <tr
                  key={req.id}
                  onClick={() => setSelectedReq(req)}
                  className="cursor-pointer transition-colors hover:bg-[#171717]/75"
                >
                  <td className="px-5 py-3">
                    <p className="font-mono font-medium text-tf-soft">{req.id}</p>
                    <p className="font-mono text-[10px] text-slate-500">{req.traceId}</p>
                  </td>
                  <td className="px-5 py-3">
                    <p className="font-mono text-[11px] font-medium text-[#FFFFFF]">{req.clientApp}</p>
                    <p className="mt-0.5 font-mono text-[10px] text-[#A1A1AA]">
                      <span className="text-tf-primary">{req.method}</span> {req.endpoint}
                    </p>
                  </td>
                  <td className="px-5 py-3">
                    <p className="font-medium text-[#FFFFFF]">{req.model}</p>
                    <p className="text-[11px] text-[#A1A1AA]">{req.provider}</p>
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#FFFFFF] tabular-nums">
                    {req.totalTokens.toLocaleString('en-US')}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatLatency(req.latencyMs)}
                  </td>
                  <td className="px-5 py-3">
                    <RequestStatusBadge status={req.status} />
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#FFFFFF] tabular-nums">
                    {req.cost > 0 ? formatCurrency(req.cost, 'USD', 4) : '—'}
                  </td>
                  <td className="px-5 py-3 text-right text-[#A1A1AA]">
                    {formatTimestamp(req.timestamp)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </DataTableShell>

      {/* Request inspector modal */}
      {selectedReq && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="Request details"
        >
          <div className="w-full max-w-lg rounded-2xl border border-slate-700/70 bg-[#0A0A0A] p-6 shadow-2xl shadow-black/80">
            <div className="flex items-start justify-between gap-4 border-b border-slate-700/45 pb-4">
              <div>
                <p className="font-mono text-sm font-bold text-tf-soft">{selectedReq.id}</p>
                <p className="mt-0.5 text-xs text-[#A1A1AA]">
                  Trace <span className="font-mono text-[#FFFFFF]">{selectedReq.traceId}</span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedReq(null)}
                aria-label="Close request details"
                className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-slate-800 hover:text-[#FFFFFF]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
              {[
                ['Provider', selectedReq.provider],
                ['Model', selectedReq.model],
                ['Client App', selectedReq.clientApp],
                ['HTTP Status', selectedReq.httpStatus || 'Pending'],
                ['Input Tokens', selectedReq.inputTokens.toLocaleString('en-US')],
                ['Output Tokens', selectedReq.outputTokens.toLocaleString('en-US')],
                ['Latency', formatLatency(selectedReq.latencyMs)],
                ['Reported Cost', selectedReq.cost > 0 ? formatCurrency(selectedReq.cost, 'USD', 4) : 'Not reported per request'],
              ].map(([label, val]) => (
                <div key={label} className="rounded-xl border border-slate-700/40 bg-[#111111]/80 p-3">
                  <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">{label}</p>
                  <p className="mt-1 font-mono text-xs font-medium text-[#FFFFFF]">{val}</p>
                </div>
              ))}
            </div>

            <div className="mt-4 flex items-center justify-between rounded-xl border border-slate-700/40 bg-[#111111]/60 px-3.5 py-2.5 text-xs">
              <span className="font-mono text-[#A1A1AA]">
                {selectedReq.method} {selectedReq.endpoint}
              </span>
              <RequestStatusBadge status={selectedReq.status} />
            </div>

            {selectedReq.errorMessage && (
              <div className="mt-3 rounded-xl border border-tf-secondary/35 bg-tf-secondary/10 p-3 text-xs text-tf-secondary-text">
                <p className="font-semibold">Error Detail</p>
                <p className="mt-1 font-mono text-[11px]">{selectedReq.errorMessage}</p>
              </div>
            )}

            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={() => setSelectedReq(null)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-[#FFFFFF] hover:bg-slate-700"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
        </>
      )}
    </div>
  );
}
