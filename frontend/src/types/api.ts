export type TimeRange = '24h' | '7d' | '30d' | '90d';

export type DataSourceMode = 'mock' | 'live';

export type ConnectionState = 'connected' | 'disconnected' | 'degraded' | 'mock';

export type HealthStatus = 'healthy' | 'degraded' | 'critical';

export type RequestStatus = 'success' | 'failed' | 'pending' | 'rate_limited';

export type LoopClassification = 'confirmed_loop' | 'suspected_pattern';

export type AlertSeverity = 'critical' | 'high' | 'medium' | 'low';

export type LoopStatus = 'active' | 'investigating' | 'resolved';

export interface ApiEnvelope<T> {
  data: T;
  meta: {
    source: DataSourceMode;
    generatedAt: string;
    timeRange: TimeRange;
    note?: string;
  };
}

export interface KpiDelta {
  value: number;
  trend: 'up' | 'down' | 'neutral';
  label: string;
}

export interface SystemServiceStatus {
  name: string;
  status: HealthStatus;
  latencyMs: number;
  uptimePercent: number;
}

export interface SystemHealth {
  overall: HealthStatus;
  uptimePercent: number;
  avgLatencyMs: number;
  errorRatePercent: number;
  activeProviders: number;
  services: SystemServiceStatus[];
}

export interface TimeSeriesPoint {
  timestamp: string;
  label: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  requests: number;
  failedRequests: number;
  cost: number;
  avgLatencyMs: number;
}

export interface ModelUsageMetric {
  model: string;
  provider: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  requests: number;
  cost: number;
  avgLatencyMs: number;
  errorRatePercent: number;
  sharePercent: number;
}

export interface ProviderUsageMetric {
  provider: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  requests: number;
  cost: number;
  avgLatencyMs: number;
  status: HealthStatus;
  sharePercent: number;
}

export interface ApiRequestLog {
  id: string;
  timestamp: string;
  endpoint: string;
  method: 'POST' | 'GET';
  provider: string;
  model: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  latencyMs: number;
  status: RequestStatus;
  httpStatus: number;
  cost: number;
  clientApp: string;
  traceId: string;
  errorMessage?: string;
}

export interface LoopDetectionEvent {
  id: string;
  detectedAt: string;
  lastSeenAt: string;
  classification: LoopClassification;
  severity: AlertSeverity;
  status: LoopStatus;
  provider: string;
  model: string;
  endpoint: string;
  clientApp: string;
  signature: string;
  repeatCount: number;
  windowSeconds: number;
  estimatedWastedTokens: number;
  estimatedWastedCost: number;
  confidencePercent: number;
  summary: string;
}

export interface SystemAlert {
  id: string;
  timestamp: string;
  severity: AlertSeverity;
  category: 'tokens' | 'cost' | 'loop' | 'latency' | 'provider' | 'system';
  title: string;
  description: string;
  source: string;
  read: boolean;
  acknowledged: boolean;
  metricValue?: string;
  threshold?: string;
}

/* GET /api/dashboard/summary */
export interface DashboardSummaryResponse {
  kpis: {
    totalTokens: number;
    totalTokensDelta: KpiDelta;
    totalRequests: number;
    totalRequestsDelta: KpiDelta;
    totalExpenditure: number;
    totalExpenditureDelta: KpiDelta;
    currency: string;
    detectedLoops: number;
    confirmedLoops: number;
    suspectedPatterns: number;
    detectedLoopsDelta: KpiDelta;
  };
  tokenSeries: TimeSeriesPoint[];
  costDistribution: Array<{
    name: string;
    value: number;
    color: string;
  }>;
  recentRequests: ApiRequestLog[];
  recentAlerts: SystemAlert[];
  systemHealth: SystemHealth;
}

/* GET /api/analytics/tokens */
export interface TokenAnalyticsResponse {
  totals: {
    inputTokens: number;
    outputTokens: number;
    totalTokens: number;
    inputRatioPercent: number;
    outputRatioPercent: number;
    peakTokensPerInterval: number;
    peakLabel: string;
    avgTokensPerRequest: number;
  };
  series: TimeSeriesPoint[];
  byModel: ModelUsageMetric[];
  byProvider: ProviderUsageMetric[];
}

/* GET /api/analytics/costs */
export interface CostAnalyticsResponse {
  currency: string;
  totals: {
    totalExpenditure: number;
    dailyExpenditure: number;
    monthlyExpenditure: number;
    projectedMonthlyExpenditure: number;
    monthlyBudget: number;
    budgetUtilizationPercent: number;
    costPerThousandTokens: number;
  };
  pricingNote: string;
  series: TimeSeriesPoint[];
  byProvider: ProviderUsageMetric[];
  byModel: ModelUsageMetric[];
  breakdown: Array<{
    category: string;
    amount: number;
    sharePercent: number;
  }>;
}

