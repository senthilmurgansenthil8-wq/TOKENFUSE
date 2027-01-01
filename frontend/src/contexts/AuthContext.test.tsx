import { fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from './AuthContext';
import * as authService from '@/services/authService';
import { ENV_CONFIG } from '@/services/config';

function AuthConsumer() {
  const { isLoading, isAuthenticated, authRequired, user, logout } = useAuth();
  return (
    <div>
      <div data-testid="auth-state">
        {isLoading ? 'loading' : `${isAuthenticated}:${user?.username ?? 'none'}`}
      </div>
      <div data-testid="auth-required">{String(authRequired)}</div>
      <button type="button" onClick={logout}>
        Logout
      </button>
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

  it('redirects URL to application base path (/TOKENFUSE/) on logout', async () => {
    vi.stubEnv('BASE_URL', '/TOKENFUSE/');
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });

    window.history.replaceState({}, '', '/TOKENFUSE/settings');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    vi.spyOn(authService, 'fetchAuthConfig').mockResolvedValue({
      auth_mode: 'local',
      auth_required: true,
      cognito_region: '',
      cognito_user_pool_id: '',
      cognito_app_client_id: '',
      cognito_domain: '',
      dev_login_enabled: false,
      local_login_enabled: true,
    });
    vi.spyOn(authService, 'fetchAuthMe').mockResolvedValue({
      authenticated: true,
      user_id: 'usr-1',
      username: 'alice',
      email: 'alice@example.com',
      groups: [],
      is_admin: false,
      auth_mode: 'local',
    });

    const { getByTestId, getByRole } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('true:alice');
    });

    fireEvent.click(getByRole('button', { name: 'Logout' }));

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('false:none');
    });
    expect(replaceSpy).toHaveBeenCalledWith({}, document.title, '/TOKENFUSE/');
  });

  it('fails closed when backend is configured but fetchAuthConfig fails', async () => {
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });
    vi.spyOn(authService, 'fetchAuthConfig').mockRejectedValue(new Error('Network error'));

    const { getByTestId } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('false:none');
    });
    expect(getByTestId('auth-required').textContent).toBe('true');
  });

  it('exchanges google_code handoff code and clears query string', async () => {
    vi.stubEnv('BASE_URL', '/TOKENFUSE/');
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });
    window.history.replaceState({}, '', '/TOKENFUSE/?google_code=opaque-handoff-code-12345');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    vi.spyOn(authService, 'fetchAuthConfig').mockResolvedValue({
      auth_mode: 'local',
      auth_required: true,
      cognito_region: '',
      cognito_user_pool_id: '',
      cognito_app_client_id: '',
      cognito_domain: '',
      dev_login_enabled: false,
      local_login_enabled: true,
      google_login_enabled: true,
    });
    const exchangeSpy = vi.spyOn(authService, 'exchangeGoogleHandoffCode').mockResolvedValue({
      authenticated: true,
      user_id: 'usr-g1',
      username: 'alice_google',
      email: 'alice@example.com',
      groups: [],
      is_admin: false,
      auth_mode: 'local',
    });

    const { getByTestId } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-state').textContent).toBe('true:alice_google');
    });
    expect(exchangeSpy).toHaveBeenCalledWith('opaque-handoff-code-12345');
    expect(replaceSpy).toHaveBeenCalledWith({}, document.title, '/TOKENFUSE/');
    expect(window.location.search).toBe('');
  });

  it('handles google_error callback parameter cleanly without calling /auth/me', async () => {
    vi.stubEnv('BASE_URL', '/TOKENFUSE/');
    Object.defineProperty(ENV_CONFIG, 'hasConfiguredBackend', {
      value: true,
      configurable: true,
    });
    window.history.replaceState({}, '', '/TOKENFUSE/?google_error=access_denied');

    vi.spyOn(authService, 'fetchAuthConfig').mockResolvedValue({
      auth_mode: 'local',
      auth_required: true,
      cognito_region: '',
      cognito_user_pool_id: '',
      cognito_app_client_id: '',
      cognito_domain: '',
      dev_login_enabled: false,
      local_login_enabled: true,
      google_login_enabled: true,
    });
    const meSpy = vi.spyOn(authService, 'fetchAuthMe');

    function ErrorConsumer() {
      const { isLoading, error } = useAuth();
      return <div data-testid="auth-err">{isLoading ? 'loading' : (error ?? 'none')}</div>;
    }

    const { getByTestId } = render(
      <AuthProvider>
        <ErrorConsumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(getByTestId('auth-err').textContent).toBe('Google sign-in was cancelled.');
    });
    expect(meSpy).not.toHaveBeenCalled();
    expect(window.location.search).toBe('');
  });
});
