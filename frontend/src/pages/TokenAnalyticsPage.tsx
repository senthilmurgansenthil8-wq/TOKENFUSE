import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowDownLeft, ArrowUpRight, Cpu, Download, Zap } from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { MetricCard } from '@/components/cards/MetricCard';
import { Badge } from '@/components/cards/Badge';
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
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { useAppState } from '@/hooks/useAppState';
import { useTokenAnalytics } from '@/hooks/useTelemetry';
import {
  fetchLanguageAnalytics,
  fetchSupportedLanguages,
} from '@/services/telemetryService';
import { exportToCsv, formatCompactNumber, formatLatency, formatPercent } from '@/utils/format';

export function TokenAnalyticsPage() {
  const { globalSearch, timeRange, themePalette, useMockData } = useAppState();
  const providerPalette = themePalette.chartSeries;
  const { data, isLoading, isError, error, refetch } = useTokenAnalytics();
  const [providerFilter, setProviderFilter] = useState('all');

  const languagesQuery = useQuery({
    queryKey: ['languages', 'supported', useMockData],
    queryFn: fetchSupportedLanguages,
    enabled: !useMockData,
    staleTime: 60_000,
  });
  const langAnalyticsQuery = useQuery({
    queryKey: ['telemetry', 'languageAnalytics', useMockData],
    queryFn: fetchLanguageAnalytics,
    enabled: !useMockData,
    staleTime: 15_000,
  });

  const analytics = data?.data;

  const filteredModels = useMemo(() => {
    const list = analytics?.byModel ?? [];
    const q = globalSearch.trim().toLowerCase();
    return list.filter((m) => {
      const matchProvider = providerFilter === 'all' || m.provider === providerFilter;
      const matchSearch =
        !q || m.model.toLowerCase().includes(q) || m.provider.toLowerCase().includes(q);
      return matchProvider && matchSearch;
    });
  }, [analytics?.byModel, providerFilter, globalSearch]);

  if (isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <ChartSkeleton height={290} />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <ChartSkeleton height={250} />
          <ChartSkeleton height={250} />
        </div>
        <TableSkeleton rows={5} />
      </div>
    );
  }

  if (isError || !analytics) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : undefined}
        onRetry={() => void refetch()}
      />
    );
  }

  const { totals, series, byProvider } = analytics;

  const handleExport = () => {
    exportToCsv(
      `tokenfuse-model-tokens-${timeRange}.csv`,
      filteredModels.map((m) => ({
        model: m.model,
        provider: m.provider,
        inputTokens: m.inputTokens,
        outputTokens: m.outputTokens,
        totalTokens: m.totalTokens,
        requests: m.requests,
        avgLatencyMs: m.avgLatencyMs,
        sharePercent: m.sharePercent,
      })),
      [
        { key: 'model', label: 'Model' },
        { key: 'provider', label: 'Provider' },
        { key: 'inputTokens', label: 'Input Tokens' },
        { key: 'outputTokens', label: 'Output Tokens' },
        { key: 'totalTokens', label: 'Total Tokens' },
        { key: 'requests', label: 'Requests' },
        { key: 'avgLatencyMs', label: 'Avg Latency (ms)' },
        { key: 'sharePercent', label: 'Share (%)' },
      ],
    );
  };

  return (
    <div className="space-y-6">
      {/* KPI cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Total Tokens"
          value={formatCompactNumber(totals.totalTokens)}
          icon={Cpu}
          accent="purple"
          footer={`Avg ${formatCompactNumber(totals.avgTokensPerRequest)} tokens / request`}
        />
        <MetricCard
          title="Input Tokens"
          value={formatCompactNumber(totals.inputTokens)}
          icon={ArrowDownLeft}
          accent="cyan"
          footer={`${formatPercent(totals.inputRatioPercent)} of total volume`}
        />
        <MetricCard
          title="Output Tokens"
          value={formatCompactNumber(totals.outputTokens)}
          icon={ArrowUpRight}
          accent="green"
          footer={`${formatPercent(totals.outputRatioPercent)} of total volume`}
        />
        <MetricCard
          title="Peak Interval"
          value={formatCompactNumber(totals.peakTokensPerInterval)}
          icon={Zap}
          accent="orange"
          footer={`Recorded at ${totals.peakLabel} (${timeRange.toUpperCase()})`}
        />
      </div>

      {/* Main stacked token area chart */}
      <ChartFrame
        title="Token Consumption Timeline"
        subtitle={`Input vs output token throughput across the selected ${timeRange.toUpperCase()} range`}
        legend={[
          { label: 'Input Tokens', color: CHART_COLORS.blue },
          { label: 'Output Tokens', color: CHART_COLORS.rose },
        ]}
      >
        <div className="h-[290px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={series} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="taInput" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={CHART_COLORS.blue} stopOpacity={0.42} />
                  <stop offset="95%" stopColor={CHART_COLORS.blue} stopOpacity={0.04} />
                </linearGradient>
                <linearGradient id="taOutput" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={CHART_COLORS.rose} stopOpacity={0.42} />
                  <stop offset="95%" stopColor={CHART_COLORS.rose} stopOpacity={0.04} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey="label"
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
              />
              <YAxis
                tickFormatter={formatCompactNumber}
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                width={56}
              />
              <Tooltip
                content={
                  <ChartTooltip valueFormatter={(val) => `${formatCompactNumber(val)} tok`} />
                }
              />
              <Area
                type="monotone"
                dataKey="inputTokens"
                name="Input Tokens"
                stackId="1"
                stroke={CHART_COLORS.blue}
                strokeWidth={2}
                fill="url(#taInput)"
              />
              <Area
                type="monotone"
                dataKey="outputTokens"
                name="Output Tokens"
                stackId="1"
                stroke={CHART_COLORS.rose}
                strokeWidth={2}
                fill="url(#taOutput)"
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </ChartFrame>

      {/* Model-wise and Provider-wise */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartFrame
          title="Model-Wise Token Usage"
          subtitle="Input vs output split per AI model"
          legend={[
            { label: 'Input Tokens', color: CHART_COLORS.purple },
            { label: 'Output Tokens', color: CHART_COLORS.green },
          ]}
        >
          <div className="h-[280px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={analytics.byModel}
                layout="vertical"
                margin={{ top: 4, right: 16, left: 10, bottom: 0 }}
              >
                <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" horizontal={false} />
                <XAxis
                  type="number"
                  tickFormatter={formatCompactNumber}
                  tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  type="category"
                  dataKey="model"
                  width={118}
                  tick={{ fill: '#E2E8F0', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  content={
                    <ChartTooltip valueFormatter={(val) => `${formatCompactNumber(val)} tok`} />
                  }
                />
                <Bar dataKey="inputTokens" name="Input Tokens" stackId="m" fill={CHART_COLORS.purple} radius={[0, 0, 0, 0]} />
                <Bar dataKey="outputTokens" name="Output Tokens" stackId="m" fill={CHART_COLORS.green} radius={[0, 5, 5, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartFrame>

        <ChartFrame
          title="Provider-Wise Token Share"
          subtitle="Distribution across upstream inference providers"
        >
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-2">
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={byProvider}
                    dataKey="totalTokens"
                    nameKey="provider"
                    innerRadius="55%"
                    outerRadius="86%"
                    paddingAngle={3}
                    stroke="#000000"
                    strokeWidth={2}
                  >
                    {byProvider.map((p, i) => (
                      <Cell key={p.provider} fill={providerPalette[i % providerPalette.length]} />
                    ))}
                  </Pie>
                  <Tooltip
                    content={
                      <ChartTooltip valueFormatter={(val) => `${formatCompactNumber(val)} tok`} />
                    }
                  />
                </PieChart>
              </ResponsiveContainer>
            </div>

            <div className="space-y-3">
              {byProvider.map((p, i) => (
                <div key={p.provider} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 font-medium text-[#FFFFFF]">
                      <span
                        className="h-2.5 w-2.5 rounded-sm"
                        style={{ backgroundColor: providerPalette[i % providerPalette.length] }}
                      />
                      {p.provider}
                    </span>
                    <span className="font-mono text-[#A1A1AA] tabular-nums">
                      {formatPercent(p.sharePercent)}
                    </span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full rounded-full"
                      style={{
                        width: `${Math.min(100, p.sharePercent)}%`,
                        backgroundColor: providerPalette[i % providerPalette.length],
                      }}
                    />
                  </div>
                  <p className="font-mono text-[10px] text-[#A1A1AA]">
                    {formatCompactNumber(p.totalTokens)} tok • {formatCompactNumber(p.requests)} req
                  </p>
                </div>
              ))}
            </div>
          </div>
        </ChartFrame>
      </div>

      {/* Model table */}
      <DataTableShell
        title="Model Consumption Breakdown"
        subtitle="Filter by provider or export CSV for analysis"
        toolbar={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
              aria-label="Filter by provider"
              className="rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 text-xs text-[#FFFFFF]"
            >
              <option value="all">All Providers</option>
              {byProvider.map((p) => (
                <option key={p.provider} value={p.provider}>
                  {p.provider}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={handleExport}
              disabled={filteredModels.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-tf-primary/40 bg-tf-primary/15 px-3 py-1.5 text-xs font-medium text-[#FFFFFF] transition hover:bg-tf-primary/25 disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              Export CSV
            </button>
          </div>
        }
        footer={<span>{filteredModels.length} {filteredModels.length === 1 ? 'model' : 'models'} displayed</span>}
      >
        {filteredModels.length === 0 ? (
          <div className="p-6">
            <EmptyState
              title="No models match your filters"
              description="Reset the provider filter or clear your search term."
            />
          </div>
        ) : (
          <table className="w-full min-w-[740px] text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Model</th>
                <th className="px-5 py-3 font-medium">Provider</th>
                <th className="px-5 py-3 text-right font-medium">Input</th>
                <th className="px-5 py-3 text-right font-medium">Output</th>
                <th className="px-5 py-3 text-right font-medium">Total</th>
                <th className="px-5 py-3 text-right font-medium">Share</th>
                <th className="px-5 py-3 text-right font-medium">Avg Latency</th>
                <th className="px-5 py-3 text-right font-medium">Err Rate</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filteredModels.map((m) => (
                <tr key={`${m.provider}-${m.model}`} className="transition-colors hover:bg-[#171717]/60">
                  <td className="px-5 py-3 font-mono font-medium text-[#FFFFFF]">{m.model}</td>
                  <td className="px-5 py-3">
                    <Badge tone="purple">{m.provider}</Badge>
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatCompactNumber(m.inputTokens)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatCompactNumber(m.outputTokens)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono font-semibold text-[#FFFFFF] tabular-nums">
                    {formatCompactNumber(m.totalTokens)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-tf-primary tabular-nums">
                    {formatPercent(m.sharePercent)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatLatency(m.avgLatencyMs)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono tabular-nums">
                    <span className={m.errorRatePercent > 2 ? 'text-[#FBBF24]' : 'text-[#4ADE80]'}>
                      {formatPercent(m.errorRatePercent)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </DataTableShell>

      {/* Supported Languages & Live Usage Breakdown */}
      {!useMockData && (
        <SurfaceCard
          title="Supported Languages & Token Breakdown"
          subtitle="Live grouping from GET /api/v1/analytics/languages and catalog from GET /api/v1/languages"
          action={
            languagesQuery.data ? (
              <Badge tone="cyan" dot>
                {languagesQuery.data.total} languages supported
              </Badge>
            ) : undefined
          }
        >
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              {(languagesQuery.data?.languages ?? []).map((lang) => (
                <span
                  key={lang.id}
                  className="inline-flex items-center gap-1.5 rounded-full border border-white/12 bg-white/[0.04] px-2.5 py-1 text-[11px] text-white"
                >
                  <span>{lang.display_name}</span>
                  {lang.request_count > 0 && (
                    <span className="font-mono text-[10px] text-tf-primary">
                      {lang.request_count} req
                    </span>
                  )}
                </span>
              ))}
            </div>

            {(langAnalyticsQuery.data?.languages ?? []).length === 0 ? (
              <EmptyState
                title="No language-grouped usage recorded yet"
                description="Send requests with an optional language tag or fenced code snippet to see token totals grouped by language."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[540px] text-left text-xs">
                  <thead className="border-b border-white/10 text-[10px] uppercase tracking-wider text-[#A1A1AA]">
                    <tr>
                      <th className="px-4 py-2.5">Language</th>
                      <th className="px-4 py-2.5 text-right">Requests</th>
                      <th className="px-4 py-2.5 text-right">Input</th>
                      <th className="px-4 py-2.5 text-right">Output</th>
                      <th className="px-4 py-2.5 text-right">Total</th>
                      <th className="px-4 py-2.5 text-right">Share</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/6">
                    {(langAnalyticsQuery.data?.languages ?? []).map((row) => (
                      <tr key={row.language} className="hover:bg-white/[0.03]">
                        <td className="px-4 py-2.5 font-medium text-white">{row.display_name}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-[#A1A1AA]">{row.requests}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-[#A1A1AA]">{formatCompactNumber(row.input_tokens)}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-[#A1A1AA]">{formatCompactNumber(row.output_tokens)}</td>
                        <td className="px-4 py-2.5 text-right font-mono font-semibold text-white">{formatCompactNumber(row.total_tokens)}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-tf-primary">{formatPercent(row.share_pct)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </SurfaceCard>
      )}
    </div>
  );
}