/* GET /api/monitoring/requests */
export interface MonitoringRequestsResponse {
  totals: {
    total: number;
    successful: number;
    failed: number;
    pending: number;
    rateLimited: number;
    avgLatencyMs: number;
    p95LatencyMs: number;
    successRatePercent: number;
  };
  latencySeries: TimeSeriesPoint[];
  providers: string[];
  models: string[];
  requests: ApiRequestLog[];
}

/* GET /api/loops */
export interface LoopsResponse {
  totals: {
    totalDetected: number;
    activeAlerts: number;
    confirmedLoops: number;
    suspectedPatterns: number;
    resolvedCount: number;
    totalWastedTokens: number;
    totalWastedCost: number;
  };
  frequencySeries: Array<{
    label: string;
    confirmed: number;
    suspected: number;
  }>;
  events: LoopDetectionEvent[];
}

/* GET /api/alerts */
export interface AlertsResponse {
  totals: {
    total: number;
    unread: number;
    critical: number;
    high: number;
    medium: number;
    low: number;
  };
  alerts: SystemAlert[];
}

export interface UserPreferences {
  displayName: string;
  email: string;
  organization: string;
  role: string;
  accentTheme: 'neon-blue' | 'dual' | 'neon-rose';
  density: 'comfortable' | 'compact';
  autoRefreshSeconds: 0 | 15 | 30 | 60;
  defaultTimeRange: TimeRange;
  showDemoBanner: boolean;
  notifyCriticalAlerts: boolean;
  notifyLoopDetection: boolean;
  notifyBudgetThreshold: boolean;
  budgetAlertPercent: number;
  notifyEmailDigest: boolean;
  useMockDataOverride: boolean | null;
  apiBaseUrlOverride?: string;
}

export interface TelemetrySocketEvent {
  type: 'metrics:tick' | 'alert:new' | 'loop:detected' | 'request:completed';
  timestamp: string;
  payload: unknown;
}

/* Additive types for live backend GET /health & POST /v1/chat/completions */
export interface BackendHealthDetails {
  reachable: boolean;
  endpointUsed: '/health' | '/api/health';
  latencyMs: number;
  httpStatus?: number;
  status?: 'healthy' | 'degraded' | string;
  service?: string;
  version?: string;
  environment?: string;
  storageMode?: string;
  dataSource?: DataSourceMode | string;
  storageStatus?: string;
  authEnabled?: boolean;
  devKeyConfigured?: boolean;
  providers?: Record<string, boolean | string>;
  timestamp?: string;
  errorType?: 'timeout' | 'network' | 'http' | 'unknown';
  message: string;
  checkedAt: string;
}

export interface ChatGatewayMessage {
  role: 'system' | 'user' | 'assistant' | 'tool';
  content: string;
}

export interface ChatGatewayRequest {
  model: string;
  messages: ChatGatewayMessage[];
  temperature?: number;
  max_tokens?: number;
  provider?: string;
  language?: string;
}

export interface GatewayMeteringMeta {
  requestId: string;
  traceId: string;
  provider: string;
  model: string;
  language?: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  costUsd: number;
  currency: string;
  pricingVersion: string;
  latencyMs: number;
  signature: string;
  loopDetected: boolean;
  storageSource: DataSourceMode;
}

export interface ChatGatewayResponse {
  replyText: string;
  raw: Record<string, unknown>;
  tokenfuse?: GatewayMeteringMeta;
  httpStatus: number;
  clientLatencyMs: number;
  endpointUsed: string;
}

/* Additive types for Before vs After Comparison (pending dedicated backend API) */
export interface ComparisonMetrics {
  tokens: number | null;
  costUsd: number | null;
  latencyMs: number | null;
  successRatePercent: number | null;
  loopEvents: number | null;
  preventedLoopEvents: number | null;
}

export interface ComparisonScenario {
  id: string;
  name: string;
  workloadDescription: string;
  measurementPeriod: string;
  testConditions: string;
  sourceLabel: string;
  isDemo: boolean;
  before: ComparisonMetrics;
  after: ComparisonMetrics;
}

/* Additive types for Runtime Protection (pending dedicated backend API) */
export type ProtectionState = 'active' | 'inactive' | 'warning' | 'unavailable';

export type PreventionAction = 'blocked' | 'throttled' | 'alert_only' | 'monitoring';

export interface ProtectionPolicy {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  threshold: string;
  action: PreventionAction;
  scope: string;
  triggeredCount: number;
}

export interface ProtectionEvent {
  id: string;
  timestamp: string;
  agent: string;
  provider: string;
  model: string;
  policyName: string;
  reason: string;
  action: PreventionAction;
  severity: AlertSeverity;
  tokensSavedEstimate: number | null;
  costSavedEstimate: number | null;
  summary: string;
}

export interface ProtectionSnapshot {
  status: ProtectionState;
  backendVerified: boolean;
  statusNote: string;
  policies: ProtectionPolicy[];
  events: ProtectionEvent[];
}
