import { apiClient, pingBackendHealth } from './apiClient';
import { API_ENDPOINTS } from './config';
import {
  getMockAlerts,
  getMockCostAnalytics,
  getMockLoops,
  getMockMonitoringRequests,
  getMockSummary,
  getMockTokenAnalytics,
} from './mockData';
import type {
  AlertsResponse,
  ApiEnvelope,
  ApiRequestLog,
  CostAnalyticsResponse,
  DashboardSummaryResponse,
  LoopsResponse,
  ModelUsageMetric,
  MonitoringRequestsResponse,
  ProviderUsageMetric,
  RequestStatus,
  TimeRange,
  TimeSeriesPoint,
  TokenAnalyticsResponse,
} from '@/types/api';

/* Exact response shapes from shared repo backend/app/models.py */
export interface BackendUsageRecord {
  request_id: string;
  model: string;
  provider: string;
  started_at: string;
  duration_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  tokens_are_estimated: boolean;
  status: string;
  error_detail: string | null;
}

export interface BackendUsageListResponse {
  total: number;
  page: number;
  page_size: number;
  records: BackendUsageRecord[];
}

export interface BackendUsageSummaryResponse {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  cost_summary: {
    input_cost_usd: string;
    output_cost_usd: string;
    total_cost_usd: string;
    is_simulated: boolean;
  };
}

export interface BackendUsageByProviderResponse {
  total_providers: number;
  providers: Array<{
    provider: string;
    model: string;
    request_count: number;
    successful_requests: number;
    failed_requests: number;
    total_prompt_tokens: number;
    total_completion_tokens: number;
    total_tokens: number;
    tokens_are_estimated: boolean;
  }>;
}

export interface BackendBudgetScopeStatus {
  scope: string;
  scope_kind: string;
  configured_budget_tokens: number;
  consumed_tokens: number;
  reserved_tokens: number;
  remaining_tokens: number;
  utilization_pct: number;
  warning_level: string;
  blocked_request_count: number;
  recommendation: string | null;
}

export interface BackendBudgetOverviewResponse {
  global_budget: BackendBudgetScopeStatus;
  tasks: BackendBudgetScopeStatus[];
  agents: BackendBudgetScopeStatus[];
  request_token_limit: number;
}

const PALETTE = ['#00A3FE', '#FF2E88', '#22C55E', '#F59E0B', '#38BDF8'];

function mockDelay<T>(factory: () => T, ms = 160): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(factory()), ms));
}

function mapStatus(status: string): RequestStatus {
  if (status === 'success') return 'success';
  if (status === 'budget_exceeded') return 'rate_limited';
  if (status === 'pending') return 'pending';
  return 'failed';
}

function sortRecordsNewestFirst(records: BackendUsageRecord[]): BackendUsageRecord[] {
  return [...records].sort((a, b) => {
    const ta = new Date(a.started_at).getTime();
    const tb = new Date(b.started_at).getTime();
    if (!Number.isNaN(ta) && !Number.isNaN(tb)) return tb - ta;
    return b.started_at.localeCompare(a.started_at);
  });
}

function toRequestLog(r: BackendUsageRecord): ApiRequestLog {
  return {
    id: r.request_id,
    timestamp: r.started_at,
    endpoint: API_ENDPOINTS.chat,
    method: 'POST',
    provider: r.provider,
    model: r.model,
    inputTokens: r.prompt_tokens,
    outputTokens: r.completion_tokens,
    totalTokens: r.total_tokens,
    latencyMs: Math.round(r.duration_ms),
    status: mapStatus(r.status),
    httpStatus: r.status === 'success' ? 200 : r.status === 'budget_exceeded' ? 400 : 502,
    cost: 0,
    clientApp: 'gateway',
    traceId: r.request_id,
    errorMessage: r.error_detail ?? undefined,
  };
}

