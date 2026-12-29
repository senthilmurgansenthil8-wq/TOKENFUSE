import type {
  AlertsResponse,
  ApiEnvelope,
  ApiRequestLog,
  CostAnalyticsResponse,
  DashboardSummaryResponse,
  LoopDetectionEvent,
  LoopsResponse,
  ModelUsageMetric,
  MonitoringRequestsResponse,
  ProviderUsageMetric,
  SystemAlert,
  TimeRange,
  TimeSeriesPoint,
  TokenAnalyticsResponse,
} from '@/types/api';

/*
 * IMPORTANT:
 * Clearly labelled DEMO / MOCK DATA used only while the backend is under development.
 * Financial cost figures below are illustrative backend-payload samples — NOT live pricing rates.
 */

const RANGE_SCALE: Record<TimeRange, { points: number; mult: number; labelMode: 'hour' | 'day' | 'week' }> = {
  '24h': { points: 12, mult: 1, labelMode: 'hour' },
  '7d': { points: 7, mult: 6.4, labelMode: 'day' },
  '30d': { points: 10, mult: 24.5, labelMode: 'day' },
  '90d': { points: 12, mult: 68.2, labelMode: 'week' },
};

function seededWave(index: number, seed: number): number {
  const x = Math.sin(index * 1.15 + seed * 0.7) * 0.28 + Math.cos(index * 0.65 + seed) * 0.14;
  return 1 + x;
}

function buildTimeSeries(range: TimeRange): TimeSeriesPoint[] {
  const cfg = RANGE_SCALE[range];
  const now = new Date();
  const baseInput = 48_000 * (cfg.mult / cfg.points) * 1.5;
  const baseOutput = 22_000 * (cfg.mult / cfg.points) * 1.5;
  const baseRequests = 820 * (cfg.mult / cfg.points) * 1.5;
  const baseCost = 14.5 * (cfg.mult / cfg.points) * 1.5;

  return Array.from({ length: cfg.points }).map((_, idx) => {
    const wave = seededWave(idx, range.length + 3);
    const spike = idx === Math.floor(cfg.points * 0.68) ? 1.42 : 1;
    const inputTokens = Math.round(baseInput * wave * spike);
    const outputTokens = Math.round(baseOutput * (wave * 0.92 + 0.08) * spike);
    const requests = Math.round(baseRequests * wave * (spike * 0.95));
    const failedRequests = Math.max(1, Math.round(requests * (0.018 + (idx % 3) * 0.004)));
    const cost = Number((baseCost * wave * spike).toFixed(2));
    const avgLatencyMs = Math.round(410 + Math.sin(idx * 0.9) * 85 + (spike > 1 ? 160 : 0));

    const ts = new Date(now);
    let label = '';
    if (cfg.labelMode === 'hour') {
      ts.setHours(now.getHours() - (cfg.points - 1 - idx) * 2);
      label = `${String(ts.getHours()).padStart(2, '0')}:00`;
    } else if (cfg.labelMode === 'day') {
      const stepDays = range === '30d' ? 3 : 1;
      ts.setDate(now.getDate() - (cfg.points - 1 - idx) * stepDays);
      label = ts.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    } else {
      ts.setDate(now.getDate() - (cfg.points - 1 - idx) * 7);
      label = ts.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    }

    return {
      timestamp: ts.toISOString(),
      label,
      inputTokens,
      outputTokens,
      totalTokens: inputTokens + outputTokens,
      requests,
      failedRequests,
      cost,
      avgLatencyMs,
    };
  });
}

