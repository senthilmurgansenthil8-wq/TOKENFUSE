import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as AuthCtx from '@/contexts/AuthContext';
import { AppStateProvider, useAppState } from '@/hooks/useAppState';
import { AiChatPage } from './AiChatPage';
import { AgentPage } from './AgentPage';
import * as gatewayService from '@/services/gatewayService';
import * as agentApi from '@/services/agentApi';
import * as telemetryService from '@/services/telemetryService';
import { ENV_CONFIG } from '@/services/config';

function ProfileProbe() {
  const { preferences, updatePreferences } = useAppState();
  return (
    <div>
      <span data-testid="profile-name">{preferences.displayName}</span>
      <span data-testid="profile-email">{preferences.email}</span>
      <button
        type="button"
        onClick={() => updatePreferences({ displayName: 'Custom Engineer' })}
      >
        Customize
      </button>
    </div>
  );
}

describe('Phase 26 UI regression fixes', () => {
  const originalHasBackend = ENV_CONFIG.hasConfiguredBackend;

  afterEach(() => {
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: originalHasBackend,
      configurable: true,
    });
    vi.restoreAllMocks();
  });

  it('uses authenticated username and email as fallback while preserving custom profile', async () => {
    vi.spyOn(AuthCtx, 'useAuth').mockReturnValue({
      config: null,
      user: {
        authenticated: true,
        user_id: 'usr-1',
        username: 'jane_doe',
        email: 'jane@example.com',
        groups: [],
        is_admin: false,
        auth_mode: 'local',
      },
      isLoading: false,
      error: null,
      authRequired: true,
      isAuthenticated: true,
      loginDev: vi.fn(),
      loginLocal: vi.fn(),
      registerLocal: vi.fn(),
      loginGoogle: vi.fn(),
      loginCognito: vi.fn(),
      signupCognito: vi.fn(),
      logout: vi.fn(),
      retryInit: vi.fn(),
      clearError: vi.fn(),
    });

    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <AppStateProvider>
          <ProfileProbe />
        </AppStateProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('profile-name').textContent).toBe('jane_doe');
    expect(screen.getByTestId('profile-email').textContent).toBe('jane@example.com');

    fireEvent.click(screen.getByRole('button', { name: 'Customize' }));
    expect(screen.getByTestId('profile-name').textContent).toBe('Custom Engineer');
  });

  it('disables Clear Conversation while AI Chat request is in-flight and invalidates telemetry', async () => {
    Element.prototype.scrollIntoView = vi.fn();
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });
    vi.spyOn(AuthCtx, 'useAuth').mockReturnValue({
      config: null,
      user: null,
      isLoading: false,
      error: null,
      authRequired: false,
      isAuthenticated: true,
      loginDev: vi.fn(),
      loginLocal: vi.fn(),
      registerLocal: vi.fn(),
      loginGoogle: vi.fn(),
      loginCognito: vi.fn(),
      signupCognito: vi.fn(),
      logout: vi.fn(),
      retryInit: vi.fn(),
      clearError: vi.fn(),
    });
    vi.spyOn(telemetryService, 'fetchModelsCatalog').mockResolvedValue({
      total: 1,
      available_count: 1,
      source: 'test',
      models: [
        {
          id: 'mock-v1',
          model: 'mock-v1',
          provider: 'mock-provider',
          available: true,
          availability_reason: 'Mock ready',
          is_mock: true,
          max_tokens_ceiling: 4096,
          pricing: null,
        },
      ],
    });
    vi.spyOn(telemetryService, 'fetchSupportedLanguages').mockResolvedValue({
      total: 0,
      detection_methods: [],
      languages: [],
      note: '',
    });

    let resolveChat!: (v: Awaited<ReturnType<typeof gatewayService.sendGatewayChat>>) => void;
    vi.spyOn(gatewayService, 'sendGatewayChat').mockImplementation(
      () =>
        new Promise((res) => {
          resolveChat = res;
        }),
    );

    const qc = new QueryClient();
    const invSpy = vi.spyOn(qc, 'invalidateQueries');

    render(
      <QueryClientProvider client={qc}>
        <AppStateProvider>
          <AiChatPage />
        </AppStateProvider>
      </QueryClientProvider>,
    );

    fireEvent.change(
      screen.getByPlaceholderText(/Type your message/i),
      { target: { value: 'Hello' } },
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));

    const clearBtn = screen.getByRole('button', { name: /Clear Conversation/i }) as HTMLButtonElement;
    expect(clearBtn.disabled).toBe(true);

    resolveChat({
      replyText: 'Mock reply',
      raw: {},
      httpStatus: 200,
      clientLatencyMs: 50,
      endpointUsed: '/api/v1/chat',
      tokenfuse: {
        requestId: 'req-1',
        traceId: 'req-1',
        provider: 'mock-provider',
        model: 'mock-v1',
        language: 'unknown',
        inputTokens: 1,
        outputTokens: 2,
        totalTokens: 3,
        costUsd: 0,
        currency: 'USD',
        pricingVersion: 'simulated (mock-v1)',
        latencyMs: 50,
        signature: 'req-1',
        loopDetected: false,
        storageSource: 'mock',
      },
    });

    await waitFor(() => {
      expect(invSpy).toHaveBeenCalledWith({ queryKey: ['telemetry'], refetchType: 'all' });
    });
    expect(clearBtn.disabled).toBe(false);
  });

  it('invalidates telemetry queries after Autonomous Agent run completes', async () => {
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });
    vi.spyOn(agentApi, 'runAgent').mockResolvedValue({
      agent_id: 'a1',
      task_id: 't1',
      status: 'completed',
      progress: 1,
      outputs: ['hello'],
      warnings: [],
      reason: '',
      history: [],
      steps: [],
      plan: { task: 'echo: hello', progress: 1, subtasks: [] },
    });

    const qc = new QueryClient();
    const invSpy = vi.spyOn(qc, 'invalidateQueries');

    render(
      <QueryClientProvider client={qc}>
        <AgentPage />
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByLabelText('Task'), { target: { value: 'echo: hello' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run agent' }));

    await waitFor(() => {
      expect(invSpy).toHaveBeenCalledWith({ queryKey: ['telemetry'], refetchType: 'all' });
    });
  });
});
