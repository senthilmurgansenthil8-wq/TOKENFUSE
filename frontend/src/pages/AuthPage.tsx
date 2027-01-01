import { useState, type FormEvent } from 'react';
import { Loader2, Lock, MailCheck, ShieldCheck, UserPlus } from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';
import { Badge } from '@/components/cards/Badge';

export function AuthPage() {
  const { config, error, isLoading, loginDev, loginLocal, registerLocal, loginCognito, signupCognito, retryInit, clearError } = useAuth();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [email, setEmail] = useState('');
  const [localMode, setLocalMode] = useState<'login' | 'register'>('login');
  const [submitting, setSubmitting] = useState(false);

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

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#060608] px-4 py-12 text-white">
      <div className="tf-surface w-full max-w-md space-y-5 rounded-2xl border border-white/12 p-6">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="tf-brand-mark flex h-10 w-10 items-center justify-center rounded-xl text-white">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-semibold">TOKENFUSE Access</h1>
              <p className="text-xs text-[#A1A1AA]">
                {!config
                  ? 'Authentication Service Unavailable'
                  : config.auth_mode === 'cognito'
                    ? 'Amazon Cognito OAuth 2.0 / OIDC (PKCE)'
                    : config.auth_mode === 'local'
                      ? 'Application-Managed Authentication'
                      : 'Development-Only Authentication'}
              </p>
            </div>
          </div>
          <Badge tone={config?.auth_mode === 'cognito' || config?.auth_mode === 'local' ? 'cyan' : 'orange'}>
            {!config
              ? 'Offline'
              : config.auth_mode === 'cognito'
                ? 'Cognito PKCE'
                : config.auth_mode === 'local'
                  ? 'Local Auth'
                  : 'DEV AUTH'}
          </Badge>
        </div>

        {error && (
          <div role="alert" className="rounded-xl border border-tf-secondary/45 bg-tf-secondary/12 px-3.5 py-2.5 text-xs text-tf-secondary-text">
            {error}
          </div>
        )}

        {!config ? (
          <div className="space-y-3">
            <p className="text-xs leading-relaxed text-[#A1A1AA]">
              Unable to reach the backend authentication configuration. Sign-in is blocked until a
              secure connection to the API is restored.
            </p>
            <button
              type="button"
              disabled={isLoading}
              onClick={retryInit}
              className="tf-btn-gradient inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold disabled:opacity-50"
            >
              {isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}
              Retry Connection
            </button>
          </div>
        ) : config.auth_mode === 'cognito' ? (
          <div className="space-y-3">
            <p className="text-xs leading-relaxed text-[#A1A1AA]">
              Sign in or register using Amazon Cognito User Pools. Email verification is enforced
              during registration, and short-lived access tokens are kept strictly in memory.
            </p>
            <button
              type="button"
              disabled={isLoading}
              onClick={() => void loginCognito()}
              className="tf-btn-gradient inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold"
            >
              <Lock className="h-4 w-4" />
              Sign In with Cognito
            </button>
            <button
              type="button"
              disabled={isLoading}
              onClick={() => void signupCognito()}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-white/15 bg-white/[0.04] px-4 py-2.5 text-xs font-medium text-white transition hover:bg-white/[0.08]"
            >
              <UserPlus className="h-4 w-4" />
              Register &amp; Verify Email
            </button>
            <div className="flex items-start gap-2 rounded-xl border border-white/10 bg-black/40 p-3 text-[11px] text-[#A1A1AA]">
              <MailCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-tf-primary" />
              <span>
                New accounts receive a Cognito email verification code before login completes. No
                client secrets are stored in the browser.
              </span>
            </div>
          </div>
        ) : config?.auth_mode === 'local' ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-white/10 bg-black/40 p-1 text-xs">
              <button
                type="button"
                onClick={() => {
                  clearError();
                  setLocalMode('login');
                }}
                className={`rounded-lg py-1.5 font-medium transition ${
                  localMode === 'login' ? 'bg-white/12 text-white' : 'text-[#A1A1AA] hover:text-white'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                onClick={() => {
                  clearError();
                  setLocalMode('register');
                }}
                className={`rounded-lg py-1.5 font-medium transition ${
                  localMode === 'register' ? 'bg-white/12 text-white' : 'text-[#A1A1AA] hover:text-white'
                }`}
              >
                Create Account
              </button>
            </div>
            <form onSubmit={(e) => void handleLocalSubmit(e)} className="space-y-3">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-[#A1A1AA]">Username</span>
                <input
                  type="text"
                  required
                  minLength={2}
                  value={username}
                  onChange={(e) => {
                    clearError();
                    setUsername(e.target.value);
                  }}
                  placeholder="e.g. alice"
                  className="h-9 w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 text-xs text-white focus:border-tf-primary"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-[#A1A1AA]">Password</span>
                <input
                  type="password"
                  required
                  minLength={localMode === 'register' ? 8 : 1}
                  value={password}
                  onChange={(e) => {
                    clearError();
                    setPassword(e.target.value);
                  }}
                  placeholder={localMode === 'register' ? 'Minimum 8 characters' : 'Enter your password'}
                  className="h-9 w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 text-xs text-white focus:border-tf-primary"
                />
              </label>
              {localMode === 'register' && (
                <label className="block space-y-1 text-xs">
                  <span className="font-medium text-[#A1A1AA]">Email (optional)</span>
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="alice@example.com"
                    className="h-9 w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 text-xs text-white focus:border-tf-primary"
                  />
                </label>
              )}
              <button
                type="submit"
                disabled={submitting || !username.trim() || !password}
                className="tf-btn-gradient inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold disabled:opacity-50"
              >
                {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lock className="h-4 w-4" />}
                {localMode === 'register' ? 'Register & Sign In' : 'Sign In'}
              </button>
            </form>
            <p className="text-[11px] leading-relaxed text-[#A1A1AA]">
              Access tokens are kept strictly in memory. Note: email verification and self-service
              password recovery are not enabled in zero-cost local mode.
            </p>
          </div>
        ) : (
          <form onSubmit={(e) => void handleDevSubmit(e)} className="space-y-3">
            <label className="block space-y-1 text-xs">
              <span className="font-medium text-[#A1A1AA]">Username</span>
              <input
                type="text"
                required
                minLength={2}
                value={username}
                onChange={(e) => {
                  clearError();
                  setUsername(e.target.value);
                }}
                placeholder="e.g. alice"
                className="h-9 w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 text-xs text-white focus:border-tf-primary"
              />
            </label>
            <label className="block space-y-1 text-xs">
              <span className="font-medium text-[#A1A1AA]">Email (optional)</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="alice@example.com"
                className="h-9 w-full rounded-xl border border-white/12 bg-[#0A0A0A] px-3 text-xs text-white focus:border-tf-primary"
              />
            </label>
            <button
              type="submit"
              disabled={submitting || !username.trim()}
              className="tf-btn-gradient inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold disabled:opacity-50"
            >
              {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Lock className="h-4 w-4" />}
              Sign In (Dev Mode)
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