function buildModels(range: TimeRange): ModelUsageMetric[] {
  const m = RANGE_SCALE[range].mult;
  const raw = [
    { model: 'gpt-4o', provider: 'OpenAI', inTok: 185_000, outTok: 92_000, req: 3_120, cost: 64.2, lat: 485, err: 1.4 },
    { model: 'claude-3.7-sonnet', provider: 'Anthropic', inTok: 152_000, outTok: 78_000, req: 2_480, cost: 52.8, lat: 530, err: 1.1 },
    { model: 'gemini-2.5-pro', provider: 'Google', inTok: 128_000, outTok: 64_000, req: 2_190, cost: 31.5, lat: 392, err: 0.9 },
    { model: 'gpt-4o-mini', provider: 'OpenAI', inTok: 98_000, outTok: 51_000, req: 4_850, cost: 9.6, lat: 245, err: 0.6 },
    { model: 'llama-3.3-70b', provider: 'Groq', inTok: 76_000, outTok: 34_000, req: 1_940, cost: 6.4, lat: 182, err: 2.3 },
    { model: 'mistral-large', provider: 'Mistral', inTok: 44_000, outTok: 19_000, req: 860, cost: 8.9, lat: 440, err: 1.7 },
  ];

  const scaled = raw.map((item) => {
    const inputTokens = Math.round(item.inTok * m);
    const outputTokens = Math.round(item.outTok * m);
    return {
      model: item.model,
      provider: item.provider,
      inputTokens,
      outputTokens,
      totalTokens: inputTokens + outputTokens,
      requests: Math.round(item.req * m),
      cost: Number((item.cost * m).toFixed(2)),
      avgLatencyMs: item.lat,
      errorRatePercent: item.err,
      sharePercent: 0,
    };
  });

  const totalTokens = scaled.reduce((sum, item) => sum + item.totalTokens, 0);
  return scaled.map((item) => ({
    ...item,
    sharePercent: Number(((item.totalTokens / totalTokens) * 100).toFixed(1)),
  }));
}

function buildProviders(models: ModelUsageMetric[]): ProviderUsageMetric[] {
  const byName = new Map<string, ProviderUsageMetric>();
  for (const model of models) {
    const existing = byName.get(model.provider);
    if (!existing) {
      byName.set(model.provider, {
        provider: model.provider,
        inputTokens: model.inputTokens,
        outputTokens: model.outputTokens,
        totalTokens: model.totalTokens,
        requests: model.requests,
        cost: model.cost,
        avgLatencyMs: model.avgLatencyMs,
        status: model.provider === 'Groq' ? 'degraded' : 'healthy',
        sharePercent: 0,
      });
    } else {
      existing.inputTokens += model.inputTokens;
      existing.outputTokens += model.outputTokens;
      existing.totalTokens += model.totalTokens;
      existing.requests += model.requests;
      existing.cost = Number((existing.cost + model.cost).toFixed(2));
      existing.avgLatencyMs = Math.round((existing.avgLatencyMs + model.avgLatencyMs) / 2);
    }
  }
  const list = Array.from(byName.values()).sort((a, b) => b.totalTokens - a.totalTokens);
  const totalTokens = list.reduce((sum, p) => sum + p.totalTokens, 0);
  return list.map((p) => ({
    ...p,
    sharePercent: Number(((p.totalTokens / totalTokens) * 100).toFixed(1)),
  }));
}

function minutesAgo(min: number): string {
  return new Date(Date.now() - min * 60_000).toISOString();
}

