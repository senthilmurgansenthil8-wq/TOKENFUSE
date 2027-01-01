import { apiClient, setSessionApiToken } from './apiClient';
import { ENV_CONFIG } from './config';

export interface AuthConfig {
  auth_mode: 'none' | 'dev' | 'local' | 'cognito';
  auth_required: boolean;
  cognito_region: string;
  cognito_user_pool_id: string;
  cognito_app_client_id: string;
  cognito_domain: string;
  dev_login_enabled: boolean;
  local_login_enabled?: boolean;
  google_login_enabled?: boolean;
}

export interface AuthUser {
  authenticated: boolean;
  user_id: string | null;
  username: string | null;
  email: string | null;
  groups: string[];
  is_admin: boolean;
  auth_mode: string;
}

const PKCE_VERIFIER_KEY = 'tf_pkce_verifier';
const PKCE_STATE_KEY = 'tf_pkce_state';

function base64UrlEncode(bytes: Uint8Array): string {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomUrlSafeString(byteLength = 32): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return base64UrlEncode(bytes);
}

async function computePkceChallenge(verifier: string): Promise<string> {
  const data = new TextEncoder().encode(verifier);
  const digest = await crypto.subtle.digest('SHA-256', data);
  return base64UrlEncode(new Uint8Array(digest));
}

