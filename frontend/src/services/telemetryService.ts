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
      : `${String(dt.getHours()).padStart(2, '0')}:00`;
    const key = Number.isNaN(dt.getTime()) ? r.started_at.slice(0, 13) : `${dt.toISOString().slice(0, 13)}:00:00Z`;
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

function buildModelAndProvider(providersData: BackendUsageByProviderResponse): {
  byModel: ModelUsageMetric[];
  byProvider: ProviderUsageMetric[];
} {
  const grandTotal = providersData.providers.reduce((s, p) => s + p.total_tokens, 0) || 1;
  const byModel: ModelUsageMetric[] = providersData.providers.map((p) => ({
    model: p.model,
    provider: p.provider,
    inputTokens: p.total_prompt_tokens,
    outputTokens: p.total_completion_tokens,
    totalTokens: p.total_tokens,
    requests: p.request_count,
    cost: 0,
    avgLatencyMs: 0,
    errorRatePercent: p.request_count ? Number(((p.failed_requests / p.request_count) * 100).toFixed(1)) : 0,
    sharePercent: Number(((p.total_tokens / grandTotal) * 100).toFixed(1)),
  }));

  const provMap = new Map<string, ProviderUsageMetric>();
  for (const p of providersData.providers) {
    const existing = provMap.get(p.provider);
    if (!existing) {
      provMap.set(p.provider, {
        provider: p.provider,
        inputTokens: p.total_prompt_tokens,
        outputTokens: p.total_completion_tokens,
        totalTokens: p.total_tokens,
        requests: p.request_count,
        cost: 0,
        avgLatencyMs: 0,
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

export const telemetryService = {
  async getSummary(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<DashboardSummaryResponse>> {
    if (useMock) return mockDelay(() => getMockSummary(range));

    const [summaryRes, usageRes, providersRes, health] = await Promise.all([
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageByProviderResponse>(API_ENDPOINTS.usageProviders),
      pingBackendHealth(),
    ]);

    const s = summaryRes.data;
    const records = usageRes.data.records;
    const series = buildHourlySeries(records);
    const { byProvider } = buildModelAndProvider(providersRes.data);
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
          detectedLoops: 0,
          confirmedLoops: 0,
          suspectedPatterns: 0,
          detectedLoopsDelta: { value: 0, trend: 'neutral', label: 'loop HTTP API pending' },
        },
        tokenSeries: series,
        costDistribution: byProvider.map((p, i) => ({
          name: p.provider,
          value: p.totalTokens,
          color: PALETTE[i % PALETTE.length],
        })),
        recentRequests: records.slice(0, 6).map(toRequestLog),
        recentAlerts: [],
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
    const { byModel, byProvider } = buildModelAndProvider(providersRes.data);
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

    const [summaryRes, usageRes, providersRes, budgetRes] = await Promise.all([
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageByProviderResponse>(API_ENDPOINTS.usageProviders),
      fetchRawBudget(),
    ]);

    const s = summaryRes.data;
    const totalCost = Number.parseFloat(s.cost_summary.total_cost_usd) || 0;
    const inputCost = Number.parseFloat(s.cost_summary.input_cost_usd) || 0;
    const outputCost = Number.parseFloat(s.cost_summary.output_cost_usd) || 0;
    const series = buildHourlySeries(usageRes.data.records);
    const { byModel, byProvider } = buildModelAndProvider(providersRes.data);
    const gb = budgetRes.global_budget;

    return {
      data: {
        currency: 'USD',
        totals: {
          totalExpenditure: totalCost,
          dailyExpenditure: totalCost,
          monthlyExpenditure: totalCost,
          projectedMonthlyExpenditure: totalCost,
          monthlyBudget: 0,
          budgetUtilizationPercent: gb.utilization_pct,
          costPerThousandTokens: s.total_tokens ? Number(((totalCost / s.total_tokens) * 1000).toFixed(6)) : 0,
        },
        pricingNote: s.cost_summary.is_simulated
          ? 'Backend-reported SIMULATED USD cost (mock provider active — not real billing). Budget limit is tracked in tokens on /budget.'
          : 'Authoritative backend-reported cost summary. Budget limit is tracked in tokens on /budget.',
        series,
        byProvider,
        byModel,
        breakdown: totalCost > 0
          ? [
              { category: 'Prompt Input Cost', amount: inputCost, sharePercent: Number(((inputCost / totalCost) * 100).toFixed(1)) },
              { category: 'Completion Output Cost', amount: outputCost, sharePercent: Number(((outputCost / totalCost) * 100).toFixed(1)) },
            ]
          : [],
      },
      meta: {
        source: s.cost_summary.is_simulated ? 'mock' : 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
      },
    };
  },

  async getMonitoringRequests(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<MonitoringRequestsResponse>> {
    if (useMock) return mockDelay(() => getMockMonitoringRequests(range));

    const [usageRes, summaryRes] = await Promise.all([
      apiClient.get<BackendUsageListResponse>(API_ENDPOINTS.usage, { params: { page: 1, page_size: 200 } }),
      apiClient.get<BackendUsageSummaryResponse>(API_ENDPOINTS.usageSummary),
    ]);
    const logs = usageRes.data.records.map(toRequestLog);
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
    // Shared backend does not yet expose a GET /api/v1/loops HTTP endpoint.
    return {
      data: {
        totals: {
          totalDetected: 0,
          activeAlerts: 0,
          confirmedLoops: 0,
          suspectedPatterns: 0,
          resolvedCount: 0,
          totalWastedTokens: 0,
          totalWastedCost: 0,
        },
        frequencySeries: [],
        events: [],
      },
      meta: {
        source: 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: 'Data unavailable – Loop Detection HTTP read API is pending on backend.',
      },
    };
  },

  async getAlerts(range: TimeRange, useMock: boolean): Promise<ApiEnvelope<AlertsResponse>> {
    if (useMock) return mockDelay(() => getMockAlerts(range));
    // Shared backend does not yet expose a GET /api/v1/alerts HTTP endpoint.
    return {
      data: {
        totals: { total: 0, unread: 0, critical: 0, high: 0, medium: 0, low: 0 },
        alerts: [],
      },
      meta: {
        source: 'live',
        generatedAt: new Date().toISOString(),
        timeRange: range,
        note: 'Data unavailable – System Alerts HTTP API is pending on backend.',
      },
    };
  },

  async updateLoopStatus(_loopId: string, _status: 'active' | 'investigating' | 'resolved', _useMock: boolean): Promise<{ synced: boolean }> {
    return { synced: false };
  },

  async updateAlertFlags(_alertId: string, _patch: { read?: boolean; acknowledged?: boolean }, _useMock: boolean): Promise<{ synced: boolean }> {
    return { synced: false };
  },
};