function buildHourlySeries(records: BackendUsageRecord[]): TimeSeriesPoint[] {
  const buckets = new Map<string, TimeSeriesPoint>();
  for (const r of records) {
    const dt = new Date(r.started_at);
    const label = Number.isNaN(dt.getTime())
      ? r.started_at.slice(0, 13)
      : `${String(dt.getMonth() + 1).padStart(2, '0')}/${String(dt.getDate()).padStart(2, '0')} ${String(dt.getHours()).padStart(2, '0')}:00`;
    const key = Number.isNaN(dt.getTime())
      ? r.started_at.slice(0, 13)
      : `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}T${String(dt.getHours()).padStart(2, '0')}:00`;
    const existing = buckets.get(key) ?? {
      timestamp: key,
      label,
      inputTokens: 0,
      outputTokens: 0,
      totalTokens: 0,
      requests: 0,
      failedRequests: 0,
      cost: 0,
      avgLatencyMs: 0,
    };
    const prevReq = existing.requests;
    existing.inputTokens += r.prompt_tokens;
    existing.outputTokens += r.completion_tokens;
    existing.totalTokens += r.total_tokens;
    existing.requests += 1;
    if (r.status !== 'success') existing.failedRequests += 1;
    existing.avgLatencyMs = Math.round(
      (existing.avgLatencyMs * prevReq + r.duration_ms) / existing.requests,
    );
    buckets.set(key, existing);
  }
  return Array.from(buckets.values()).sort((a, b) => a.timestamp.localeCompare(b.timestamp));
}

function buildModelAndProvider(
  providersData: BackendUsageByProviderResponse,
  records: BackendUsageRecord[] = [],
): {
  byModel: ModelUsageMetric[];
  byProvider: ProviderUsageMetric[];
} {
  const modelLatency = new Map<string, { sum: number; count: number }>();
  const providerLatency = new Map<string, { sum: number; count: number }>();
  for (const r of records) {
    if (typeof r.duration_ms === 'number' && Number.isFinite(r.duration_ms) && r.duration_ms > 0) {
      const mKey = `${r.provider}::${r.model}`;
      const mPrev = modelLatency.get(mKey) ?? { sum: 0, count: 0 };
      modelLatency.set(mKey, { sum: mPrev.sum + r.duration_ms, count: mPrev.count + 1 });
      const pPrev = providerLatency.get(r.provider) ?? { sum: 0, count: 0 };
      providerLatency.set(r.provider, { sum: pPrev.sum + r.duration_ms, count: pPrev.count + 1 });
    }
  }

  const grandTotal = providersData.providers.reduce((s, p) => s + p.total_tokens, 0) || 1;
  const byModel: ModelUsageMetric[] = providersData.providers.map((p) => {
    const lat = modelLatency.get(`${p.provider}::${p.model}`);
    return {
      model: p.model,
      provider: p.provider,
      inputTokens: p.total_prompt_tokens,
      outputTokens: p.total_completion_tokens,
      totalTokens: p.total_tokens,
      requests: p.request_count,
      cost: 0,
      avgLatencyMs: lat && lat.count > 0 ? Math.round(lat.sum / lat.count) : 0,
      errorRatePercent: p.request_count ? Number(((p.failed_requests / p.request_count) * 100).toFixed(1)) : 0,
      sharePercent: Number(((p.total_tokens / grandTotal) * 100).toFixed(1)),
    };
  });

  const provMap = new Map<string, ProviderUsageMetric>();
  for (const p of providersData.providers) {
    const existing = provMap.get(p.provider);
    if (!existing) {
      const pLat = providerLatency.get(p.provider);
      provMap.set(p.provider, {
        provider: p.provider,
        inputTokens: p.total_prompt_tokens,
        outputTokens: p.total_completion_tokens,
        totalTokens: p.total_tokens,
        requests: p.request_count,
        cost: 0,
        avgLatencyMs: pLat && pLat.count > 0 ? Math.round(pLat.sum / pLat.count) : 0,
        status: p.failed_requests > 0 ? 'degraded' : 'healthy',
        sharePercent: Number(((p.total_tokens / grandTotal) * 100).toFixed(1)),
      });
    } else {
      existing.inputTokens += p.total_prompt_tokens;
      existing.outputTokens += p.total_completion_tokens;
      existing.totalTokens += p.total_tokens;
      existing.requests += p.request_count;
      existing.sharePercent = Number(((existing.totalTokens / grandTotal) * 100).toFixed(1));
    }
  }
  return { byModel, byProvider: Array.from(provMap.values()) };
}

export async function fetchRawBudget(): Promise<BackendBudgetOverviewResponse> {
  const res = await apiClient.get<BackendBudgetOverviewResponse>(API_ENDPOINTS.budget);
  return res.data;
}

