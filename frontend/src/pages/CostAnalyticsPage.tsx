import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowRight, Calendar, Coins, Info, TrendingUp, Wallet } from 'lucide-react';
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
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge } from '@/components/cards/Badge';
import {
  ChartSkeleton,
  ErrorState,
  KpiSkeletonGrid,
} from '@/components/cards/StateViews';
import { CHART_COLORS, ChartFrame } from '@/components/charts/ChartFrame';
import { ChartTooltip } from '@/components/charts/ChartTooltip';
import { DataTableShell } from '@/components/tables/DataTableShell';
import { useAppState } from '@/hooks/useAppState';
import { useCostAnalytics } from '@/hooks/useTelemetry';
import { saveModelPricing } from '@/services/telemetryService';
import { formatCompactNumber, formatCurrency, formatPercent } from '@/utils/format';

export function CostAnalyticsPage() {
  const { themePalette, useMockData } = useAppState();
  const queryClient = useQueryClient();
  const palette = themePalette.chartSeries;
  const { data, isLoading, isError, error, refetch } = useCostAnalytics();
  const costData = data?.data;
  const [pModel, setPModel] = useState('mock-v1');
  const [pProvider, setPProvider] = useState('mock-provider');
  const [pInput, setPInput] = useState('0.00');
  const [pOutput, setPOutput] = useState('0.00');
  const [pMsg, setPMsg] = useState<string | null>(null);

  const handleSavePricing = async () => {
    setPMsg(null);
    const inVal = Number(pInput);
    const outVal = Number(pOutput);
    if (!Number.isFinite(inVal) || inVal < 0 || !Number.isFinite(outVal) || outVal < 0) {
      setPMsg('Pricing rates must be non-negative numbers (USD per 1M tokens).');
      return;
    }
    try {
      await saveModelPricing({
        model: pModel.trim(),
        provider: pProvider.trim(),
        input_per_million_usd: pInput.trim(),
        output_per_million_usd: pOutput.trim(),
        label: inVal === 0 && outVal === 0 ? 'Simulated mock pricing' : 'Configured estimate (not actual invoice)',
      });
      setPMsg('Pricing saved to SQLite. Recalculating estimated costs…');
      void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
      void refetch();
    } catch (err) {
      setPMsg(err instanceof Error ? err.message : 'Failed to save pricing.');
    }
  };

  if (isLoading) {
    return (
      <div className="space-y-6">
        <KpiSkeletonGrid count={4} />
        <ChartSkeleton height={270} />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <ChartSkeleton height={250} />
          <ChartSkeleton height={250} />
        </div>
      </div>
    );
  }

  if (isError || !costData) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : undefined}
        onRetry={() => void refetch()}
      />
    );
  }

  const { totals, currency, pricingNote, series, byProvider, byModel, breakdown } = costData;
  const barTone =
    totals.budgetUtilizationPercent >= 90
      ? 'bg-tf-secondary'
      : totals.budgetUtilizationPercent >= 75
        ? 'bg-[#F59E0B]'
        : 'tf-accent-line';

  return (
    <div className="space-y-6">
      {/* KPI cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="Total Expenditure"
          value={formatCurrency(totals.totalExpenditure, currency)}
          icon={Coins}
          accent="purple"
          footer={`Avg ${formatCurrency(totals.costPerThousandTokens, currency, 4)} / 1K tok`}
        />
        <MetricCard
          title="Daily Expenditure"
          value={formatCurrency(totals.dailyExpenditure, currency)}
          icon={Calendar}
          accent="cyan"
          footer="Smoothed average across selected range"
        />
        <MetricCard
          title="Monthly Run-Rate"
          value={formatCurrency(totals.monthlyExpenditure, currency)}
          icon={TrendingUp}
          accent="green"
          footer={`Projected: ${formatCurrency(totals.projectedMonthlyExpenditure, currency)}`}
        />
        <MetricCard
          title="Budget Utilization"
          value={formatPercent(totals.budgetUtilizationPercent)}
          icon={Wallet}
          accent={totals.budgetUtilizationPercent >= 75 ? 'orange' : 'green'}
          footer={
            totals.monthlyBudget > 0
              ? `Budget limit: ${formatCurrency(totals.monthlyBudget, currency, 0)} / mo`
              : 'Token budget tracked on Budget page'
          }
        />
      </div>

      {/* Pricing transparency notice */}
      <div className="flex items-start gap-2.5 rounded-xl border border-tf-primary/25 bg-tf-primary/8 px-4 py-3 text-xs text-tf-text">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <p>{pricingNote}</p>
      </div>

      {/* Configurable provider pricing (live mode) */}
      {!useMockData && (
        <SurfaceCard
          title="Configurable Model Pricing (USD / 1M Tokens)"
          subtitle="Persisted via POST /api/v1/analytics/pricing — clearly labeled as estimates, never actual invoices"
        >
          <div className="flex flex-wrap items-end gap-3 text-xs">
            <label className="space-y-1">
              <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Model</span>
              <input type="text" value={pModel} onChange={(e) => setPModel(e.target.value)} className="w-32 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
            </label>
            <label className="space-y-1">
              <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Provider</span>
              <input type="text" aria-label="Provider" value={pProvider} onChange={(e) => setPProvider(e.target.value)} className="w-36 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
            </label>
            <label className="space-y-1">
              <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Input $/1M</span>
              <input type="number" step="0.01" min={0} value={pInput} onChange={(e) => setPInput(e.target.value)} className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
            </label>
            <label className="space-y-1">
              <span className="block text-[10px] uppercase tracking-wider text-[#A1A1AA]">Output $/1M</span>
              <input type="number" step="0.01" min={0} value={pOutput} onChange={(e) => setPOutput(e.target.value)} className="w-28 rounded-lg border border-slate-700/60 bg-[#0A0A0A] px-2.5 py-1.5 font-mono text-white" />
            </label>
            <button type="button" onClick={() => void handleSavePricing()} className="tf-btn-primary rounded-lg px-4 py-1.5 text-xs font-medium">
              Save Pricing
            </button>
            {pMsg && <span className="text-[11px] text-tf-text">{pMsg}</span>}
          </div>
        </SurfaceCard>
      )}

      {/* Budget progress meter */}
      <SurfaceCard
        title="Budget Utilization"
        subtitle={
          totals.monthlyBudget > 0
            ? 'Backend-reported monthly expenditure vs configured budget ceiling'
            : 'Token Budget Guardian utilization from GET /api/v1/budget (no USD ceiling configured on backend)'
        }
        action={
          totals.monthlyBudget > 0 ? (
            <Badge tone={totals.budgetUtilizationPercent >= 90 ? 'red' : totals.budgetUtilizationPercent >= 75 ? 'orange' : 'green'} dot>
              {totals.budgetUtilizationPercent >= 90
                ? 'Critical Threshold'
                : totals.budgetUtilizationPercent >= 75
                  ? 'Warning Zone'
                  : 'Within Budget'}
            </Badge>
          ) : (
            <Link
              to="/budget"
              className="inline-flex items-center gap-1 text-xs font-medium text-tf-primary hover:underline"
            >
              Open Token Budget <ArrowRight className="h-3 w-3" />
            </Link>
          )
        }
      >
        <div className="space-y-3">
          {totals.monthlyBudget > 0 ? (
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
              <span className="font-mono font-bold text-[#FFFFFF] tabular-nums">
                {formatCurrency(totals.monthlyExpenditure, currency)}
                <span className="ml-2 text-xs font-normal text-[#A1A1AA]">
                  used of {formatCurrency(totals.monthlyBudget, currency, 0)}
                </span>
              </span>
              <span className="font-mono text-xs text-[#A1A1AA] tabular-nums">
                Remaining:{' '}
                <strong className="text-[#FFFFFF]">
                  {formatCurrency(Math.max(0, totals.monthlyBudget - totals.monthlyExpenditure), currency)}
                </strong>
              </span>
            </div>
          ) : (
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
              <span className="font-mono font-bold text-[#FFFFFF] tabular-nums">
                {formatPercent(totals.budgetUtilizationPercent)} token budget used
              </span>
              <span className="text-xs text-[#A1A1AA]">
                No fake USD budget ceiling displayed — see Budget page for exact token counts.
              </span>
            </div>
          )}

          <div className="relative h-3 overflow-hidden rounded-full bg-slate-800/90">
            <div
              className={`h-full rounded-full transition-all duration-500 ${barTone}`}
              style={{ width: `${Math.min(100, totals.budgetUtilizationPercent)}%` }}
            />
            <div
              className="absolute inset-y-0 w-[2px] bg-white/60"
              style={{ left: '75%' }}
              title="75% warning threshold"
            />
          </div>

          <div className="flex justify-between font-mono text-[10px] text-[#A1A1AA]">
            <span>0%</span>
            <span>50%</span>
            <span>75% Alert</span>
            <span>100%</span>
          </div>
        </div>
      </SurfaceCard>

      {/* Cost trend */}
      <ChartFrame
        title="Expenditure Trend"
        subtitle="Cumulative interval spend reported by the billing telemetry endpoint"
        legend={[{ label: `Spend (${currency})`, color: CHART_COLORS.green }]}
      >
        <div className="h-[270px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={series} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="costGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={CHART_COLORS.green} stopOpacity={0.38} />
                  <stop offset="95%" stopColor={CHART_COLORS.green} stopOpacity={0.02} />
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
                tickFormatter={(v: number) => `$${v}`}
                tick={{ fill: CHART_COLORS.axisText, fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                width={60}
              />
              <Tooltip
                content={<ChartTooltip valueFormatter={(val) => formatCurrency(val, currency)} />}
              />
              <Area
                type="monotone"
                dataKey="cost"
                name="Expenditure"
                stroke={CHART_COLORS.green}
                strokeWidth={2.4}
                fill="url(#costGrad)"
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </ChartFrame>

      {/* Provider & Model cost charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartFrame
          title="Cost per Provider"
          subtitle="Backend-aggregated spend split by AI provider"
        >
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-2">
            <div className="h-[230px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={byProvider}
                    dataKey="cost"
                    nameKey="provider"
                    innerRadius="58%"
                    outerRadius="88%"
                    paddingAngle={3}
                    stroke="#000000"
                    strokeWidth={2}
                  >
                    {byProvider.map((p, i) => (
                      <Cell key={p.provider} fill={palette[i % palette.length]} />
                    ))}
                  </Pie>
                  <Tooltip
                    content={
                      <ChartTooltip valueFormatter={(val) => formatCurrency(val, currency)} />
                    }
                  />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div className="space-y-2.5">
              {byProvider.map((p, i) => (
                <div key={p.provider} className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 text-[#FFFFFF]">
                    <span
                      className="h-2.5 w-2.5 rounded-sm"
                      style={{ backgroundColor: palette[i % palette.length] }}
                    />
                    {p.provider}
                  </span>
                  <span className="font-mono text-[#FFFFFF] tabular-nums">
                    {formatCurrency(p.cost, currency)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </ChartFrame>

        <ChartFrame
          title="Cost per Model"
          subtitle="Highest-spend models ranked by reported cost"
        >
          <div className="h-[245px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={byModel}
                layout="vertical"
                margin={{ top: 4, right: 16, left: 10, bottom: 0 }}
              >
                <CartesianGrid stroke={CHART_COLORS.grid} strokeDasharray="3 3" horizontal={false} />
                <XAxis
                  type="number"
                  tickFormatter={(v: number) => `$${v}`}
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
                    <ChartTooltip valueFormatter={(val) => formatCurrency(val, currency)} />
                  }
                />
                <Bar dataKey="cost" name="Reported Cost" radius={[0, 5, 5, 0]}>
                  {byModel.map((m, i) => (
                    <Cell key={m.model} fill={palette[i % palette.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartFrame>
      </div>

      {/* Cost breakdown table */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <DataTableShell
          title="Cost Breakdown by Workload"
          subtitle="Estimated categorization from backend billing tags"
        >
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Category</th>
                <th className="px-5 py-3 text-right font-medium">Share</th>
                <th className="px-5 py-3 text-right font-medium">Amount</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {breakdown.map((item) => (
                <tr key={item.category} className="hover:bg-[#171717]/60">
                  <td className="px-5 py-3 font-medium text-[#FFFFFF]">{item.category}</td>
                  <td className="px-5 py-3 text-right font-mono text-tf-primary tabular-nums">
                    {formatPercent(item.sharePercent, 0)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono font-semibold text-[#FFFFFF] tabular-nums">
                    {formatCurrency(item.amount, currency)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </DataTableShell>

        <DataTableShell
          title="Provider Spend Summary"
          subtitle="Volume vs reported expenditure per upstream provider"
        >
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-700/40 bg-[#0A0A0A]/80 text-[11px] uppercase tracking-wider text-[#A1A1AA]">
              <tr>
                <th className="px-5 py-3 font-medium">Provider</th>
                <th className="px-5 py-3 text-right font-medium">Requests</th>
                <th className="px-5 py-3 text-right font-medium">Tokens</th>
                <th className="px-5 py-3 text-right font-medium">Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {byProvider.map((p) => (
                <tr key={p.provider} className="hover:bg-[#171717]/60">
                  <td className="px-5 py-3 font-medium text-[#FFFFFF]">{p.provider}</td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatCompactNumber(p.requests)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono text-[#A1A1AA] tabular-nums">
                    {formatCompactNumber(p.totalTokens)}
                  </td>
                  <td className="px-5 py-3 text-right font-mono font-semibold text-[#4ADE80] tabular-nums">
                    {formatCurrency(p.cost, currency)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </DataTableShell>
      </div>
    </div>
  );
}
