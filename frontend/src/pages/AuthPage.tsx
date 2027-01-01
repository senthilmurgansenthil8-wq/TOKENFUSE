import { useCallback, useRef, useState, type FormEvent, type PointerEvent } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Lock,
  Mail,
  MailCheck,
  ShieldCheck,
  User,
  UserPlus,
} from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';
import { HolographicBackdrop } from './HolographicBackdrop';
import './AuthPage.css';

function GoogleLogoIcon() {
  return (
    <svg
      width="17"
      height="17"
      viewBox="0 0 48 48"
      aria-hidden="true"
      focusable="false"
    >
      <path
        fill="#EA4335"
        d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
      />
      <path
        fill="#4285F4"
        d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
      />
      <path
        fill="#FBBC05"
        d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
      />
      <path
        fill="#34A853"
        d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
      />
    </svg>
  );
}

export function AuthPage() {
  const {
    config,
    error,
    isLoading,
    loginDev,
    loginLocal,
    registerLocal,
    loginGoogle,
    loginCognito,
    signupCognito,
    retryInit,
    clearError,
  } = useAuth();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [email, setEmail] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [localMode, setLocalMode] = useState<'login' | 'register'>('login');
  const [submitting, setSubmitting] = useState(false);
  const [googleRedirecting, setGoogleRedirecting] = useState(false);

  const shellRef = useRef<HTMLDivElement>(null);

  const handleCardPointerMove = useCallback((e: PointerEvent<HTMLDivElement>) => {
    const el = shellRef.current;
    if (!el || e.pointerType === 'touch') return;
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
    const rect = el.getBoundingClientRect();
    const px = (e.clientX - rect.left) / rect.width;
    const py = (e.clientY - rect.top) / rect.height;
    const ry = ((px - 0.5) * 6.5).toFixed(2);
    const rx = ((0.5 - py) * 5.5).toFixed(2);
    el.style.setProperty('--tf-rx', `${rx}deg`);
    el.style.setProperty('--tf-ry', `${ry}deg`);
    el.style.setProperty('--tf-mx', `${(px * 100).toFixed(1)}%`);
    el.style.setProperty('--tf-my', `${(py * 100).toFixed(1)}%`);
  }, []);

  const handleCardPointerLeave = useCallback(() => {
    const el = shellRef.current;
    if (!el) return;
    el.style.setProperty('--tf-rx', '0deg');
    el.style.setProperty('--tf-ry', '0deg');
    el.style.setProperty('--tf-mx', '50%');
    el.style.setProperty('--tf-my', '0%');
  }, []);

  const handleLocalSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password || submitting) return;
    setSubmitting(true);
    try {
      if (localMode === 'register') {
        await registerLocal(username.trim(), password, email.trim() || undefined);
      } else {
        await loginLocal(username.trim(), password);
      }
    } catch {
      // Handled via context error
    } finally {
      setSubmitting(false);
    }
  };

  const handleDevSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!username.trim() || submitting) return;
    setSubmitting(true);
    try {
      await loginDev(username.trim(), email.trim() || undefined);
    } catch {
      // Handled via context error
    } finally {
      setSubmitting(false);
    }
  };

  const subtitle = !config
    ? 'Authentication Service Unavailable'
    : config.auth_mode === 'cognito'
      ? 'Amazon Cognito OAuth 2.0 / OIDC (PKCE)'
      : config.auth_mode === 'local'
        ? 'Application-Managed Authentication'
        : 'Development-Only Authentication';

  const badgeLabel = !config
    ? 'Offline'
    : config.auth_mode === 'cognito'
      ? 'Cognito PKCE'
      : config.auth_mode === 'local'
        ? 'Local Auth'
        : 'DEV AUTH';

  const badgeTone =
    config?.auth_mode === 'cognito' || config?.auth_mode === 'local' ? 'active' : 'warn';

  const pwMeetsMinLength = password.length >= 8;

  return (
    <main className="tf-auth-root">
      {/* Bilateral Deep Teal / Neon Lime / Electric Pink Fractal Backdrop */}
      <div className="tf-auth-backdrop" aria-hidden="true">
        <div className="tf-auth-aura tf-auth-aura-teal" />
        <div className="tf-auth-aura tf-auth-aura-lime" />
        <div className="tf-auth-aura tf-auth-aura-pink" />
        <HolographicBackdrop />
        <div className="tf-auth-vignette" />
      </div>

      {/* 3D Perspective Floating Holographic Glass Card */}
      <section className="tf-auth-perspective" aria-label="TOKENFUSE Authentication">
        <div className="tf-auth-float-layer">
          <div
            ref={shellRef}
            className="tf-auth-card-shell"
            onPointerMove={handleCardPointerMove}
            onPointerLeave={handleCardPointerLeave}
          >
            <div className="tf-auth-card space-y-5">
              <span className="tf-auth-corner tf-auth-corner-tl" aria-hidden="true" />
              <span className="tf-auth-corner tf-auth-corner-br" aria-hidden="true" />

              {/* Brand Identity Header */}
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="tf-auth-eyebrow">
                    <span className="tf-auth-eyebrow-dot" aria-hidden="true" />
                    AI Token Security Gateway
                  </span>
                  <span className="tf-auth-mode-badge" data-tone={badgeTone}>
                    <span className="tf-auth-mode-dot" aria-hidden="true" />
                    {badgeLabel}
                  </span>
                </div>

                <header className="flex items-center gap-3 sm:gap-3.5 min-w-0">
                  <div className="tf-auth-icon-wrap">
                    <span className="tf-auth-icon-ring" aria-hidden="true" />
                    <div className="tf-auth-icon">
                      <ShieldCheck className="h-5 w-5 sm:h-6 sm:w-6" strokeWidth={2.2} />
                    </div>
                  </div>
                  <div className="min-w-0">
                    <h1 className="tf-auth-title text-lg sm:text-[1.2rem] font-bold leading-tight whitespace-nowrap">
                      TOKENFUSE Access
                    </h1>
                    <p className="mt-0.5 text-[11px] sm:text-xs leading-snug text-[#a5c4c0]">
                      {subtitle}
                    </p>
                  </div>
                </header>
              </div>

              {error && (
                <div
                  role="alert"
                  className="tf-auth-alert flex items-start gap-2.5 px-3.5 py-2.5 text-xs leading-relaxed"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#ff4da6]" />
                  <span>{error}</span>
                </div>
              )}

              {!config ? (
                <div className="tf-auth-form-panel space-y-4">
                  <p className="text-xs leading-relaxed text-[#a8c5c1]">
                    Unable to reach the backend authentication configuration. Sign-in is blocked
                    until a secure connection to the API is restored.
                  </p>
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={retryInit}
                    className="tf-auth-cta"
                  >
                    {isLoading ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <ShieldCheck className="h-4 w-4" />
                    )}
                    Retry Connection
                  </button>
                </div>
              ) : config.auth_mode === 'cognito' ? (
                <div className="tf-auth-form-panel space-y-3.5">
                  <p className="text-xs leading-relaxed text-[#a8c5c1]">
                    Sign in or register using Amazon Cognito User Pools. Email verification is
                    enforced during registration, and short-lived access tokens are kept strictly in
                    memory.
                  </p>
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={() => void loginCognito()}
                    className="tf-auth-cta"
                  >
                    <Lock className="h-4 w-4" />
                    Sign In with Cognito
                  </button>
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={() => void signupCognito()}
                    className="tf-auth-secondary-btn"
                  >
                    <UserPlus className="h-4 w-4" />
                    Register &amp; Verify Email
                  </button>
                  <div className="tf-auth-security-note">
                    <MailCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#b6ff00]" />
                    <span>
                      New accounts receive a Cognito email verification code before login completes.
                      No client secrets are stored in the browser.
                    </span>
                  </div>
                </div>
              ) : config.auth_mode === 'local' ? (
                <div className="space-y-4">
                  {/* Sliding Segmented Mode Toggle */}
                  <div className="tf-auth-tabs" role="group" aria-label="Authentication mode">
                    <span
                      className="tf-auth-tab-indicator"
                      data-mode={localMode}
                      aria-hidden="true"
                    />
                    <button
                      type="button"
                      aria-pressed={localMode === 'login'}
                      onClick={() => {
                        clearError();
                        setLocalMode('login');
                      }}
                      className={`tf-auth-tab ${
                        localMode === 'login'
                          ? 'text-white'
                          : 'text-[#8eaeb0] hover:text-[#e6f5f3]'
                      }`}
                    >
                      Sign In
                    </button>
                    <button
                      type="button"
                      aria-pressed={localMode === 'register'}
                      onClick={() => {
                        clearError();
                        setLocalMode('register');
                      }}
                      className={`tf-auth-tab ${
                        localMode === 'register'
                          ? 'text-white'
                          : 'text-[#8eaeb0] hover:text-[#e6f5f3]'
                      }`}
                    >
                      Create Account
                    </button>
                  </div>

                  <form
                    key={localMode}
                    onSubmit={(e) => void handleLocalSubmit(e)}
                    className="tf-auth-form-panel space-y-3.5"
                  >
                    <label className="block space-y-1.5 text-xs">
                      <span className="font-medium text-[#d1e5e2]">Username</span>
                      <div className="tf-auth-field">
                        <User className="tf-auth-field-icon" aria-hidden="true" />
                        <input
                          id="auth-username"
                          type="text"
                          required
                          minLength={2}
                          autoComplete="username"
                          value={username}
                          onChange={(e) => {
                            clearError();
                            setUsername(e.target.value);
                          }}
                          placeholder="e.g. alice"
                          className="tf-auth-input"
                        />
                      </div>
                    </label>

                    <label className="block space-y-1.5 text-xs">
                      <span className="font-medium text-[#d1e5e2]">Password</span>
                      <div className="tf-auth-field">
                        <KeyRound className="tf-auth-field-icon" aria-hidden="true" />
                        <input
                          id="auth-password"
                          type={showPassword ? 'text' : 'password'}
                          required
                          minLength={localMode === 'register' ? 8 : 1}
                          autoComplete={
                            localMode === 'register' ? 'new-password' : 'current-password'
                          }
                          value={password}
                          onChange={(e) => {
                            clearError();
                            setPassword(e.target.value);
                          }}
                          placeholder={
                            localMode === 'register' ? 'Minimum 8 characters' : 'Enter your password'
                          }
                          className="tf-auth-input tf-auth-input-pw"
                        />
                        <button
                          type="button"
                          onClick={() => setShowPassword((prev) => !prev)}
                          aria-label={showPassword ? 'Hide password' : 'Show password'}
                          className="tf-auth-pw-toggle"
                        >
                          {showPassword ? (
                            <EyeOff className="h-4 w-4" />
                          ) : (
                            <Eye className="h-4 w-4" />
                          )}
                        </button>
                      </div>
                      {localMode === 'register' && password.length > 0 && (
                        <span
                          className={`tf-auth-pw-hint ${
                            pwMeetsMinLength ? 'text-[#b6ff00]' : 'text-[#ff70b8]'
                          }`}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          {pwMeetsMinLength
                            ? 'Password meets minimum length'
                            : 'Use at least 8 characters'}
                        </span>
                      )}
                    </label>

                    {localMode === 'register' && (
                      <label className="block space-y-1.5 text-xs">
                        <span className="font-medium text-[#d1e5e2]">Email (optional)</span>
                        <div className="tf-auth-field">
                          <Mail className="tf-auth-field-icon" aria-hidden="true" />
                          <input
                            id="auth-email"
                            type="email"
                            autoComplete="email"
                            value={email}
                            onChange={(e) => setEmail(e.target.value)}
                            placeholder="alice@example.com"
                            className="tf-auth-input"
                          />
                        </div>
                      </label>
                    )}

                    <button
                      type="submit"
                      disabled={submitting || !username.trim() || !password}
                      className="tf-auth-cta mt-1"
                    >
                      {submitting ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : localMode === 'register' ? (
                        <UserPlus className="h-4 w-4" />
                      ) : (
                        <Lock className="h-4 w-4" />
                      )}
                      {localMode === 'register' ? 'Register & Sign In' : 'Sign In'}
                    </button>
                  </form>

                  {/* Official Google Sign-In Control (enabled only when backend OAuth is configured) */}
                  <div>
                    <div className="tf-auth-divider mb-3">or</div>
                    <button
                      type="button"
                      disabled={!config.google_login_enabled || submitting || googleRedirecting}
                      aria-disabled={!config.google_login_enabled || submitting || googleRedirecting}
                      title={
                        config.google_login_enabled
                          ? 'Sign in with your Google account'
                          : 'Google OAuth is not yet configured on this backend.'
                      }
                      onClick={() => {
                        if (!config.google_login_enabled || submitting || googleRedirecting) return;
                        clearError();
                        setGoogleRedirecting(true);
                        loginGoogle();
                      }}
                      className="tf-auth-google-btn"
                    >
                      {googleRedirecting ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <GoogleLogoIcon />
                      )}
                      <span>
                        {googleRedirecting ? 'Redirecting to Google…' : 'Continue with Google'}
                      </span>
                    </button>
                    {!config.google_login_enabled && (
                      <p className="tf-auth-google-note">
                        Google Sign-In requires backend OAuth configuration (not enabled yet).
                      </p>
                    )}
                  </div>

                  <div className="tf-auth-security-note">
                    <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#b6ff00]" />
                    <span>
                      Access tokens are kept strictly in memory. Note: email verification and
                      self-service password recovery are not enabled in zero-cost local mode.
                    </span>
                  </div>
                </div>
              ) : (
                <form
                  onSubmit={(e) => void handleDevSubmit(e)}
                  className="tf-auth-form-panel space-y-4"
                >
                  <label className="block space-y-1.5 text-xs">
                    <span className="font-medium text-[#d1e5e2]">Username</span>
                    <div className="tf-auth-field">
                      <User className="tf-auth-field-icon" aria-hidden="true" />
                      <input
                        id="auth-dev-username"
                        type="text"
                        required
                        minLength={2}
                        autoComplete="username"
                        value={username}
                        onChange={(e) => {
                          clearError();
                          setUsername(e.target.value);
                        }}
                        placeholder="e.g. alice"
                        className="tf-auth-input"
                      />
                    </div>
                  </label>

                  <label className="block space-y-1.5 text-xs">
                    <span className="font-medium text-[#d1e5e2]">Email (optional)</span>
                    <div className="tf-auth-field">
                      <Mail className="tf-auth-field-icon" aria-hidden="true" />
                      <input
                        id="auth-dev-email"
                        type="email"
                        autoComplete="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="alice@example.com"
                        className="tf-auth-input"
                      />
                    </div>
                  </label>

                  <button
                    type="submit"
                    disabled={submitting || !username.trim()}
                    className="tf-auth-cta mt-1"
                  >
                    {submitting ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Lock className="h-4 w-4" />
                    )}
                    Sign In (Dev Mode)
                  </button>
                </form>
              )}
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}
