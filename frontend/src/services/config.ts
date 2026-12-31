export const ENV_CONFIG = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/+$/, ''),
  socketUrl: (import.meta.env.VITE_SOCKET_URL || 'http://localhost:8000').replace(/\/+$/, ''),
  enableSocket: String(import.meta.env.VITE_ENABLE_SOCKET).toLowerCase() === 'true',
  useMockDataDefault: String(import.meta.env.VITE_USE_MOCK_DATA ?? 'false').toLowerCase() === 'true',
} as const;

/**
 * Verified FastAPI routes from backend/app/main.py in the shared TOKENFUSE repository.
 */
export const API_ENDPOINTS = {
  healthRoot: '/health',
  health: '/health',
  chat: '/api/v1/chat',
  chatCompletions: '/api/v1/chat',
  models: '/api/v1/models',
  languages: '/api/v1/languages',
  languagesDetect: '/api/v1/languages/detect',
  usage: '/api/v1/usage',
  usageSummary: '/api/v1/usage/summary',
  usageProviders: '/api/v1/usage/providers',
  analyticsTokens: '/api/v1/analytics/tokens',
  analyticsCosts: '/api/v1/analytics/costs',
  analyticsPricing: '/api/v1/analytics/pricing',
  analyticsLanguages: '/api/v1/analytics/languages',
  budget: '/api/v1/budget',
  budgetConfig: '/api/v1/budget/config',
  budgetHistory: '/api/v1/budget/history',
  loops: '/api/v1/loops',
  loopsConfig: '/api/v1/loops/config',
  protection: '/api/v1/protection',
  protectionConfig: '/api/v1/protection/config',
  protectionResetBreaker: '/api/v1/protection/reset-breaker',
  alerts: '/api/v1/alerts',
  alertsMarkAllRead: '/api/v1/alerts/mark-all-read',
  comparison: '/api/v1/comparison',
  agentRuns: '/api/v1/agent/runs',
} as const;

/**
 * Notes for backend capabilities and compatibility.
 */
export const PLANNED_BACKEND_FEATURES = {
  runtimeProtection: 'Runtime Protection API live at GET /api/v1/protection & POST /api/v1/protection/config',
  comparisonBenchmark: 'Comparison API live at GET /api/v1/comparison (returns recorded optimization runs only)',
  loopsApi: 'Loop Detection API live at GET /api/v1/loops & POST /api/v1/loops/config',
  alertsApi: 'System Alerts API live at GET /api/v1/alerts',
  legacyChatAlias: 'Chat uses POST /api/v1/chat (strict ChatRequest: model, messages, max_tokens)',
} as const;