export interface DiscoveredModel {
  id: string;
  model: string;
  provider: string;
  available: boolean;
  availability_reason: string;
  is_mock: boolean;
  max_tokens_ceiling: number;
  pricing: {
    input_per_million_usd: string;
    output_per_million_usd: string;
    currency: string;
    is_simulated: boolean;
    label: string;
  } | null;
}

export interface ModelCatalogResponse {
  total: number;
  available_count: number;
  models: DiscoveredModel[];
  source: string;
}

export async function fetchModelsCatalog(): Promise<ModelCatalogResponse> {
  const res = await apiClient.get<ModelCatalogResponse>(API_ENDPOINTS.models);
  return res.data;
}

export interface BackendProtectionResponse {
  status: 'active' | 'inactive' | 'warning';
  verified: boolean;
  circuit_breaker_state: string;
  circuit_breaker_failures: number;
  current_requests_per_minute: number;
  config: {
    enabled: boolean;
    max_requests_per_minute: number;
    max_tokens_per_request: number;
    abnormal_spike_multiplier: number;
    updated_at: string;
  };
  policies: Array<{
    id: string;
    name: string;
    enabled: boolean;
    threshold: string;
    action: string;
    description: string;
  }>;
  totals: {
    total_events: number;
    blocked_events: number;
    warned_events: number;
    active_policies: number;
    total_policies: number;
  };
  events: Array<{
    event_id: string;
    request_id: string;
    policy: string;
    action: string;
    severity: string;
    model: string;
    provider: string;
    agent_id: string;
    task_id: string;
    reason: string;
    created_at: string;
  }>;
}

export async function fetchProtectionStatus(): Promise<BackendProtectionResponse> {
  const res = await apiClient.get<BackendProtectionResponse>(API_ENDPOINTS.protection);
  return res.data;
}

export async function updateProtectionConfig(cfg: {
  enabled: boolean;
  max_requests_per_minute: number;
  max_tokens_per_request: number;
  abnormal_spike_multiplier: number;
}): Promise<void> {
  await apiClient.post(API_ENDPOINTS.protectionConfig, cfg);
}

export async function resetBackendCircuitBreaker(): Promise<void> {
  await apiClient.post(API_ENDPOINTS.protectionResetBreaker);
}

export async function updateBudgetConfig(cfg: {
  request_token_limit: number;
  task_token_limit: number;
  agent_token_limit: number;
  global_token_limit: number;
}): Promise<void> {
  await apiClient.post(API_ENDPOINTS.budgetConfig, cfg);
}

export interface BudgetHistoryEntry {
  event_id: string;
  event_type: string;
  scope: string;
  consumed_tokens: number;
  limit_tokens: number;
  utilization_pct: number;
  detail: string;
  created_at: string;
}

export async function fetchBudgetHistory(): Promise<{ total: number; events: BudgetHistoryEntry[] }> {
  const res = await apiClient.get<{ total: number; events: BudgetHistoryEntry[] }>(API_ENDPOINTS.budgetHistory);
  return res.data;
}

export interface PricingEntryItem {
  model: string;
  provider: string;
  input_per_million: string;
  output_per_million: string;
  currency: string;
  is_simulated: boolean;
  label: string;
  updated_at: string;
}

export interface BackendCostAnalyticsResponse {
  currency: string;
  cost_basis: 'estimated' | 'simulated' | 'unpriced';
  is_estimated: boolean;
  totals: { input_cost_usd: string; output_cost_usd: string; total_cost_usd: string };
  pricing: PricingEntryItem[];
  daily: Array<{ date: string; input_cost_usd: string; output_cost_usd: string; total_cost_usd: string; tokens: number }>;
  monthly: Array<{ month: string; input_cost_usd: string; output_cost_usd: string; total_cost_usd: string; tokens: number }>;
  by_provider: Array<{ provider: string; input_cost_usd: string; output_cost_usd: string; total_cost_usd: string; tokens: number; requests: number }>;
  by_model: Array<{ model: string; provider: string; input_cost_usd: string; output_cost_usd: string; total_cost_usd: string; tokens: number; requests: number; cost_status: string }>;
  note: string;
}