export const MOCK_REQUEST_LOGS: ApiRequestLog[] = [
  { id: 'req_9041', timestamp: minutesAgo(1), endpoint: '/v1/chat/completions', method: 'POST', provider: 'OpenAI', model: 'gpt-4o', inputTokens: 1840, outputTokens: 612, totalTokens: 2452, latencyMs: 492, status: 'success', httpStatus: 200, cost: 0.0182, clientApp: 'support-agent-prod', traceId: 'tr_a92c1f' },
  { id: 'req_9040', timestamp: minutesAgo(2), endpoint: '/v1/messages', method: 'POST', provider: 'Anthropic', model: 'claude-3.7-sonnet', inputTokens: 3210, outputTokens: 1104, totalTokens: 4314, latencyMs: 612, status: 'success', httpStatus: 200, cost: 0.0264, clientApp: 'code-reviewer', traceId: 'tr_b41d8e' },
  { id: 'req_9039', timestamp: minutesAgo(4), endpoint: '/v1/chat/completions', method: 'POST', provider: 'Groq', model: 'llama-3.3-70b', inputTokens: 2940, outputTokens: 0, totalTokens: 2940, latencyMs: 1840, status: 'failed', httpStatus: 503, cost: 0.0, clientApp: 'doc-indexer', traceId: 'tr_c77f02', errorMessage: 'Upstream provider timeout after 1.8s' },
  { id: 'req_9038', timestamp: minutesAgo(5), endpoint: '/v1/models/gemini:generate', method: 'POST', provider: 'Google', model: 'gemini-2.5-pro', inputTokens: 4120, outputTokens: 980, totalTokens: 5100, latencyMs: 368, status: 'success', httpStatus: 200, cost: 0.0149, clientApp: 'research-copilot', traceId: 'tr_d12a94' },
  { id: 'req_9037', timestamp: minutesAgo(7), endpoint: '/v1/chat/completions', method: 'POST', provider: 'OpenAI', model: 'gpt-4o-mini', inputTokens: 640, outputTokens: 210, totalTokens: 850, latencyMs: 0, status: 'pending', httpStatus: 0, cost: 0.0, clientApp: 'ticket-classifier', traceId: 'tr_e88b17' },
  { id: 'req_9036', timestamp: minutesAgo(9), endpoint: '/v1/chat/completions', method: 'POST', provider: 'OpenAI', model: 'gpt-4o', inputTokens: 1920, outputTokens: 430, totalTokens: 2350, latencyMs: 142, status: 'rate_limited', httpStatus: 429, cost: 0.0, clientApp: 'billing-retry-worker', traceId: 'tr_f09c31', errorMessage: 'RPM quota exceeded — retry-after: 12s' },
  { id: 'req_9035', timestamp: minutesAgo(12), endpoint: '/v1/chat/completions', method: 'POST', provider: 'Mistral', model: 'mistral-large', inputTokens: 1540, outputTokens: 520, totalTokens: 2060, latencyMs: 428, status: 'success', httpStatus: 200, cost: 0.0091, clientApp: 'legal-summarizer', traceId: 'tr_g32e50' },
  { id: 'req_9034', timestamp: minutesAgo(15), endpoint: '/v1/messages', method: 'POST', provider: 'Anthropic', model: 'claude-3.7-sonnet', inputTokens: 2890, outputTokens: 874, totalTokens: 3764, latencyMs: 545, status: 'success', httpStatus: 200, cost: 0.0221, clientApp: 'code-reviewer', traceId: 'tr_h51f66' },
  { id: 'req_9033', timestamp: minutesAgo(19), endpoint: '/v1/models/gemini:generate', method: 'POST', provider: 'Google', model: 'gemini-2.5-pro', inputTokens: 5400, outputTokens: 1450, totalTokens: 6850, latencyMs: 418, status: 'success', httpStatus: 200, cost: 0.0198, clientApp: 'research-copilot', traceId: 'tr_j73a11' },
  { id: 'req_9032', timestamp: minutesAgo(23), endpoint: '/v1/chat/completions', method: 'POST', provider: 'OpenAI', model: 'gpt-4o-mini', inputTokens: 780, outputTokens: 295, totalTokens: 1075, latencyMs: 226, status: 'success', httpStatus: 200, cost: 0.0014, clientApp: 'ticket-classifier', traceId: 'tr_k84b29' },
  { id: 'req_9031', timestamp: minutesAgo(29), endpoint: '/v1/chat/completions', method: 'POST', provider: 'OpenAI', model: 'gpt-4o', inputTokens: 4200, outputTokens: 1210, totalTokens: 5410, latencyMs: 590, status: 'success', httpStatus: 200, cost: 0.0365, clientApp: 'billing-retry-worker', traceId: 'tr_l95c48' },
  { id: 'req_9030', timestamp: minutesAgo(34), endpoint: '/v1/chat/completions', method: 'POST', provider: 'Groq', model: 'llama-3.3-70b', inputTokens: 1250, outputTokens: 480, totalTokens: 1730, latencyMs: 174, status: 'success', httpStatus: 200, cost: 0.0019, clientApp: 'doc-indexer', traceId: 'tr_m12d77' },
];