function getCognitoBaseUrl(cfg: AuthConfig): string {
  const domain = cfg.cognito_domain.trim().replace(/^https?:\/\//, '').replace(/\/+$/, '');
  if (!domain) {
    throw new Error('Cognito domain is not configured.');
  }
  return `https://${domain}`;
}

function getNormalizedBasePath(): string {
  const raw = import.meta.env.BASE_URL || '/';
  return raw.endsWith('/') ? raw : `${raw}/`;
}

export function getRedirectUri(): string {
  return `${window.location.origin}${getNormalizedBasePath()}auth/callback`;
}

export async function fetchAuthConfig(): Promise<AuthConfig> {
  const res = await apiClient.get<AuthConfig>('/api/v1/auth/config');
  return res.data;
}

export async function fetchAuthMe(): Promise<AuthUser> {
  const res = await apiClient.get<AuthUser>('/api/v1/auth/me');
  return res.data;
}

export async function loginWithDevCredentials(username: string, email?: string): Promise<AuthUser> {
  const res = await apiClient.post<{
    access_token: string;
    user_id: string;
    username: string;
    is_admin: boolean;
  }>('/api/v1/auth/dev-login', {
    username: username.trim(),
    ...(email?.trim() ? { email: email.trim() } : {}),
  });
  // Store short-lived access token strictly in memory (never localStorage).
  setSessionApiToken(res.data.access_token);
  return fetchAuthMe();
}

export async function loginWithLocalCredentials(username: string, password: string): Promise<AuthUser> {
  const res = await apiClient.post<{
    access_token: string;
    user_id: string;
    username: string;
    is_admin: boolean;
  }>('/api/v1/auth/login', {
    username: username.trim(),
    password,
  });
  setSessionApiToken(res.data.access_token);
  return fetchAuthMe();
}

export async function registerLocalAccount(
  username: string,
  password: string,
  email?: string,
): Promise<AuthUser> {
  const res = await apiClient.post<{
    access_token: string;
    user_id: string;
    username: string;
    is_admin: boolean;
  }>('/api/v1/auth/register', {
    username: username.trim(),
    password,
    ...(email?.trim() ? { email: email.trim() } : {}),
  });
  setSessionApiToken(res.data.access_token);
  return fetchAuthMe();
}

export async function startCognitoPkceFlow(cfg: AuthConfig, mode: 'login' | 'signup'): Promise<void> {
  const verifier = randomUrlSafeString(48);
  const state = randomUrlSafeString(24);
  const challenge = await computePkceChallenge(verifier);

  sessionStorage.setItem(PKCE_VERIFIER_KEY, verifier);
  sessionStorage.setItem(PKCE_STATE_KEY, state);

  const base = getCognitoBaseUrl(cfg);
  const endpoint = mode === 'signup' ? `${base}/signup` : `${base}/oauth2/authorize`;
  const params = new URLSearchParams({
    client_id: cfg.cognito_app_client_id,
    response_type: 'code',
    scope: 'openid email profile',
    redirect_uri: getRedirectUri(),
    state,
    code_challenge_method: 'S256',
    code_challenge: challenge,
  });
  window.location.assign(`${endpoint}?${params.toString()}`);
}

export async function completeCognitoPkceCallback(
  cfg: AuthConfig,
  code: string,
  returnedState: string | null,
): Promise<AuthUser> {
  const expectedState = sessionStorage.getItem(PKCE_STATE_KEY);
  const verifier = sessionStorage.getItem(PKCE_VERIFIER_KEY);
  sessionStorage.removeItem(PKCE_STATE_KEY);
  sessionStorage.removeItem(PKCE_VERIFIER_KEY);

  if (!expectedState || !verifier || returnedState !== expectedState) {
    throw new Error('Invalid OAuth state or missing PKCE verifier. Please sign in again.');
  }

  const base = getCognitoBaseUrl(cfg);
  const body = new URLSearchParams({
    grant_type: 'authorization_code',
    client_id: cfg.cognito_app_client_id,
    code,
    redirect_uri: getRedirectUri(),
    code_verifier: verifier,
  });

  const resp = await fetch(`${base}/oauth2/token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body.toString(),
  });
  if (!resp.ok) {
    throw new Error(`Cognito token exchange failed (HTTP ${resp.status}).`);
  }
  const tokens = (await resp.json()) as { access_token?: string };
  if (!tokens.access_token) {
    throw new Error('Cognito did not return an access token.');
  }
  // Short-lived access token kept strictly in memory.
  setSessionApiToken(tokens.access_token);
  return fetchAuthMe();
}

export function getGoogleCallbackUri(): string {
  return `${window.location.origin}${getNormalizedBasePath()}`;
}

export function getGoogleOAuthErrorMessage(code: string): string {
  switch (code) {
    case 'access_denied':
      return 'Google sign-in was cancelled.';
    case 'invalid_state':
    case 'invalid_nonce':
      return 'Google sign-in session expired or failed security verification. Please try again.';
    case 'email_not_verified':
      return 'Your Google email address must be verified to sign in.';
    case 'unverified_email_exists':
      return 'An account with this email already exists with an unverified email. Sign in with your username and password first.';
    case 'account_conflict':
    case 'google_already_linked':
      return 'This email or Google account is already linked to another TOKENFUSE user.';
    case 'oauth_disabled':
      return 'Google Sign-In is not configured on this server.';
    case 'invalid_link_token':
      return 'Your account-linking session expired. Please sign in and try again.';
    case 'invalid_id_token':
    case 'token_exchange_failed':
    case 'missing_code':
    case 'missing_id_token':
      return 'Google sign-in could not be verified. Please try again.';
    default:
      return 'Google sign-in failed. Please try again.';
  }
}

export function startGoogleOAuthFlow(linkToken?: string): void {
  const apiBase = (ENV_CONFIG.apiBaseUrl || '').replace(/\/+$/, '');
  const params = new URLSearchParams({
    redirect_to: getGoogleCallbackUri(),
  });
  if (linkToken) {
    params.set('link_token', linkToken);
  }
  window.location.assign(`${apiBase}/api/v1/auth/google/start?${params.toString()}`);
}

export async function exchangeGoogleHandoffCode(code: string): Promise<AuthUser> {
  const res = await apiClient.post<{
    access_token: string;
    user_id: string;
    username: string;
    is_admin: boolean;
  }>('/api/v1/auth/google/exchange', { code });
  // Keep issued access token strictly in memory (never localStorage or URL).
  setSessionApiToken(res.data.access_token);
  return fetchAuthMe();
}

export function logoutSession(cfg: AuthConfig | null): void {
  setSessionApiToken(null);
  sessionStorage.removeItem(PKCE_VERIFIER_KEY);
  sessionStorage.removeItem(PKCE_STATE_KEY);
  if (cfg?.auth_mode === 'cognito' && cfg.cognito_domain && cfg.cognito_app_client_id) {
    const base = getCognitoBaseUrl(cfg);
    const params = new URLSearchParams({
      client_id: cfg.cognito_app_client_id,
      logout_uri: `${window.location.origin}${getNormalizedBasePath()}`,
    });
    window.location.assign(`${base}/logout?${params.toString()}`);
  }
}
