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
  usage: '/api/v1/usage',
  usageSummary: '/api/v1/usage/summary',
  usageProviders: '/api/v1/usage/providers',
  budget: '/api/v1/budget',
} as const;

/**
 * Features whose dedicated HTTP endpoints are not yet exposed by the shared backend.
 */
export const PLANNED_BACKEND_FEATURES = {
  runtimeProtection: 'Runtime Protection HTTP API (engine exists internally; read API pending)',
  comparisonBenchmark: 'Before vs After benchmark comparison API (pending backend implementation)',
  loopsApi: 'Loop Detection HTTP history API (engine exists internally; read API pending)',
  alertsApi: 'System Alerts HTTP API (pending backend implementation)',
  legacyChatAlias: 'Chat uses POST /api/v1/chat (strict ChatRequest: model, messages, max_tokens)',
} as const;