export const MOCK_LOOP_EVENTS: LoopDetectionEvent[] = [
  {
    id: 'loop_301',
    detectedAt: minutesAgo(14),
    lastSeenAt: minutesAgo(2),
    classification: 'confirmed_loop',
    severity: 'critical',
    status: 'active',
    provider: 'OpenAI',
    model: 'gpt-4o',
    endpoint: '/v1/chat/completions',
    clientApp: 'billing-retry-worker',
    signature: 'sha256:9f82c1…4d1a',
    repeatCount: 47,
    windowSeconds: 180,
    estimatedWastedTokens: 112_400,
    estimatedWastedCost: 0.94,
    confidencePercent: 98,
    summary: 'Identical prompt + tool-error payload re-issued 47 times in 3 minutes with zero state mutation.',
  },
  {
    id: 'loop_300',
    detectedAt: minutesAgo(52),
    lastSeenAt: minutesAgo(18),
    classification: 'confirmed_loop',
    severity: 'high',
    status: 'investigating',
    provider: 'Anthropic',
    model: 'claude-3.7-sonnet',
    endpoint: '/v1/messages',
    clientApp: 'code-reviewer',
    signature: 'sha256:2c44a8…e019',
    repeatCount: 23,
    windowSeconds: 240,
    estimatedWastedTokens: 84_600,
    estimatedWastedCost: 0.72,
    confidencePercent: 94,
    summary: 'Agent recursion cycle alternating between patch validation and diff regeneration on PR #184.',
  },
  {
    id: 'loop_299',
    detectedAt: minutesAgo(95),
    lastSeenAt: minutesAgo(41),
    classification: 'suspected_pattern',
    severity: 'medium',
    status: 'active',
    provider: 'Google',
    model: 'gemini-2.5-pro',
    endpoint: '/v1/models/gemini:generate',
    clientApp: 'research-copilot',
    signature: 'sha256:7b10d3…c622',
    repeatCount: 11,
    windowSeconds: 300,
    estimatedWastedTokens: 32_100,
    estimatedWastedCost: 0.19,
    confidencePercent: 68,
    summary: 'Repeated near-identical embeddings query detected. Could be legitimate user pagination or uncached retry.',
  },
  {
    id: 'loop_298',
    detectedAt: minutesAgo(210),
    lastSeenAt: minutesAgo(190),
    classification: 'suspected_pattern',
    severity: 'low',
    status: 'resolved',
    provider: 'Groq',
    model: 'llama-3.3-70b',
    endpoint: '/v1/chat/completions',
    clientApp: 'doc-indexer',
    signature: 'sha256:4a99e7…88f1',
    repeatCount: 8,
    windowSeconds: 120,
    estimatedWastedTokens: 14_800,
    estimatedWastedCost: 0.04,
    confidencePercent: 61,
    summary: 'Short retry burst following transient 503 response. Automatically subsided after exponential backoff.',
  },
  {
    id: 'loop_297',
    detectedAt: minutesAgo(360),
    lastSeenAt: minutesAgo(330),
    classification: 'confirmed_loop',
    severity: 'high',
    status: 'resolved',
    provider: 'OpenAI',
    model: 'gpt-4o-mini',
    endpoint: '/v1/chat/completions',
    clientApp: 'ticket-classifier',
    signature: 'sha256:1d77b2…0a44',
    repeatCount: 64,
    windowSeconds: 150,
    estimatedWastedTokens: 54_400,
    estimatedWastedCost: 0.16,
    confidencePercent: 96,
    summary: 'Webhook retry loop triggered by malformed JSON response parser; circuit breaker halted further calls.',
  },
];

