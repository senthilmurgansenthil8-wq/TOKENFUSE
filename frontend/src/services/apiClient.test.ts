import { describe, expect, it, vi, beforeEach } from 'vitest';
import { apiClient, pingBackendHealth } from './apiClient';

describe('pingBackendHealth error classification', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('reports 15 second timeout accurately when backend times out', async () => {
    vi.spyOn(apiClient, 'get').mockRejectedValueOnce(
      Object.assign(new Error('Backend request timed out.'), { code: 'ECONNABORTED' }),
    );
    const result = await pingBackendHealth();
    expect(result.reachable).toBe(false);
    expect(result.errorType).toBe('timeout');
    expect(result.message).toContain('15 seconds');
  });

  it('classifies HTTP errors from normalized interceptor errors', async () => {
    vi.spyOn(apiClient, 'get').mockRejectedValueOnce(
      Object.assign(new Error('Service unavailable'), { httpStatus: 503 }),
    );
    const result = await pingBackendHealth();
    expect(result.reachable).toBe(false);
    expect(result.errorType).toBe('http');
    expect(result.httpStatus).toBe(503);
    expect(result.message).toContain('503');
  });
});
