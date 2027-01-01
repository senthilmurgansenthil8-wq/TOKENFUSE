import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthPage } from './AuthPage';
import * as AuthCtx from '@/contexts/AuthContext';

describe('AuthPage local application-managed auth UI', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('submits sign-in and registration in local auth mode without touching localStorage', async () => {
    const loginLocal = vi.fn().mockResolvedValue(undefined);
    const registerLocal = vi.fn().mockResolvedValue(undefined);
    const storageSpy = vi.spyOn(Storage.prototype, 'setItem');

    vi.spyOn(AuthCtx, 'useAuth').mockReturnValue({
      config: {
        auth_mode: 'local',
        auth_required: true,
        cognito_region: '',
        cognito_user_pool_id: '',
        cognito_app_client_id: '',
        cognito_domain: '',
        dev_login_enabled: false,
        local_login_enabled: true,
      },
      user: null,
      isLoading: false,
      error: null,
      authRequired: true,
      isAuthenticated: false,
      loginDev: vi.fn(),
      loginLocal,
      registerLocal,
      loginGoogle: vi.fn(),
      loginCognito: vi.fn(),
      signupCognito: vi.fn(),
      logout: vi.fn(),
      retryInit: vi.fn(),
      clearError: vi.fn(),
    });

    const { container } = render(<AuthPage />);

    fireEvent.change(screen.getByPlaceholderText('e.g. alice'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByPlaceholderText('Enter your password'), {
      target: { value: 'Password123!' },
    });
    const submitBtn = container.querySelector('button[type="submit"]');
    expect(submitBtn).not.toBeNull();
    fireEvent.click(submitBtn!);

    await waitFor(() => {
      expect(loginLocal).toHaveBeenCalledWith('alice', 'Password123!');
    });

    fireEvent.click(screen.getByRole('button', { name: 'Create Account' }));
    fireEvent.change(screen.getByPlaceholderText('Minimum 8 characters'), {
      target: { value: 'NewPassword123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Register & Sign In/i }));

    await waitFor(() => {
      expect(registerLocal).toHaveBeenCalledWith('alice', 'NewPassword123!', undefined);
    });
    expect(storageSpy).not.toHaveBeenCalled();
  });

  it('enables Continue with Google only when google_login_enabled is true', () => {
    const loginGoogle = vi.fn();
    vi.spyOn(AuthCtx, 'useAuth').mockReturnValue({
      config: {
        auth_mode: 'local',
        auth_required: true,
        cognito_region: '',
        cognito_user_pool_id: '',
        cognito_app_client_id: '',
        cognito_domain: '',
        dev_login_enabled: false,
        local_login_enabled: true,
        google_login_enabled: true,
      },
      user: null,
      isLoading: false,
      error: null,
      authRequired: true,
      isAuthenticated: false,
      loginDev: vi.fn(),
      loginLocal: vi.fn(),
      registerLocal: vi.fn(),
      loginGoogle,
      loginCognito: vi.fn(),
      signupCognito: vi.fn(),
      logout: vi.fn(),
      retryInit: vi.fn(),
      clearError: vi.fn(),
    });

    render(<AuthPage />);
    const googleBtn = screen.getByRole('button', { name: /Continue with Google/i });
    expect((googleBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(googleBtn);
    expect(loginGoogle).toHaveBeenCalledTimes(1);
  });

  it('shows offline retry card instead of dev login form when config is null', () => {
    const retryInit = vi.fn();
    vi.spyOn(AuthCtx, 'useAuth').mockReturnValue({
      config: null,
      user: null,
      isLoading: false,
      error: 'Network error',
      authRequired: true,
      isAuthenticated: false,
      loginDev: vi.fn(),
      loginLocal: vi.fn(),
      registerLocal: vi.fn(),
      loginGoogle: vi.fn(),
      loginCognito: vi.fn(),
      signupCognito: vi.fn(),
      logout: vi.fn(),
      retryInit,
      clearError: vi.fn(),
    });

    render(<AuthPage />);
    expect(screen.getByText('Authentication Service Unavailable')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Dev Mode/i })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Retry Connection/i }));
    expect(retryInit).toHaveBeenCalledTimes(1);
  });
});
