import axios, { AxiosError } from 'axios';
import { API_ENDPOINTS, ENV_CONFIG } from './config';
import type { BackendHealthDetails } from '@/types/api';

let sessionApiToken: string | null = null;

/**
 * Keeps an optional bearer token strictly in memory for the current tab session.
 * Never persisted to localStorage, never logged, never hardcoded.
 */
export function setSessionApiToken(token: string | null): void {
  const cleaned = token?.trim() ?? '';
  sessionApiToken = cleaned.length > 0 ? cleaned : null;
}

export function hasSessionApiToken(): boolean {
  return Boolean(sessionApiToken);
}

export function getSessionApiToken(): string | null {
  return sessionApiToken;
}

export const apiClient = axios.create({
  baseURL: ENV_CONFIG.apiBaseUrl,
  timeout: 30_000,
  headers: {
    'Content-Type': 'application/json',
    Accept: 'application/json',
  },
});

export function setApiBaseUrl(url: string): void {
  const normalized = url.trim().replace(/\/+$/, '');
  if (normalized) {
    apiClient.defaults.baseURL = normalized;
  }
}

export function getApiBaseUrl(): string {
  return (apiClient.defaults.baseURL || ENV_CONFIG.apiBaseUrl).replace(/\/+$/, '');
}

// Note: shared backend CORS allows only ["Content-Type", "Authorization"].
// Do not add custom X-* headers that would break browser CORS preflight.
apiClient.interceptors.request.use((config) => {
  if (sessionApiToken && !config.headers.get('Authorization')) {
    config.headers.set('Authorization', `Bearer ${sessionApiToken}`);
  }
  return config;
});

interface NormalizedApiError extends Error {
  code?: string;
  httpStatus?: number;
}

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ message?: string; detail?: string }>) => {
    const detail =
      error.response?.data?.message ||
      (typeof error.response?.data?.detail === 'string' ? error.response.data.detail : undefined);
    const message =
      detail ||
      (error.code === 'ECONNABORTED'
        ? 'Backend request timed out.'
        : error.response?.status === 401
          ? 'Authentication required (HTTP 401). Provide a valid API key.'
          : error.response?.status === 404
            ? 'Endpoint not found on the configured backend (HTTP 404).'
            : error.message || 'Network error while contacting TOKENFUSE API.');
    const wrapped = new Error(message) as NormalizedApiError;
    wrapped.code = error.code;
    wrapped.httpStatus = error.response?.status;
    return Promise.reject(wrapped);
  },
);

const HEALTH_TIMEOUT_MS = 15_000;

export async function pingBackendHealth(): Promise<BackendHealthDetails> {
  const start = performance.now();
  const checkedAt = new Date().toISOString();

  if (!getApiBaseUrl()) {
    return {
      reachable: false,
      endpointUsed: '/health',
      latencyMs: 0,
      errorType: 'network',
      message: 'No backend URL configured (Static Demo Mode).',
      checkedAt,
    };
  }

  try {
    const res = await apiClient.get<Record<string, unknown>>(API_ENDPOINTS.healthRoot, {
      timeout: HEALTH_TIMEOUT_MS,
    });
    const data = res.data && typeof res.data === 'object' ? res.data : {};
    const statusStr = typeof data.status === 'string' ? data.status : 'ok';
    return {
      reachable: true,
      endpointUsed: '/health',
      httpStatus: res.status,
      latencyMs: Math.round(performance.now() - start),
      status: statusStr,
      version: typeof data.version === 'string' ? data.version : undefined,
      environment: typeof data.environment === 'string' ? data.environment : undefined,
      message: `Backend responded (${res.status}) via GET /health — status: ${statusStr}.`,
      checkedAt,
    };
  } catch (err) {
    let errorType: BackendHealthDetails['errorType'] = 'unknown';
    let httpStatus: number | undefined;
    let message = 'Unable to reach backend API.';

    if (axios.isAxiosError(err)) {
      if (err.code === 'ECONNABORTED') {
        errorType = 'timeout';
        message = `Health check timed out after ${HEALTH_TIMEOUT_MS / 1000} seconds.`;
      } else if (err.response) {
        errorType = 'http';
        httpStatus = err.response.status;
        message = `Backend returned HTTP ${err.response.status} on GET /health.`;
      } else {
        errorType = 'network';
        message = 'Could not reach backend server. Verify URL, server status, and CORS settings.';
      }
    } else if (err instanceof Error) {
      const normalized = err as NormalizedApiError;
      if (normalized.code === 'ECONNABORTED') {
        errorType = 'timeout';
        message = `Health check timed out after ${HEALTH_TIMEOUT_MS / 1000} seconds.`;
      } else if (typeof normalized.httpStatus === 'number') {
        errorType = 'http';
        httpStatus = normalized.httpStatus;
        message = `Backend returned HTTP ${normalized.httpStatus} on GET /health.`;
      } else {
        errorType = 'network';
        message = normalized.message;
      }
    }

    return {
      reachable: false,
      endpointUsed: '/health',
      latencyMs: Math.round(performance.now() - start),
      httpStatus,
      errorType,
      message,
      checkedAt,
    };
  }
}