export const MOCK_ALERTS: SystemAlert[] = [
  {
    id: 'alt_701',
    timestamp: minutesAgo(3),
    severity: 'critical',
    category: 'loop',
    title: 'Confirmed API Loop on billing-retry-worker',
    description: '47 identical requests sent to OpenAI gpt-4o within 180 seconds. Recommend enabling circuit breaker or inspecting retry handler.',
    source: 'loop-detector',
    read: false,
    acknowledged: false,
    metricValue: '47 repeats',
    threshold: '15 repeats / 3m',
  },
  {
    id: 'alt_700',
    timestamp: minutesAgo(16),
    severity: 'high',
    category: 'latency',
    title: 'Groq Endpoint Latency Elevated',
    description: 'P95 response time for llama-3.3-70b spiked above threshold alongside intermittent HTTP 503 errors.',
    source: 'provider-probe',
    read: false,
    acknowledged: false,
    metricValue: '1,840 ms',
    threshold: '1,000 ms',
  },
  {
    id: 'alt_699',
    timestamp: minutesAgo(38),
    severity: 'high',
    category: 'cost',
    title: 'Monthly Budget Utilization Reached 78%',
    description: 'Backend-reported expenditure for the current billing cycle has crossed the 75% warning threshold.',
    source: 'cost-guard',
    read: false,
    acknowledged: false,
    metricValue: '78.4%',
    threshold: '75.0%',
  },
  {
    id: 'alt_698',
    timestamp: minutesAgo(62),
    severity: 'medium',
    category: 'tokens',
    title: 'Token Consumption Spike Detected',
    description: 'Hourly token throughput rose 42% above the 7-day rolling baseline, primarily driven by research-copilot.',
    source: 'token-meter',
    read: true,
    acknowledged: false,
    metricValue: '+42.0%',
    threshold: '+30.0%',
  },
  {
    id: 'alt_697',
    timestamp: minutesAgo(110),
    severity: 'medium',
    category: 'loop',
    title: 'Suspected Repeated-Request Pattern',
    description: 'research-copilot sent 11 near-identical requests to gemini-2.5-pro. Flagged as suspected (not confirmed) pending cache review.',
    source: 'loop-detector',
    read: true,
    acknowledged: true,
    metricValue: '11 repeats',
    threshold: '10 repeats / 5m',
  },
  {
    id: 'alt_696',
    timestamp: minutesAgo(195),
    severity: 'low',
    category: 'provider',
    title: 'OpenAI Rate-Limit Retry Observed',
    description: 'Single HTTP 429 response recorded on gpt-4o; exponential backoff succeeded on subsequent attempt.',
    source: 'gateway-proxy',
    read: true,
    acknowledged: true,
    metricValue: '1 event',
    threshold: '5 events / hr',
  },
  {
    id: 'alt_695',
    timestamp: minutesAgo(310),
    severity: 'low',
    category: 'system',
    title: 'Telemetry Snapshot Exported',
    description: 'Scheduled demo telemetry archive generated for QA review. No anomalies recorded.',
    source: 'scheduler',
    read: true,
    acknowledged: true,
  },
];

function wrap<T>(data: T, range: TimeRange): ApiEnvelope<T> {
  return {
    data,
    meta: {
      source: 'mock',
      generatedAt: new Date().toISOString(),
      timeRange: range,
      note: 'Demo telemetry generated locally because the backend is under development.',
    },
  };
}

export function getMockSummary(range: TimeRange): ApiEnvelope<DashboardSummaryResponse> {
  const series = buildTimeSeries(range);
  const models = buildModels(range);
  const providers = buildProviders(models);

  const totalTokens = series.reduce((s, p) => s + p.totalTokens, 0);
  const totalRequests = series.reduce((s, p) => s + p.requests, 0);
  const totalExpenditure = Number(series.reduce((s, p) => s + p.cost, 0).toFixed(2));
  const palette = ['#00A3FE', '#00A3FE', '#22C55E', '#F59E0B', '#6366F1'];

  return wrap(
    {
      kpis: {
        totalTokens,
        totalTokensDelta: { value: 14.8, trend: 'up', label: `vs previous ${range}` },
        totalRequests,
        totalRequestsDelta: { value: 9.2, trend: 'up', label: `vs previous ${range}` },
        totalExpenditure,
        totalExpenditureDelta: { value: 6.4, trend: 'up', label: `vs previous ${range}` },
        currency: 'USD',
        detectedLoops: MOCK_LOOP_EVENTS.length,
        confirmedLoops: MOCK_LOOP_EVENTS.filter((e) => e.classification === 'confirmed_loop').length,
        suspectedPatterns: MOCK_LOOP_EVENTS.filter((e) => e.classification === 'suspected_pattern').length,
        detectedLoopsDelta: { value: -12.5, trend: 'down', label: 'fewer vs prior window' },
      },
      tokenSeries: series,
      costDistribution: providers.map((p, i) => ({
        name: p.provider,
        value: p.cost,
        color: palette[i % palette.length],
      })),
      recentRequests: MOCK_REQUEST_LOGS.slice(0, 6),
      recentAlerts: MOCK_ALERTS.slice(0, 5),
      systemHealth: {
        overall: 'degraded',
        uptimePercent: 99.62,
        avgLatencyMs: 418,
        errorRatePercent: 1.48,
        activeProviders: providers.length,
        services: [
          { name: 'Ingestion Gateway', status: 'healthy', latencyMs: 38, uptimePercent: 99.98 },
          { name: 'Token Metering Engine', status: 'healthy', latencyMs: 64, uptimePercent: 99.95 },
          { name: 'Loop Detection Worker', status: 'healthy', latencyMs: 112, uptimePercent: 99.91 },
          { name: 'Groq Provider Upstream', status: 'degraded', latencyMs: 842, uptimePercent: 97.8 },
        ],
      },
    },
    range,
  );
}