export async function fetchBackendCostAnalytics(): Promise<BackendCostAnalyticsResponse> {
  const res = await apiClient.get<BackendCostAnalyticsResponse>(API_ENDPOINTS.analyticsCosts);
  return res.data;
}

export async function saveModelPricing(entry: {
  model: string;
  provider: string;
  input_per_million_usd: string;
  output_per_million_usd: string;
  label: string;
}): Promise<void> {
  await apiClient.post(API_ENDPOINTS.analyticsPricing, entry);
}

export async function updateLoopConfig(cfg: {
  threshold: number;
  window_seconds: number;
  failure_threshold: number;
}): Promise<void> {
  await apiClient.post(API_ENDPOINTS.loopsConfig, cfg);
}

export async function markAllAlertsReadOnBackend(): Promise<void> {
  await apiClient.post(API_ENDPOINTS.alertsMarkAllRead);
}

export interface BackendComparisonResponse {
  has_real_data: boolean;
  note: string;
  summary: {
    total_runs: number;
    original_tokens: number;
    optimized_tokens: number;
    tokens_saved: number;
    token_savings_pct: number;
    original_avg_latency_ms: number;
    optimized_avg_latency_ms: number;
    estimated_cost_saved_usd: string;
  };
  runs: Array<{
    run_id: string;
    request_id: string;
    model: string;
    provider: string;
    original_tokens: number;
    optimized_tokens: number;
    tokens_saved: number;
    original_latency_ms: number;
    optimized_latency_ms: number;
    estimated_cost_saved_usd: string;
    status: string;
    rationale: string[];
    created_at: string;
  }>;
}

export async function fetchBackendComparison(): Promise<BackendComparisonResponse> {
  const res = await apiClient.get<BackendComparisonResponse>(API_ENDPOINTS.comparison);
  return res.data;
}

export interface SupportedLanguageItem {
  id: string;
  display_name: string;
  aliases: string[];
  extensions: string[];
  detection_supported: boolean;
  request_count: number;
  total_tokens: number;
}

export interface SupportedLanguagesResponse {
  total: number;
  detection_methods: string[];
  languages: SupportedLanguageItem[];
  note: string;
}

export async function fetchSupportedLanguages(): Promise<SupportedLanguagesResponse> {
  const res = await apiClient.get<SupportedLanguagesResponse>(API_ENDPOINTS.languages);
  return res.data;
}

export interface LanguageAnalyticsItem {
  language: string;
  display_name: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  share_pct: number;
}

export interface LanguageAnalyticsResponse {
  total_tokens: number;
  total_requests: number;
  supported_language_count: number;
  languages: LanguageAnalyticsItem[];
}

export async function fetchLanguageAnalytics(): Promise<LanguageAnalyticsResponse> {
  const res = await apiClient.get<LanguageAnalyticsResponse>(API_ENDPOINTS.analyticsLanguages);
  return res.data;
}

