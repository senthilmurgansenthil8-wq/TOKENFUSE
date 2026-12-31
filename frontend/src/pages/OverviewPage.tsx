import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  Coins,
  Cpu,
  MessageSquare,
  Repeat2,
  ShieldCheck,
  Wallet,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { MetricCard } from '@/components/cards/MetricCard';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge, HealthBadge, RequestStatusBadge } from '@/components/cards/Badge';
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
import { AlertItem } from '@/components/alerts/AlertItem';
import { useAppState } from '@/hooks/useAppState';
import {
  useCostAnalytics,
  useDashboardSummary,
  useTokenAnalytics,
} from '@/hooks/useTelemetry';
import {
  formatCompactNumber,
  formatCurrency,
  formatLatency,
  formatPercent,
  formatRelativeTime,
} from '@/utils/format';

export function OverviewPage() {
  const { globalSearch, alertOverrides, lastHealthCheck, checkBackendConnection, themePalette, useMockData } = useAppState();
  const providerColors = themePalette.chartSeries;
  const summaryQuery = useDashboardSummary();
  const tokensQuery = useTokenAnalytics();
  const costsQuery = useCostAnalytics();

  const summary = summaryQuery.data?.data;
  const tokenData = tokensQuery.data?.data;
  const costData = costsQuery.data?.data;

  const filteredRequests = useMemo(() => {
    const list = summary?.recentRequests ?? [];
    const q = globalSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (r) =>
        r.provider.toLowerCase().includes(q) ||
        r.model.toLowerCase().includes(q) ||
        r.clientApp.toLowerCase().includes(q) ||
        r.id.toLowerCase().includes(q) ||
        r.traceId.toLowerCase().includes(q),
    );
  }, [summary?.recentRequests, globalSearch]);

  const effectiveAlerts = useMemo(() => {
    return (summary?.recentAlerts ?? []).map((a) => ({
      ...a,
      read: alertOverrides[a.id]?.read ?? a.read,
      acknowledged: alertOverrides[a.id]?.acknowledged ?? a.acknowledged,
    }));
  }, [summary?.recentAlerts, alertOverrides]);

  if (summaryQuery.isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div className="xl:col-span-2">
            <ChartSkeleton height={260} />
          </div>
          <ChartSkeleton height={260} />
        </div>
        <TableSkeleton rows={5} />
      </div>
    );
  }

  if (summaryQuery.isError || !summary) {
    return (
      <div className="space-y-6">
        <ErrorState
          title="Data unavailable – backend integration pending."
          message={
            summaryQuery.error instanceof Error
              ? `${summaryQuery.error.message} Verify the backend is running and enter your session API key in Settings if AUTH_ENABLED=true.`
              : 'Unable to fetch dashboard summary from backend.'
          }
          onRetry={() => {
            void summaryQuery.refetch();
            void tokensQuery.refetch();
            void costsQuery.refetch();
            void checkBackendConnection();
          }}
        />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Link
            to="/chat"
            className="tf-surface tf-surface-interactive flex items-center justify-between gap-4 rounded-2xl p-4"
          >
            <div className="flex items-center gap-3">
              <MessageSquare className="h-5 w-5 text-tf-primary" />
              <div>
                <p className="text-sm font-semibold text-white">Open AI Chat Workspace</p>
                <p className="text-xs text-[#A1A1AA]">Test POST /api/v1/chat directly</p>
              </div>
            </div>
            <ArrowRight className="h-4 w-4 text-tf-primary" />
          </Link>
          <Link
            to="/settings"
            className="tf-surface tf-surface-interactive flex items-center justify-between gap-4 rounded-2xl p-4"
          >
            <div className="flex items-center gap-3">
              <ShieldCheck className="h-5 w-5 text-tf-secondary" />
              <div>
                <p className="text-sm font-semibold text-white">Configure Backend &amp; API Key</p>
                <p className="text-xs text-[#A1A1AA]">Check GET /health and authenticate session</p>
              </div>
            </div>
            <ArrowRight className="h-4 w-4 text-tf-secondary" />
          </Link>
        </div>
      </div>
    );
  }

  const { kpis, tokenSeries, systemHealth } = summary;
  const summaryMeta = summaryQuery.data!.meta;
  const providerUsage = tokenData?.byProvider ?? [];
  const totalCostPie = summary.costDistribution.reduce((s, d) => s + d.value, 0);

  return (
    <div className="space-y-6">
      {/* Data provenance indicator */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#A1A1AA]">
        <span>
          Source:{' '}
          <Badge tone={summaryMeta.source === 'mock' ? 'orange' : 'green'} dot>
            {summaryMeta.source === 'mock'
              ? 'DEMO / IN-MEMORY'
              : 'LIVE BACKEND'}
          </Badge>
          {summaryMeta.note && (
            <span className="ml-2 text-[11px]">{summaryMeta.note}</span>
          )}
        </span>
        {lastHealthCheck && (
          <span className="font-mono text-[11px]">
            GET {lastHealthCheck.endpointUsed}:{' '}
            <strong className={lastHealthCheck.reachable ? 'text-[#4ADE80]' : 'text-tf-secondary'}>
              {lastHealthCheck.reachable ? `healthy (${lastHealthCheck.latencyMs}ms)` : 'unreachable'}
            </strong>
          </span>
        )}
      </div>

      {/* Primary KPI row: requests, input tokens, output tokens, total tokens */}
      <section aria-label="Core telemetry KPIs" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Total Requests"
          value={formatCompactNumber(kpis.totalRequests)}
          icon={Activity}
          accent="cyan"
          delta={kpis.totalRequestsDelta}
        />
        <MetricCard
          title="Input Tokens"
          value={tokenData ? formatCompactNumber(tokenData.totals.inputTokens) : '—'}
          icon={ArrowDownLeft}
          accent="purple"
          footer={
            tokenData
              ? `${formatPercent(tokenData.totals.inputRatioPercent)} of total tokens`
              : 'Token breakdown unavailable'
          }
        />
        <MetricCard
          title="Output Tokens"
          value={tokenData ? formatCompactNumber(tokenData.totals.outputTokens) : '—'}
          icon={ArrowUpRight}
          accent="green"
          footer={
            tokenData
              ? `${formatPercent(tokenData.totals.outputRatioPercent)} of total tokens`
              : 'Token breakdown unavailable'
          }
        />
        <MetricCard
          title="Total Tokens"
          value={formatCompactNumber(kpis.totalTokens)}
          icon={Cpu}
          accent="cyan"
          delta={kpis.totalTokensDelta}
        />
      </section>

      {/* Secondary KPI row: cost, budget status, detected loops */}
      <section aria-label="Cost and reliability KPIs" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <MetricCard
          title="Total Cost"
          value={formatCurrency(kpis.totalExpenditure, kpis.currency, 4)}
          icon={Coins}
          accent="green"
          delta={kpis.totalExpenditureDelta}
          invertDeltaColor
          footer="Authoritative backend response"
        />
        <MetricCard
          title="Budget Status"
          value={costData ? formatPercent(costData.totals.budgetUtilizationPercent) : '—'}
          icon={Wallet}
          accent={
            costData && costData.totals.budgetUtilizationPercent >= 75 ? 'red' : 'cyan'
          }
          footer={
            costData
              ? costData.totals.monthlyBudget > 0
                ? `${formatCurrency(costData.totals.monthlyExpenditure, costData.currency)} of ${formatCurrency(costData.totals.monthlyBudget, costData.currency, 0)}`
                : 'Token budget utilization (see Budget page)'
              : 'Data unavailable – backend integration pending.'
          }
        />
        <MetricCard
          title="Detected Loops"
          value={String(kpis.detectedLoops)}
          icon={Repeat2}
          accent="red"
          footer={`${kpis.confirmedLoops} confirmed • ${kpis.suspectedPatterns} suspected`}
        />
      </section>

      {/* Quick actions */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Link
          to="/chat"
          className="tf-surface tf-surface-interactive group flex items-center justify-between gap-3 rounded-2xl border border-tf-primary/30 p-4"
        >
          <div className="flex items-center gap-3">
            <MessageSquare className="h-5 w-5 text-tf-primary" />
            <div>
              <p className="text-sm font-semibold text-white">AI Chat Workspace</p>
              <p className="text-xs text-[#A1A1AA]">Invoke POST /api/v1/chat</p>
            </div>
          </div>
          <ArrowRight className="h-4 w-4 text-tf-primary transition-transform group-hover:translate-x-0.5" />
        </Link>

        <Link
          to="/budget"
          className="tf-surface tf-surface-interactive group flex items-center justify-between gap-3 rounded-2xl border border-white/10 p-4"
        >
          <div className="flex items-center gap-3">
            <Wallet className="h-5 w-5 text-[#4ADE80]" />
            <div>
              <p className="text-sm font-semibold text-white">Budget Overview</p>
              <p className="text-xs text-[#A1A1AA]">Budget limits, utilization &amp; alerts</p>
            </div>
          </div>
          <ArrowRight className="h-4 w-4 text-[#A1A1AA] transition-transform group-hover:translate-x-0.5" />
        </Link>

        <Link
          to="/comparison"
          className="tf-surface tf-surface-interactive group flex items-center justify-between gap-3 rounded-2xl border border-tf-secondary/25 p-4"
        >
          <div className="flex items-center gap-3">
            <ShieldCheck className="h-5 w-5 text-tf-secondary" />
            <div>
              <p className="text-sm font-semibold text-white">Before vs After</p>
              <p className="text-xs text-[#A1A1AA]">Demo &amp; manual comparison tool</p>
            </div>
          </div>
          <ArrowRight className="h-4 w-4 text-tf-secondary transition-transform group-hover:translate-x-0.5" />
        </Link>
      </div>

      {/* Charts row */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <ChartFrame
          className="xl:col-span-2"
          title="Token Consumption Trends"
          subtitle="Total tokens recorded per interval from backend telemetry"
          legend={[{ label: 'Total Tokens', color: CHART_COLORS.blue }]}
        >
          {tokenSeries.length === 0 ? (
            <EmptyState
              title="No token trend data yet"
              description="Send requests through POST /api/v1/chat to populate real telemetry."
            />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={tokenSeries} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="neonLine" x1="0" y1="0" x2="1" y2="0">
                      <stop offset="0%" stopColor={themePalette.primary} />
                      <stop offset="100%" stopColor={themePalette.secondary} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis tickFormatter={formatCompactNumber} tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} width={54} />
                  <Tooltip content={<ChartTooltip valueFormatter={(v) => `${formatCompactNumber(v)} tok`} />} />
                  <Line type="monotone" dataKey="totalTokens" name="Total Tokens" stroke="url(#neonLine)" strokeWidth={2.6} dot={false} activeDot={{ r: 5, fill: themePalette.primary, stroke: '#000000', strokeWidth: 2 }} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartFrame>

        <ChartFrame
          title={useMockData ? 'Provider Usage & Cost Share' : 'Provider Usage Share'}
          subtitle={
            useMockData
              ? 'Aggregated across connected providers'
              : 'Token share reported per provider (cost not itemized per provider)'
          }
        >
          {summary.costDistribution.length === 0 && providerUsage.length === 0 ? (
            <EmptyState
              title="No provider activity yet"
              description="Provider usage will appear once real gateway requests are recorded."
            />
          ) : (
            <>
              <div className="relative h-[200px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={summary.costDistribution}
                      dataKey="value"
                      nameKey="name"
                      innerRadius="62%"
                      outerRadius="88%"
                      paddingAngle={3}
                      stroke="#000000"
                      strokeWidth={2}
                    >
                      {summary.costDistribution.map((entry, idx) => (
                        <Cell key={entry.name} fill={providerColors[idx % providerColors.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      content={
                        <ChartTooltip
                          valueFormatter={(v) =>
                            useMockData
                              ? formatCurrency(v, kpis.currency, 4)
                              : `${formatCompactNumber(v)} tok`
                          }
                        />
                      }
                    />
                  </PieChart>
                </ResponsiveContainer>
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                  <span className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">
                    {useMockData ? 'Total Cost' : 'Total Tokens'}
                  </span>
                  <span className="font-mono text-base font-bold text-white tabular-nums">
                    {useMockData
                      ? formatCurrency(totalCostPie, kpis.currency, 4)
                      : `${formatCompactNumber(totalCostPie)} tok`}
                  </span>
                </div>
              </div>
              <div className="mt-3 space-y-2 border-t border-white/10 pt-3">
                {providerUsage.map((p, i) => (
                  <div key={p.provider} className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 text-[#A1A1AA]">
                      <span
                        className="h-2.5 w-2.5 rounded-sm"
                        style={{ backgroundColor: providerColors[i % providerColors.length] }}
                      />
                      {p.provider}
                    </span>
                    <span className="font-mono text-white tabular-nums">
                      {formatCompactNumber(p.totalTokens)} tok ({formatPercent(p.sharePercent)})
                    </span>
                  </div>
                ))}
              </div>
            </>
          )}
        </ChartFrame>
      </div>

      {/* Request & Input/Output charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartFrame
          title="Request Trends"
          subtitle="Total vs failed requests per interval"
          legend={[
            { label: 'Total Requests', color: CHART_COLORS.blue },
            { label: 'Failed Requests', color: CHART_COLORS.rose },
          ]}
        >
          {tokenSeries.length === 0 ? (
            <EmptyState
              title="No request trends yet"
              description="Interval request counts appear after traffic hits the gateway."
            />
          ) : (
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={tokenSeries} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis tickFormatter={formatCompactNumber} tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} width={44} />
                  <Tooltip content={<ChartTooltip />} />
                  <Bar dataKey="requests" name="Total Requests" fill={CHART_COLORS.blue} radius={[5, 5, 0, 0]} maxBarSize={26} />
                  <Bar dataKey="failedRequests" name="Failed Requests" fill={CHART_COLORS.rose} radius={[5, 5, 0, 0]} maxBarSize={26} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartFrame>

        <ChartFrame
          title="Input vs Output Tokens"
          subtitle="Prompt context compared to generated completions"
          legend={[
            { label: 'Input Tokens', color: CHART_COLORS.blue },
            { label: 'Output Tokens', color: CHART_COLORS.rose },
          ]}
        >
          {tokenSeries.length === 0 ? (
            <EmptyState
              title="No input/output series yet"
              description="Token splits appear after gateway requests are metered."
            />
          ) : (
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={tokenSeries} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="ovIn" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor={themePalette.primary} stopOpacity={0.38} />
                      <stop offset="95%" stopColor={themePalette.primary} stopOpacity={0.02} />
                    </linearGradient>
                    <linearGradient id="ovOut" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor={themePalette.secondary} stopOpacity={0.32} />
                      <stop offset="95%" stopColor={themePalette.secondary} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis tickFormatter={formatCompactNumber} tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }} axisLine={false} tickLine={false} width={54} />
                  <Tooltip content={<ChartTooltip valueFormatter={(v) => `${formatCompactNumber(v)} tok`} />} />
                  <Area type="monotone" dataKey="inputTokens" name="Input Tokens" stroke={themePalette.primary} strokeWidth={2} fill="url(#ovIn)" />
                  <Area type="monotone" dataKey="outputTokens" name="Output Tokens" stroke={themePalette.secondary} strokeWidth={2} fill="url(#ovOut)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartFrame>
      </div>

      {/* System Health & Recent Alerts */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <SurfaceCard
          title="Backend Health"
          subtitle="Service posture reported by backend summary"
          action={<HealthBadge status={systemHealth.overall} />}
          interactive
        >
          <div className="grid grid-cols-3 gap-2.5">
            <div className="rounded-xl border border-white/10 bg-white/[0.035] p-3 backdrop-blur-md">
              <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Uptime</p>
              <p className="mt-1 font-mono text-sm font-bold text-[#4ADE80] tabular-nums">
                {formatPercent(systemHealth.uptimePercent, 2)}
              </p>
            </div>
            <div className="rounded-xl border border-white/10 bg-white/[0.035] p-3 backdrop-blur-md">
              <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Latency</p>
              <p className="mt-1 font-mono text-sm font-bold text-white tabular-nums">
                {formatLatency(systemHealth.avgLatencyMs)}
              </p>
            </div>
            <div className="rounded-xl border border-white/10 bg-white/[0.035] p-3 backdrop-blur-md">
              <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Err Rate</p>
              <p className="mt-1 font-mono text-sm font-bold text-tf-secondary-text tabular-nums">
                {formatPercent(systemHealth.errorRatePercent, 2)}
              </p>
            </div>
          </div>

          <div className="mt-4 space-y-2">
            {systemHealth.services.map((svc) => (
              <div
                key={svc.name}
                className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5 transition-colors hover:border-tf-primary/35 hover:bg-white/[0.05]"
              >
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-white">{svc.name}</p>
                  <p className="font-mono text-[10px] text-[#A1A1AA]">
                    {formatLatency(svc.latencyMs)} • {formatPercent(svc.uptimePercent, 2)}
                  </p>
                </div>
                <HealthBadge status={svc.status} />
              </div>
            ))}
          </div>
        </SurfaceCard>

        <SurfaceCard
          className="xl:col-span-2"
          title="Recent Alerts"
          subtitle="Latest incidents reported by backend"
          action={
            <Link to="/alerts" className="inline-flex items-center gap-1 text-xs font-medium text-tf-primary hover:underline">
              Open Alerts <ArrowRight className="h-3 w-3" />
            </Link>
          }
        >
          {effectiveAlerts.length === 0 ? (
            <EmptyState
              title="No active alerts"
              description="No alerts are currently returned by the backend."
            />
          ) : (
            <div className="space-y-2.5">
              {effectiveAlerts.slice(0, 4).map((alert) => (
                <AlertItem key={alert.id} alert={alert} compact />
              ))}
            </div>
          )}
        </SurfaceCard>
      </div>

      {/* Recent Request Activity */}
      <DataTableShell
        title="Recent Request Activity"
        subtitle="Latest invocations recorded by the backend"
        toolbar={
          <Link
            to="/monitoring"
            className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-[#0A0A0A] px-3 py-1.5 text-xs font-medium text-white transition hover:border-tf-primary/50"
          >
            View all requests <ArrowRight className="h-3 w-3" />
          </Link>
        }
        footer={
          <span>
            Showing {filteredRequests.length} of {summary.recentRequests.length} recent requests
          </span>
        }
      >
        {filteredRequests.length === 0 ? (
          <div className="p-6">
            <EmptyState
              title="No request activity recorded yet"
              description="Send a message from AI Chat to record real backend telemetry."
            />
          </div>
        ) : (
          <table className="w-full min-w-[740px] text-left text-xs">
            <thead className="border-b border-white/10 bg-[#0A0A0A] text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Request ID</th>
                <th className="px-5 py-3 font-medium">Provider / Model</th>
                <th className="px-5 py-3 font-medium">Client App</th>
                <th className="px-5 py-3 text-right font-medium">Tokens</th>
                <th className="px-5 py-3 text-right font-medium">Latency</th>
                <th className="px-5 py-3 text-right font-medium">Cost</th>
                <th className="px-5 py-3 font-medium">Status</th>
                <th className="px-5 py-3 text-right font-medium">Time</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/8">
              {filteredRequests.map((req) => (
                <tr key={req.id} className="transition-colors hover:bg-[#171717]">
                  <td className="px-5 py-3 font-mono text-tf-primary">{req.id}</td>
                  <td className="px-5 py-3">
                    <p className="font-medium text-white">{req.model}</p>
                    <p className="text-[11px] text-[#A1A1AA]">{req.provider}</p>
                  </td>
                  <td className="px-5 py-3 font-mono text-[11px] text-[#A1A1AA]">{req.clientApp}</td>
                  <td className="px-5 py-3 text-right font-mono text-white tabular-nums">
                    {req.totalTokens.toLocaleString('en-US')}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatLatency(req.latencyMs)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-white tabular-nums">
                    {req.cost > 0 ? formatCurrency(req.cost, kpis.currency, 6) : '—'}
                  </td>
                  <td className="px-5 py-3">
                    <RequestStatusBadge status={req.status} />
                  </td>
                  <td className="px-5 py-3 text-right text-[#A1A1AA]">
                    {formatRelativeTime(req.timestamp)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </DataTableShell>
    </div>
  );
}