export function getMockTokenAnalytics(range: TimeRange): ApiEnvelope<TokenAnalyticsResponse> {
  const series = buildTimeSeries(range);
  const byModel = buildModels(range);
  const byProvider = buildProviders(byModel);

  const inputTokens = series.reduce((s, p) => s + p.inputTokens, 0);
  const outputTokens = series.reduce((s, p) => s + p.outputTokens, 0);
  const totalTokens = inputTokens + outputTokens;
  const totalRequests = series.reduce((s, p) => s + p.requests, 0);
  const peak = series.reduce((best, p) => (p.totalTokens > best.totalTokens ? p : best), series[0]);

  return wrap(
    {
      totals: {
        inputTokens,
        outputTokens,
        totalTokens,
        inputRatioPercent: Number(((inputTokens / Math.max(1, totalTokens)) * 100).toFixed(1)),
        outputRatioPercent: Number(((outputTokens / Math.max(1, totalTokens)) * 100).toFixed(1)),
        peakTokensPerInterval: peak.totalTokens,
        peakLabel: peak.label,
        avgTokensPerRequest: Math.round(totalTokens / Math.max(1, totalRequests)),
      },
      series,
      byModel,
      byProvider,
    },
    range,
  );
}

export function getMockCostAnalytics(range: TimeRange): ApiEnvelope<CostAnalyticsResponse> {
  const series = buildTimeSeries(range);
  const byModel = buildModels(range);
  const byProvider = buildProviders(byModel);

  const totalExpenditure = Number(series.reduce((s, p) => s + p.cost, 0).toFixed(2));
  const totalTokens = series.reduce((s, p) => s + p.totalTokens, 0);
  const daysInRange = range === '24h' ? 1 : range === '7d' ? 7 : range === '30d' ? 30 : 90;
  const dailyExpenditure = Number((totalExpenditure / daysInRange).toFixed(2));
  const monthlyExpenditure = Number((dailyExpenditure * 30).toFixed(2));
  const monthlyBudget = 5_000;
  const budgetUtilizationPercent = Number(Math.min(100, (monthlyExpenditure / monthlyBudget) * 100).toFixed(1));

  return wrap(
    {
      currency: 'USD',
      totals: {
        totalExpenditure,
        dailyExpenditure,
        monthlyExpenditure,
        projectedMonthlyExpenditure: Number((monthlyExpenditure * 1.09).toFixed(2)),
        monthlyBudget,
        budgetUtilizationPercent,
        costPerThousandTokens: Number(((totalExpenditure / Math.max(1, totalTokens)) * 1000).toFixed(4)),
      },
      pricingNote: 'Illustrative demo cost totals simulating backend-provided billing payloads. No client-side provider pricing table is used.',
      series,
      byProvider,
      byModel,
      breakdown: [
        { category: 'Completion / Chat Inference', amount: Number((totalExpenditure * 0.72).toFixed(2)), sharePercent: 72 },
        { category: 'Long-Context Input Tokens', amount: Number((totalExpenditure * 0.19).toFixed(2)), sharePercent: 19 },
        { category: 'Retry & Loop Overhead', amount: Number((totalExpenditure * 0.06).toFixed(2)), sharePercent: 6 },
        { category: 'Embeddings & Tool Calls', amount: Number((totalExpenditure * 0.03).toFixed(2)), sharePercent: 3 },
      ],
    },
    range,
  );
}

