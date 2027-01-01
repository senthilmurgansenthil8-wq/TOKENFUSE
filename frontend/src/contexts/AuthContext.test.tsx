import { render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from './AuthContext';
import * as authService from '@/services/authService';
import { ENV_CONFIG } from '@/services/config';

function AuthConsumer() {
  const { isLoading, isAuthenticated, user } = useAuth();
  return (
    <div data-testid="auth-state">
      {isLoading ? 'loading' : `${isAuthenticated}:${user?.username ?? 'none'}`}
    </div>
  );
}

describe('AuthProvider Cognito PKCE callback base-path handling', () => {
  const originalHasBackend = ENV_CONFIG.hasConfiguredBackend;

  afterEach(() => {
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: originalHasBackend,
      configurable: true,
    });
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    window.history.replaceState({}, '', '/');
  });

  it('preserves GitHub Pages /TOKENFUSE/ base path after PKCE callback', async () => {
    vi.stubEnv('BASE_URL', '/TOKENFUSE/');
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });

    window.history.replaceState({}, '', '/TOKENFUSE/auth/callback?code=auth-code-123&state=state-abc');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    vi.spyOn(authService, 'fetchAuthConfig').mockResolvedValue({
      auth_mode: 'cognito',
      auth_required: true,
      cognito_region: 'us-east-1',
      cognito_user_pool_id: 'us-east-1_pool',
      cognito_app_client_id: 'client-123',
      cognito_domain: 'tokenfuse.auth.us-east-1.amazoncognito.com',
      dev_login_enabled: false,
    });
    vi.spyOn(authService, 'completeCognitoPkceCallback').mockResolvedValue({
      authenticated: true,
      user_id: 'user-1',
      username: 'alice',
      email: 'alice@example.com',
      groups: [],
      is_admin: false,
      auth_mode: 'cognito',
    });

    const { getByTestId } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('true:alice');
    });

    expect(replaceSpy).toHaveBeenCalledWith({}, document.title, '/TOKENFUSE/');
    expect(window.location.search).toBe('');
  });

  it('preserves root / base path in local development after PKCE callback', async () => {
    vi.stubEnv('BASE_URL', '/');
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });

    window.history.replaceState({}, '', '/auth/callback?code=auth-code-456&state=state-def');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    vi.spyOn(authService, 'fetchAuthConfig').mockResolvedValue({
      auth_mode: 'cognito',
      auth_required: true,
      cognito_region: 'us-east-1',
      cognito_user_pool_id: 'us-east-1_pool',
      cognito_app_client_id: 'client-123',
      cognito_domain: 'tokenfuse.auth.us-east-1.amazoncognito.com',
      dev_login_enabled: false,
    });
    vi.spyOn(authService, 'completeCognitoPkceCallback').mockResolvedValue({
      authenticated: true,
      user_id: 'user-2',
      username: 'bob',
      email: 'bob@example.com',
      groups: [],
      is_admin: false,
      auth_mode: 'cognito',
    });

    const { getByTestId } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('true:bob');
    });

    expect(replaceSpy).toHaveBeenCalledWith({}, document.title, '/');
    expect(window.location.search).toBe('');
  });
});
