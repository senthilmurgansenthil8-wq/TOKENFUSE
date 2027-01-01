import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import {
  completeCognitoPkceCallback,
  exchangeGoogleHandoffCode,
  fetchAuthConfig,
  fetchAuthMe,
  getGoogleOAuthErrorMessage,
  loginWithDevCredentials,
  loginWithLocalCredentials,
  logoutSession,
  registerLocalAccount,
  startCognitoPkceFlow,
  startGoogleOAuthFlow,
  type AuthConfig,
  type AuthUser,
} from '@/services/authService';
import { setSessionApiToken } from '@/services/apiClient';
import { ENV_CONFIG } from '@/services/config';

interface AuthContextValue {
  config: AuthConfig | null;
  user: AuthUser | null;
  isLoading: boolean;
  error: string | null;
  authRequired: boolean;
  isAuthenticated: boolean;
  loginDev: (username: string, email?: string) => Promise<void>;
  loginLocal: (username: string, password: string) => Promise<void>;
  registerLocal: (username: string, password: string, email?: string) => Promise<void>;
  loginGoogle: () => void;
  loginCognito: () => Promise<void>;
  signupCognito: () => Promise<void>;
  logout: () => void;
  retryInit: () => void;
  clearError: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [initAttempt, setInitAttempt] = useState(0);

  const retryInit = useCallback(() => {
    setError(null);
    setIsLoading(true);
    setInitAttempt((prev) => prev + 1);
  }, []);

  useEffect(() => {
    let active = true;
    async function init() {
      try {
        if (!ENV_CONFIG.hasConfiguredBackend) {
          if (!active) return;
          const staticCfg: AuthConfig = {
            auth_mode: 'none',
            auth_required: false,
            cognito_region: '',
            cognito_user_pool_id: '',
            cognito_app_client_id: '',
            cognito_domain: '',
            dev_login_enabled: false,
            local_login_enabled: false,
          };
          setConfig(staticCfg);
          setUser({
            authenticated: false,
            user_id: null,
            username: 'static-demo',
            email: null,
            groups: [],
            is_admin: false,
            auth_mode: 'none',
          });
          return;
        }
        const cfg = await fetchAuthConfig();
        if (!active) return;
        setConfig(cfg);

        if (!cfg.auth_required) {
          setUser({
            authenticated: false,
            user_id: null,
            username: 'local-dev',
            email: null,
            groups: [],
            is_admin: false,
            auth_mode: cfg.auth_mode,
          });
          return;
        }

        const params = new URLSearchParams(window.location.search);
        const code = params.get('code');
        const state = params.get('state');
        if (cfg.auth_mode === 'cognito' && code) {
          const me = await completeCognitoPkceCallback(cfg, code, state);
          if (!active) return;
          setUser(me);
          window.history.replaceState({}, document.title, import.meta.env.BASE_URL || '/');
          return;
        }

        const googleError = params.get('google_error');
        const googleCode = params.get('google_code');
        if (googleError || googleCode) {
          // Immediately remove OAuth callback params from browser history.
          window.history.replaceState({}, document.title, import.meta.env.BASE_URL || '/');
          if (googleError) {
            if (active) {
              setUser(null);
              setError(getGoogleOAuthErrorMessage(googleError));
            }
            return;
          }
          if (googleCode) {
            try {
              const me = await exchangeGoogleHandoffCode(googleCode);
              if (active) setUser(me);
            } catch (err) {
              if (active) {
                setUser(null);
                setError(
                  err instanceof Error
                    ? err.message
                    : 'Google sign-in could not be completed. Please try again.',
                );
              }
            }
            return;
          }
        }

        try {
          const me = await fetchAuthMe();
          if (active && me.authenticated) {
            setUser(me);
          }
        } catch {
          if (active) setUser(null);
        }
      } catch (err) {
        if (active) {
          setConfig(null);
          setUser(null);
          setError(err instanceof Error ? err.message : 'Unable to initialize authentication.');
        }
      } finally {
        if (active) setIsLoading(false);
      }
    }
    void init();
    return () => {
      active = false;
    };
  }, [initAttempt]);

  const loginDev = useCallback(async (username: string, email?: string) => {
    setError(null);
    setIsLoading(true);
    try {
      const me = await loginWithDevCredentials(username, email);
      setUser(me);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Development sign-in failed.');
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const loginLocal = useCallback(async (username: string, password: string) => {
    setError(null);
    setIsLoading(true);
    try {
      const me = await loginWithLocalCredentials(username, password);
      setUser(me);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.');
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const registerLocal = useCallback(async (username: string, password: string, email?: string) => {
    setError(null);
    setIsLoading(true);
    try {
      const me = await registerLocalAccount(username, password, email);
      setUser(me);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Registration failed.');
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const loginGoogle = useCallback(() => {
    setError(null);
    startGoogleOAuthFlow();
  }, []);

  const loginCognito = useCallback(async () => {
    if (!config) return;
    setError(null);
    await startCognitoPkceFlow(config, 'login');
  }, [config]);

  const signupCognito = useCallback(async () => {
    if (!config) return;
    setError(null);
    await startCognitoPkceFlow(config, 'signup');
  }, [config]);

  const logout = useCallback(() => {
    setSessionApiToken(null);
    setUser(null);
    setError(null);
    window.history.replaceState({}, document.title, import.meta.env.BASE_URL || '/');
    logoutSession(config);
  }, [config]);

  // Fail closed when a backend is configured but auth config failed to load.
  const authRequired = config ? Boolean(config.auth_required) : ENV_CONFIG.hasConfiguredBackend;
  const isAuthenticated = !authRequired || Boolean(user?.authenticated);

  return (
    <AuthContext.Provider
      value={{
        config,
        user,
        isLoading,
        error,
        authRequired,
        isAuthenticated,
        loginDev,
        loginLocal,
        registerLocal,
        loginGoogle,
        loginCognito,
        signupCognito,
        logout,
        retryInit,
        clearError: () => setError(null),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