export function getMockMonitoringRequests(range: TimeRange): ApiEnvelope<MonitoringRequestsResponse> {
  const series = buildTimeSeries(range);
  const successful = MOCK_REQUEST_LOGS.filter((r) => r.status === 'success').length;
  const failed = MOCK_REQUEST_LOGS.filter((r) => r.status === 'failed').length;
  const pending = MOCK_REQUEST_LOGS.filter((r) => r.status === 'pending').length;
  const rateLimited = MOCK_REQUEST_LOGS.filter((r) => r.status === 'rate_limited').length;
  const latencies = MOCK_REQUEST_LOGS.filter((r) => r.latencyMs > 0).map((r) => r.latencyMs).sort((a, b) => a - b);
  const avgLatencyMs = Math.round(latencies.reduce((s, v) => s + v, 0) / Math.max(1, latencies.length));
  const p95LatencyMs = latencies[Math.min(latencies.length - 1, Math.floor(latencies.length * 0.95))] ?? 0;

  return wrap(
    {
      totals: {
        total: MOCK_REQUEST_LOGS.length,
        successful,
        failed,
        pending,
        rateLimited,
        avgLatencyMs,
        p95LatencyMs,
        successRatePercent: Number(((successful / Math.max(1, MOCK_REQUEST_LOGS.length)) * 100).toFixed(1)),
      },
      latencySeries: series,
      providers: Array.from(new Set(MOCK_REQUEST_LOGS.map((r) => r.provider))),
      models: Array.from(new Set(MOCK_REQUEST_LOGS.map((r) => r.model))),
      requests: MOCK_REQUEST_LOGS,
    },
    range,
  );
}

export function getMockLoops(range: TimeRange): ApiEnvelope<LoopsResponse> {
  const confirmedLoops = MOCK_LOOP_EVENTS.filter((e) => e.classification === 'confirmed_loop').length;
  const suspectedPatterns = MOCK_LOOP_EVENTS.filter((e) => e.classification === 'suspected_pattern').length;
  const activeAlerts = MOCK_LOOP_EVENTS.filter((e) => e.status === 'active').length;
  const resolvedCount = MOCK_LOOP_EVENTS.filter((e) => e.status === 'resolved').length;

  return wrap(
    {
      totals: {
        totalDetected: MOCK_LOOP_EVENTS.length,
        activeAlerts,
        confirmedLoops,
        suspectedPatterns,
        resolvedCount,
        totalWastedTokens: MOCK_LOOP_EVENTS.reduce((s, e) => s + e.estimatedWastedTokens, 0),
        totalWastedCost: Number(MOCK_LOOP_EVENTS.reduce((s, e) => s + e.estimatedWastedCost, 0).toFixed(2)),
      },
      frequencySeries: [
        { label: 'Mon', confirmed: 1, suspected: 3 },
        { label: 'Tue', confirmed: 0, suspected: 2 },
        { label: 'Wed', confirmed: 2, suspected: 4 },
        { label: 'Thu', confirmed: 1, suspected: 2 },
        { label: 'Fri', confirmed: 3, suspected: 5 },
        { label: 'Sat', confirmed: 1, suspected: 1 },
        { label: 'Sun', confirmed: 2, suspected: 2 },
      ],
      events: MOCK_LOOP_EVENTS,
    },
    range,
  );
}

export function getMockAlerts(range: TimeRange): ApiEnvelope<AlertsResponse> {
  return wrap(
    {
      totals: {
        total: MOCK_ALERTS.length,
        unread: MOCK_ALERTS.filter((a) => !a.read).length,
        critical: MOCK_ALERTS.filter((a) => a.severity === 'critical').length,
        high: MOCK_ALERTS.filter((a) => a.severity === 'high').length,
        medium: MOCK_ALERTS.filter((a) => a.severity === 'medium').length,
        low: MOCK_ALERTS.filter((a) => a.severity === 'low').length,
      },
      alerts: MOCK_ALERTS,
    },
    range,
  );
}