export const telemetryService = {
  async getSummary(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<DashboardSummaryResponse>> {
    if (useMock) return mockDelay(() => getMockSummary(range));

    const [summaryRes, usageRes, providersRes, health, loopsEnv, alertsEnv] = await Promise.all([
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageByProviderResponse>(API_ENDPOINTS.usageProviders),
      pingBackendHealth(),
      telemetryService.getLoops(range, false).catch(() => null),
      telemetryService.getAlerts(range, false).catch(() => null),
    ]);

    const s = summaryRes.data;
    const records = sortRecordsNewestFirst(usageRes.data.records);
    const series = buildHourlySeries(records);
    const { byProvider } = buildModelAndProvider(providersRes.data, records);
    const totalCost = Number.parseFloat(s.cost_summary.total_cost_usd) || 0;
    const avgLat = records.length
      ? Math.round(records.reduce((sum, r) => sum + r.duration_ms, 0) / records.length)
      : 0;
    const errRate = s.total_requests ? Number(((s.failed_requests / s.total_requests) * 100).toFixed(2)) : 0;

    return {
      data: {
        kpis: {
          totalTokens: s.total_tokens,
          totalTokensDelta: { value: 0, trend: 'neutral', label: `estimated/actual from backend` },
          totalRequests: s.total_requests,
          totalRequestsDelta: { value: 0, trend: 'neutral', label: `${s.successful_requests} ok • ${s.failed_requests} failed` },
          totalExpenditure: totalCost,
          totalExpenditureDelta: { value: 0, trend: 'neutral', label: s.cost_summary.is_simulated ? 'simulated cost' : 'reported cost' },
          currency: 'USD',
          detectedLoops: loopsEnv?.data.totals.totalDetected ?? 0,
          confirmedLoops: loopsEnv?.data.totals.confirmedLoops ?? 0,
          suspectedPatterns: loopsEnv?.data.totals.suspectedPatterns ?? 0,
          detectedLoopsDelta: {
            value: 0,
            trend: 'neutral',
            label: `${loopsEnv?.data.totals.confirmedLoops ?? 0} confirmed • ${loopsEnv?.data.totals.suspectedPatterns ?? 0} suspected`,
          },
        },
        tokenSeries: series,
        costDistribution: byProvider.map((p, i) => ({
          name: p.provider,
          value: p.totalTokens,
          color: PALETTE[i % PALETTE.length],
        })),
        recentRequests: records.slice(0, 6).map(toRequestLog),
        recentAlerts: alertsEnv?.data.alerts ?? [],
        systemHealth: {
          overall: health.reachable ? (errRate >= 10 ? 'degraded' : 'healthy') : 'critical',
          uptimePercent: health.reachable ? 100 : 0,
          avgLatencyMs: avgLat,
          errorRatePercent: errRate,
          activeProviders: providersRes.data.total_providers,
          services: [
            {
              name: 'TOKENFUSE FastAPI Gateway',
              status: health.reachable ? 'healthy' : 'critical',
              latencyMs: health.latencyMs,
              uptimePercent: health.reachable ? 100 : 0,
            },
            {
              name: 'SQLite Usage Ledger',
              status: health.reachable ? 'healthy' : 'critical',
              latencyMs: avgLat,
              uptimePercent: health.reachable ? 100 : 0,
            },
          ],
        },
      },
      meta: {
        source: s.cost_summary.is_simulated ? 'mock' : 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: s.cost_summary.is_simulated
          ? 'Real backend response: mock provider active (tokens estimated, costs simulated).'
          : 'Live backend telemetry.',
      },
    };
  },

  async getTokenAnalytics(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<TokenAnalyticsResponse>> {
    if (useMock) return mockDelay(() => getMockTokenAnalytics(range));

    const [summaryRes, usageRes, providersRes] = await Promise.all([
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageByProviderResponse>(API_ENDPOINTS.usageProviders),
    ]);

    const s = summaryRes.data;
    const series = buildHourlySeries(usageRes.data.records);
    const { byModel, byProvider } = buildModelAndProvider(providersRes.data, usageRes.data.records);
    const peak = series.reduce<TimeSeriesPoint | null>(
      (best, p) => (!best || p.totalTokens > best.totalTokens ? p : best),
      null,
    );

    return {
      data: {
        totals: {
          inputTokens: s.total_prompt_tokens,
          outputTokens: s.total_completion_tokens,
          totalTokens: s.total_tokens,
          inputRatioPercent: s.total_tokens ? Number(((s.total_prompt_tokens / s.total_tokens) * 100).toFixed(1)) : 0,
          outputRatioPercent: s.total_tokens ? Number(((s.total_completion_tokens / s.total_tokens) * 100).toFixed(1)) : 0,
          peakTokensPerInterval: peak?.totalTokens ?? 0,
          peakLabel: peak?.label ?? '—',
          avgTokensPerRequest: s.total_requests ? Math.round(s.total_tokens / s.total_requests) : 0,
        },
        series,
        byModel,
        byProvider,
      },
      meta: {
        source: s.cost_summary.is_simulated ? 'mock' : 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
      },
    };
  },

  async getCostAnalytics(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<CostAnalyticsResponse>> {
    if (useMock) return mockDelay(() => getMockCostAnalytics(range));

    const [costRes, usageRes, budgetRes, summaryRes] = await Promise.all([
      fetchBackendCostAnalytics(),
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      fetchRawBudget(),
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
    ]);

    const s = summaryRes.data;
    const totalCost = Number.parseFloat(costRes.totals.total_cost_usd) || 0;
    const inputCost = Number.parseFloat(costRes.totals.input_cost_usd) || 0;
    const outputCost = Number.parseFloat(costRes.totals.output_cost_usd) || 0;
    const series = buildHourlySeries(usageRes.data.records);
    const gb = budgetRes.global_budget;
    const totalTok = s.total_tokens || 1;

    const byProvider = costRes.by_provider.map((p) => ({
      provider: p.provider,
      inputTokens: 0,
      outputTokens: 0,
      totalTokens: p.tokens,
      requests: p.requests,
      cost: Number.parseFloat(p.total_cost_usd) || 0,
      avgLatencyMs: 0,
      status: 'healthy' as const,
      sharePercent: Number(((p.tokens / totalTok) * 100).toFixed(1)),
    }));
    const byModel = costRes.by_model.map((m) => ({
      model: m.model,
      provider: m.provider,
      inputTokens: 0,
      outputTokens: 0,
      totalTokens: m.tokens,
      requests: m.requests,
      cost: Number.parseFloat(m.total_cost_usd) || 0,
      avgLatencyMs: 0,
      errorRatePercent: 0,
      sharePercent: Number(((m.tokens / totalTok) * 100).toFixed(1)),
    }));

    return {
      data: {
        currency: 'USD',
        totals: {
          totalExpenditure: totalCost,
          dailyExpenditure: costRes.daily.length
            ? Number.parseFloat(costRes.daily[costRes.daily.length - 1].total_cost_usd) || 0
            : totalCost,
          monthlyExpenditure: costRes.monthly.length
            ? Number.parseFloat(costRes.monthly[costRes.monthly.length - 1].total_cost_usd) || 0
            : totalCost,
          projectedMonthlyExpenditure: totalCost,
          monthlyBudget: 0,
          budgetUtilizationPercent: gb.utilization_pct,
          costPerThousandTokens: s.total_tokens ? Number(((totalCost / s.total_tokens) * 1000).toFixed(6)) : 0,
        },
        pricingNote: `${costRes.cost_basis.toUpperCase()}: ${costRes.note}`,
        series,
        byProvider,
        byModel,
        breakdown: totalCost > 0
          ? [
              { category: 'Prompt Input Cost (Estimated)', amount: inputCost, sharePercent: Number(((inputCost / totalCost) * 100).toFixed(1)) },
              { category: 'Completion Output Cost (Estimated)', amount: outputCost, sharePercent: Number(((outputCost / totalCost) * 100).toFixed(1)) },
            ]
          : [],
      },
      meta: {
        source: costRes.cost_basis === 'simulated' ? 'mock' : 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: costRes.note,
      },
    };
  },

  async getMonitoringRequests(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<MonitoringRequestsResponse>> {
    if (useMock) return mockDelay(() => getMockMonitoringRequests(range));

    const [usageRes, summaryRes] = await Promise.all([
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
    ]);
    const logs = sortRecordsNewestFirst(usageRes.data.records).map(toRequestLog);
    const latencies = logs.map((l) => l.latencyMs).filter((ms) => ms > 0).sort((a, b) => a - b);
    const avgLatencyMs = latencies.length ? Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length) : 0;
    const p95LatencyMs = latencies.length ? latencies[Math.min(latencies.length - 1, Math.floor(latencies.length * 0.95))] : 0;
    const s = summaryRes.data;

    return {
      data: {
        totals: {
          total: s.total_requests,
          successful: s.successful_requests,
          failed: s.failed_requests,
          pending: 0,
          rateLimited: logs.filter((l) => l.status === 'rate_limited').length,
          avgLatencyMs,
          p95LatencyMs,
          successRatePercent: s.total_requests ? Number(((s.successful_requests / s.total_requests) * 100).toFixed(1)) : 0,
        },
        latencySeries: buildHourlySeries(usageRes.data.records),
        providers: Array.from(new Set(logs.map((l) => l.provider))),
        models: Array.from(new Set(logs.map((l) => l.model))),
        requests: logs,
      },
      meta: {
        source: s.cost_summary.is_simulated ? 'mock' : 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
      },
    };
  },

  async getLoops(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<LoopsResponse>> {
    if (useMock) return mockDelay(() => getMockLoops(range));
    const res = await apiClient.get<{
      status: string;
      config: { threshold: number; window_seconds: number; failure_threshold: number };
      totals: {
        total_detected: number;
        active_alerts: number;
        confirmed_loops: number;
        suspected_patterns: number;
        resolved_count: number;
      };
      frequency_series: Array<{ label: string; confirmed: number; suspected: number }>;
      events: Array<{
        event_id: string;
        signature_hash: string;
        action_id: string;
        outcome: string;
        model: string;
        provider: string;
        agent_id: string;
        task_id: string;
        repetition_count: number;
        confidence: number;
        severity: 'confirmed' | 'suspected';
        status: 'active' | 'investigating' | 'resolved';
        reason: string;
        recommended_action: string;
        detected_at: string;
      }>;
    }>(API_ENDPOINTS.loops);
    const body = res.data;
    return {
      data: {
        totals: {
          totalDetected: body.totals.total_detected,
          activeAlerts: body.totals.active_alerts,
          confirmedLoops: body.totals.confirmed_loops,
          suspectedPatterns: body.totals.suspected_patterns,
          resolvedCount: body.totals.resolved_count,
          totalWastedTokens: 0,
          totalWastedCost: 0,
        },
        frequencySeries: body.frequency_series,
        events: body.events.map((e) => ({
          id: e.event_id,
          detectedAt: e.detected_at,
          lastSeenAt: e.detected_at,
          classification: e.severity === 'confirmed' ? 'confirmed_loop' : 'suspected_pattern',
          severity: e.severity === 'confirmed' ? 'critical' : 'medium',
          status: e.status,
          provider: e.provider,
          model: e.model,
          endpoint: API_ENDPOINTS.chat,
          clientApp: `${e.agent_id}/${e.task_id}`,
          signature: `${e.action_id} (${e.signature_hash})`,
          repeatCount: e.repetition_count,
          windowSeconds: body.config.window_seconds,
          estimatedWastedTokens: 0,
          estimatedWastedCost: 0,
          confidencePercent: Math.round(e.confidence * 100),
          summary: `${e.reason} (recommended: ${e.recommended_action})`,
        })),
      },
      meta: {
        source: 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: `Connected to live GET /api/v1/loops (threshold=${body.config.threshold}, window=${body.config.window_seconds}s, failure_threshold=${body.config.failure_threshold}).`,
      },
    };
  },

  async getAlerts(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<AlertsResponse>> {
    if (useMock) return mockDelay(() => getMockAlerts(range));
    const res = await apiClient.get<{
      totals: { total: number; unread: number; critical: number; high: number; medium: number; low: number };
      alerts: Array<{
        alert_id: string;
        category: string;
        severity: 'critical' | 'high' | 'medium' | 'low';
        title: string;
        description: string;
        source: string;
        read: boolean;
        acknowledged: boolean;
        occurrence_count: number;
        created_at: string;
        updated_at: string;
      }>;
    }>(API_ENDPOINTS.alerts);
    const body = res.data;
    const catMap: Record<string, 'tokens' | 'cost' | 'loop' | 'latency' | 'provider' | 'system'> = {
      token: 'tokens',
      budget: 'cost',
      loop: 'loop',
      protection: 'system',
    };
    return {
      data: {
        totals: body.totals,
        alerts: body.alerts.map((a) => ({
          id: a.alert_id,
          title: a.occurrence_count > 1 ? `${a.title} (×${a.occurrence_count})` : a.title,
          description: a.description,
          severity: a.severity,
          category: catMap[a.category] ?? 'system',
          source: a.source,
          timestamp: a.updated_at,
          read: a.read,
          acknowledged: a.acknowledged,
        })),
      },
      meta: {
        source: 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: 'Connected to live GET /api/v1/alerts (deduplicated SQLite alert store).',
      },
    };
  },

  async updateLoopStatus(loopId: string, status: 'active' | 'investigating' | 'resolved', useMock: boolean): Promise<{ synced: boolean }> {
    if (useMock) return { synced: false };
    await apiClient.post(`${API_ENDPOINTS.loops}/${encodeURIComponent(loopId)}/status`, { status });
    return { synced: true };
  },

  async updateAlertFlags(alertId: string, patch: { read?: boolean; acknowledged?: boolean }, useMock: boolean): Promise<{ synced: boolean }> {
    if (useMock) return { synced: false };
    await apiClient.post(`${API_ENDPOINTS.alerts}/${encodeURIComponent(alertId)}`, patch);
    return { synced: true };
  },
};
