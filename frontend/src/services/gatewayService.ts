import axios from 'axios';
import { apiClient, getApiBaseUrl } from './apiClient';
import { API_ENDPOINTS } from './config';
import type { ChatGatewayRequest, ChatGatewayResponse } from '@/types/api';

interface SharedBackendChatResponse {
  request_id: string;
  model: string;
  message: {
    role: string;
    content: string;
  };
  estimated_usage: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  };
  usage?: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  };
  tokens_are_estimated?: boolean;
  provider: string;
  language?: string;
}

/**
 * Invokes the verified shared backend endpoint `POST /api/v1/chat`.
 * Backend Pydantic model (`ChatRequest`) sets `extra: "forbid"`, so only
 * `model`, `messages` (roles: system|user|assistant, last must be user),
 * and optional `max_tokens` (1-4096) are sent.
 */
export async function sendGatewayChat(
  request: ChatGatewayRequest,
  options?: { apiKey?: string; timeoutMs?: number; signal?: AbortSignal },
): Promise<ChatGatewayResponse> {
  const start = performance.now();
  const headers: Record<string, string> = {};
  const trimmedKey = options?.apiKey?.trim();
  if (trimmedKey) {
    headers.Authorization = `Bearer ${trimmedKey}`;
  }

  const allowedMessages = request.messages
    .filter((m) => m.role === 'system' || m.role === 'user' || m.role === 'assistant')
    .map((m) => ({ role: m.role, content: m.content }));

  const clampedMaxTokens =
    typeof request.max_tokens === 'number' && Number.isFinite(request.max_tokens)
      ? Math.min(4096, Math.max(1, Math.round(request.max_tokens)))
      : 256;

  const body: {
    model: string;
    messages: Array<{ role: string; content: string }>;
    max_tokens: number;
    language?: string;
  } = {
    model: request.model.trim() || 'mock-v1',
    messages: allowedMessages,
    max_tokens: clampedMaxTokens,
  };
  if (request.language && request.language.trim() && request.language !== 'auto') {
    body.language = request.language.trim();
  }

  try {
    const defaultTimeout = body.model === 'ollama-local' ? 65_000 : 20_000;
    const res = await apiClient.post<SharedBackendChatResponse>(API_ENDPOINTS.chat, body, {
      headers,
      timeout: options?.timeoutMs ?? defaultTimeout,
      signal: options?.signal,
    });
    const data = res.data;
    const roundTripMs = Math.round(performance.now() - start);
    const usage = data.usage ?? data.estimated_usage ?? {
      prompt_tokens: 0,
      completion_tokens: 0,
      total_tokens: 0,
    };
    const isMock = data.provider === 'mock-provider';
    const isEstimated = data.tokens_are_estimated ?? isMock;
    const isOllama = data.provider === 'ollama';

    return {
      replyText: data.message?.content ?? JSON.stringify(data, null, 2),
      raw: data as unknown as Record<string, unknown>,
      httpStatus: res.status,
      clientLatencyMs: roundTripMs,
      endpointUsed: `${getApiBaseUrl()}${API_ENDPOINTS.chat}`,
      tokenfuse: {
        requestId: data.request_id,
        traceId: data.request_id,
        provider: data.provider,
        model: data.model,
        language: data.language || 'unknown',
        inputTokens: usage.prompt_tokens,
        outputTokens: usage.completion_tokens,
        totalTokens: usage.total_tokens,
        costUsd: 0,
        currency: 'USD',
        pricingVersion: isMock
          ? 'simulated (mock-v1)'
          : isOllama
            ? isEstimated
              ? 'local ($0 API cost, est.)'
              : 'local ($0 API cost, actual)'
            : 'actual (provider-reported)',
        latencyMs: roundTripMs,
        signature: data.request_id,
        loopDetected: false,
        storageSource: isMock ? 'mock' : 'live',
      },
    };
  } catch (err) {
    if (axios.isCancel(err)) {
      throw new Error('Chat request cancelled.');
    }
    if (axios.isAxiosError(err)) {
      if (err.code === 'ECONNABORTED') {
        throw new Error('Chat request timed out waiting for the backend.');
      }
      const status = err.response?.status;
      const detail = (err.response?.data as { detail?: string } | undefined)?.detail;
      if (status === 400) {
        throw new Error(detail || 'Bad request (HTTP 400). Check the selected model and message format.');
      }
      if (status === 401) {
        throw new Error(detail || 'Provider authentication failed (HTTP 401). Configure the provider API key on the backend.');
      }
      if (status === 429) {
        throw new Error(detail || 'Provider rate limit exceeded (HTTP 429). Please retry shortly.');
      }
      if (status === 502) {
        throw new Error(detail || 'AI provider returned an upstream error (HTTP 502).');
      }
      if (status === 503) {
        throw new Error(detail || 'HTTP 503 — Request blocked by TOKENFUSE intervention / circuit breaker.');
      }
      if (status === 504) {
        throw new Error(detail || 'AI provider request timed out (HTTP 504).');
      }
    }
    throw err instanceof Error ? err : new Error('Failed to send chat request to the backend.');
  }
}
