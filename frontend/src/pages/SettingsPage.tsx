import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  Check,
  Database,
  KeyRound,
  Lock,
  Palette,
  Radio,
  RotateCcw,
  Save,
  Server,
  User,
  Wifi,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { SurfaceCard } from '@/components/cards/SurfaceCard';
import { Badge } from '@/components/cards/Badge';
import { useAppState } from '@/hooks/useAppState';
import { hasSessionApiToken, setSessionApiToken } from '@/services/apiClient';
import { ENV_CONFIG } from '@/services/config';
import { validateApiBaseUrl } from '@/utils/comparison';
import { formatTimestamp } from '@/utils/format';
import { THEME_LIST } from '@/utils/theme';
import { cn } from '@/utils/cn';
import type { TimeRange } from '@/types/api';

function ToggleRow({
  label,
  description,
  checked,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-4 rounded-xl border border-slate-700/35 bg-[#0A0A0A]/70 p-3.5">
      <div>
        <p className="text-xs font-medium text-[#FFFFFF]">{label}</p>
        <p className="mt-0.5 text-[11px] text-[#A1A1AA]">{description}</p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={cn(
          'relative h-6 w-11 shrink-0 rounded-full border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tf-primary focus-visible:ring-offset-2 focus-visible:ring-offset-[#0A0A0A]',
          checked ? 'border-tf-primary/60 bg-tf-primary' : 'border-slate-600 bg-slate-800',
        )}
      >
        <span
          className={cn(
            'absolute top-0.5 h-4.5 w-4.5 rounded-full bg-white shadow transition-transform',
            checked ? 'left-[22px]' : 'left-0.5',
          )}
        />
      </button>
    </div>
  );
}

interface FieldErrors {
  displayName?: string;
  email?: string;
  apiBaseUrl?: string;
  budgetAlertPercent?: string;
}

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function SettingsPage() {
  const {
    preferences,
    updatePreferences,
    resetPreferences,
    useMockData,
    connectionState,
    socketStatus,
    lastHealthCheck,
    checkBackendConnection,
    isCheckingBackend,
  } = useAppState();

  const queryClient = useQueryClient();
  const [displayName, setDisplayName] = useState(preferences.displayName);
  const [email, setEmail] = useState(preferences.email);
  const [organization, setOrganization] = useState(preferences.organization);
  const [role, setRole] = useState(preferences.role);
  const [apiBaseUrl, setApiBaseUrl] = useState(
    preferences.apiBaseUrlOverride || ENV_CONFIG.apiBaseUrl,
  );
  const [sessionTokenDraft, setSessionTokenDraft] = useState('');
  const [hasToken, setHasToken] = useState(() => hasSessionApiToken());
  const [errors, setErrors] = useState<FieldErrors>({});
  const [toast, setToast] = useState<{ kind: 'success' | 'error'; message: string } | null>(null);

  useEffect(() => {
    setDisplayName(preferences.displayName);
    setEmail(preferences.email);
    setOrganization(preferences.organization);
    setRole(preferences.role);
    setApiBaseUrl(preferences.apiBaseUrlOverride || ENV_CONFIG.apiBaseUrl);
  }, [preferences]);

  const showToast = (kind: 'success' | 'error', message: string) => {
    setToast({ kind, message });
    setTimeout(() => setToast(null), 2600);
  };

  const handleSaveForm = () => {
    const nextErrors: FieldErrors = {};

    if (!displayName.trim() || displayName.trim().length < 2) {
      nextErrors.displayName = 'Display name must be at least 2 characters.';
    }
    if (!EMAIL_REGEX.test(email.trim())) {
      nextErrors.email = 'Enter a valid email address.';
    }
    const urlCheck = validateApiBaseUrl(apiBaseUrl);
    if (!urlCheck.valid) {
      nextErrors.apiBaseUrl = urlCheck.error;
    }
    if (preferences.budgetAlertPercent < 50 || preferences.budgetAlertPercent > 95) {
      nextErrors.budgetAlertPercent = 'Budget threshold must stay between 50% and 95%.';
    }

    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) {
      showToast('error', 'Fix validation errors before saving settings.');
      return;
    }

    updatePreferences({
      displayName: displayName.trim(),
      email: email.trim(),
      organization: organization.trim() || 'TokenFuse Labs',
      role: role.trim() || 'Platform Engineer',
      apiBaseUrlOverride:
        urlCheck.normalized === ENV_CONFIG.apiBaseUrl ? undefined : urlCheck.normalized,
    });
    showToast('success', 'Settings saved and applied locally.');
  };

  const handleReset = () => {
    resetPreferences();
    setErrors({});
    showToast('success', 'Preferences reset to defaults.');
  };

  const effectiveUrl = preferences.apiBaseUrlOverride || ENV_CONFIG.apiBaseUrl;

  return (
    <div className="space-y-6">
      {toast && (
        <div
          role={toast.kind === 'error' ? 'alert' : 'status'}
          className={cn(
            'fixed bottom-5 right-5 z-50 inline-flex items-center gap-2 rounded-xl border bg-[#0A0A0A] px-4 py-2.5 text-xs font-medium shadow-2xl shadow-black/75',
            toast.kind === 'success'
              ? 'border-[#22C55E]/40 text-[#4ADE80]'
              : 'border-tf-secondary/40 text-tf-secondary-text',
          )}
        >
          {toast.kind === 'success' ? (
            <Check className="h-4 w-4" />
          ) : (
            <AlertTriangle className="h-4 w-4" />
          )}
          {toast.message}
        </div>
      )}

      {/* Security note */}
      <div className="flex items-start gap-2.5 rounded-xl border border-[#22C55E]/25 bg-[#22C55E]/6 px-4 py-2.5 text-xs text-[#86EFAC]">
        <Lock className="mt-0.5 h-4 w-4 shrink-0" />
        <p>
          No API keys, tokens, or credentials are stored in <code>localStorage</code> or exposed in
          Settings. Optional bearer tokens for gateway testing remain in tab memory only.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        {/* Profile settings */}
        <SurfaceCard
          title="Profile Settings"
          subtitle="Displayed in the dashboard navigation bar and workspace header"
          action={<User className="h-4 w-4 text-tf-soft" />}
        >
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">Display Name</span>
              <input
                type="text"
                value={displayName}
                onChange={(e) => {
                  setDisplayName(e.target.value);
                  if (errors.displayName) setErrors((p) => ({ ...p, displayName: undefined }));
                }}
                aria-invalid={Boolean(errors.displayName)}
                className={cn(
                  'w-full rounded-xl border bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF] focus:border-tf-primary/60',
                  errors.displayName ? 'border-tf-secondary' : 'border-slate-700/60',
                )}
              />
              {errors.displayName && (
                <p className="text-[11px] text-tf-secondary-text">{errors.displayName}</p>
              )}
            </label>

            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">Email Address</span>
              <input
                type="email"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (errors.email) setErrors((p) => ({ ...p, email: undefined }));
                }}
                aria-invalid={Boolean(errors.email)}
                className={cn(
                  'w-full rounded-xl border bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF] focus:border-tf-primary/60',
                  errors.email ? 'border-tf-secondary' : 'border-slate-700/60',
                )}
              />
              {errors.email && <p className="text-[11px] text-tf-secondary-text">{errors.email}</p>}
            </label>

            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">Organization</span>
              <input
                type="text"
                value={organization}
                onChange={(e) => setOrganization(e.target.value)}
                className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF] focus:border-tf-primary/60"
              />
            </label>

            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">Role</span>
              <input
                type="text"
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF] focus:border-tf-primary/60"
              />
            </label>
          </div>
        </SurfaceCard>

        {/* Backend connection */}
        <SurfaceCard
          title="Backend Connection & Health"
          subtitle="Configure API base URL and verify GET /health status in real time"
          action={
            <Badge
              tone={
                connectionState === 'connected'
                  ? 'green'
                  : connectionState === 'mock'
                    ? 'orange'
                    : connectionState === 'disconnected'
                      ? 'red'
                      : 'cyan'
              }
              dot
            >
              {connectionState === 'mock'
                ? 'Demo Mode'
                : connectionState === 'connected'
                  ? 'Live Connected'
                  : connectionState === 'disconnected'
                    ? 'Unreachable'
                    : 'Live Unverified'}
            </Badge>
          }
        >
          <div className="space-y-3.5">
            <label className="block space-y-1.5 text-xs">
              <span className="flex items-center gap-1.5 font-medium text-[#A1A1AA]">
                <Server className="h-3.5 w-3.5" /> Backend Base URL
              </span>
              <input
                type="url"
                value={apiBaseUrl}
                onChange={(e) => {
                  setApiBaseUrl(e.target.value);
                  if (errors.apiBaseUrl) setErrors((p) => ({ ...p, apiBaseUrl: undefined }));
                }}
                placeholder="http://localhost:8000"
                aria-invalid={Boolean(errors.apiBaseUrl)}
                className={cn(
                  'w-full rounded-xl border bg-[#0A0A0A] px-3 py-2 font-mono text-xs text-[#FFFFFF] focus:border-tf-primary/60',
                  errors.apiBaseUrl ? 'border-tf-secondary' : 'border-slate-700/60',
                )}
              />
              {errors.apiBaseUrl ? (
                <p className="text-[11px] text-tf-secondary-text">{errors.apiBaseUrl}</p>
              ) : (
                <p className="text-[10px] text-slate-500">
                  Active URL: <code className="text-[#A1A1AA]">{effectiveUrl}</code> (FastAPI default:{' '}
                  <code>http://localhost:8000</code>). Click &ldquo;Save Settings&rdquo; after editing.
                </p>
              )}
            </label>

            {/* Optional in-memory session API key for authenticated FastAPI routes */}
            <div className="space-y-1.5 rounded-xl border border-white/10 bg-[#0A0A0A] p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-medium text-[#A1A1AA]">
                  <KeyRound className="h-3.5 w-3.5" /> Session API Key (memory only)
                </span>
                {hasToken && <Badge tone="green">Loaded in memory</Badge>}
              </div>
              <div className="flex gap-2">
                <input
                  type="password"
                  autoComplete="off"
                  value={sessionTokenDraft}
                  onChange={(e) => setSessionTokenDraft(e.target.value)}
                  placeholder="Enter dev/bearer API key (never persisted)"
                  className="flex-1 rounded-lg border border-white/12 bg-[#111111] px-2.5 py-1.5 font-mono text-xs text-white placeholder:text-zinc-600"
                />
                <button
                  type="button"
                  onClick={() => {
                    setSessionApiToken(sessionTokenDraft);
                    setHasToken(hasSessionApiToken());
                    setSessionTokenDraft('');
                    void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
                    showToast('success', 'Session API key applied in memory only.');
                  }}
                  className="tf-btn-primary rounded-lg px-3 py-1.5 text-[11px] font-semibold"
                >
                  Apply
                </button>
                {hasToken && (
                  <button
                    type="button"
                    onClick={() => {
                      setSessionApiToken(null);
                      setHasToken(false);
                      void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
                      showToast('success', 'Session API key cleared from memory.');
                    }}
                    className="tf-btn-rose rounded-lg px-2.5 py-1.5 text-[11px] font-medium"
                  >
                    Clear
                  </button>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
              <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3">
                <p className="flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-[#A1A1AA]">
                  <Wifi className="h-3 w-3" /> Socket.IO Stream
                </p>
                <p className="mt-1 font-mono text-[#FFFFFF]">
                  {ENV_CONFIG.enableSocket ? socketStatus : 'Disabled (polling active)'}
                </p>
              </div>
              <div className="rounded-xl border border-slate-700/40 bg-[#0A0A0A] p-3">
                <p className="text-[10px] uppercase tracking-wider text-[#A1A1AA]">Data Mode</p>
                {import.meta.env.PROD ? (
                  <p className="mt-2 text-[11px] font-medium text-[#4ADE80]">
                    Live API enforced in production
                  </p>
                ) : (
                  <div className="mt-1.5 inline-flex rounded-lg border border-slate-700/60 bg-[#000000] p-0.5">
                  <button
                    type="button"
                    onClick={() => {
                      updatePreferences({ useMockDataOverride: true });
                      showToast('success', 'Switched to Demo Mode.');
                    }}
                    className={cn(
                      'inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-medium transition',
                      useMockData ? 'bg-[#F59E0B]/20 text-[#FCD34D]' : 'text-[#A1A1AA]',
                    )}
                  >
                    <Database className="h-3 w-3" />
                    Demo
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      updatePreferences({ useMockDataOverride: false });
                      showToast('success', 'Switched to Live API mode.');
                    }}
                    className={cn(
                      'inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-medium transition',
                      !useMockData ? 'bg-[#22C55E]/20 text-[#4ADE80]' : 'text-[#A1A1AA]',
                    )}
                  >
                    <Radio className="h-3 w-3" />
                    Live
                  </button>
                  </div>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <button
                type="button"
                onClick={() => void checkBackendConnection()}
                disabled={isCheckingBackend}
                className="inline-flex items-center gap-2 rounded-xl border border-tf-primary/45 bg-tf-primary/15 px-3.5 py-2 text-xs font-medium text-[#FFFFFF] transition hover:bg-tf-primary/25 disabled:opacity-60"
              >
                <Radio className={cn('h-3.5 w-3.5', isCheckingBackend && 'animate-pulse')} />
                {isCheckingBackend ? 'Checking GET /health…' : 'Check Backend Health'}
              </button>

              {lastHealthCheck && (
                <span className="text-[11px] text-[#A1A1AA]">
                  Checked {formatTimestamp(lastHealthCheck.checkedAt)}
                </span>
              )}
            </div>

            {/* Real GET /health inspection */}
            {lastHealthCheck && (
              <div
                className={cn(
                  'rounded-xl border p-3.5 text-xs',
                  lastHealthCheck.reachable
                    ? 'border-[#22C55E]/30 bg-[#22C55E]/6'
                    : 'border-tf-secondary/35 bg-tf-secondary/8',
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span
                    className={cn(
                      'font-semibold',
                      lastHealthCheck.reachable ? 'text-[#4ADE80]' : 'text-tf-secondary-text',
                    )}
                  >
                    {lastHealthCheck.reachable
                      ? `Online • GET ${lastHealthCheck.endpointUsed} (${lastHealthCheck.latencyMs}ms)`
                      : `Unavailable • ${lastHealthCheck.errorType?.toUpperCase() ?? 'ERROR'}`}
                  </span>
                  {lastHealthCheck.status && (
                    <Badge tone={lastHealthCheck.status === 'healthy' ? 'green' : 'orange'}>
                      {lastHealthCheck.status}
                    </Badge>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-[#A1A1AA]">{lastHealthCheck.message}</p>

                {lastHealthCheck.reachable && (
                  <div className="mt-2.5 grid grid-cols-2 gap-2 border-t border-slate-700/35 pt-2.5 font-mono text-[10px]">
                    {lastHealthCheck.service && (
                      <div>
                        <span className="text-slate-500">service:</span>{' '}
                        <span className="text-[#FFFFFF]">{lastHealthCheck.service}</span>
                      </div>
                    )}
                    {lastHealthCheck.version && (
                      <div>
                        <span className="text-slate-500">version:</span>{' '}
                        <span className="text-[#FFFFFF]">{lastHealthCheck.version}</span>
                      </div>
                    )}
                    {lastHealthCheck.storageMode && (
                      <div>
                        <span className="text-slate-500">storage:</span>{' '}
                        <span className="text-[#FFFFFF]">{lastHealthCheck.storageMode}</span>
                      </div>
                    )}
                    {lastHealthCheck.dataSource && (
                      <div>
                        <span className="text-slate-500">source:</span>{' '}
                        <span className="text-[#FFFFFF]">{lastHealthCheck.dataSource}</span>
                      </div>
                    )}
                    {typeof lastHealthCheck.authEnabled === 'boolean' && (
                      <div>
                        <span className="text-slate-500">authEnabled:</span>{' '}
                        <span className="text-[#FFFFFF]">{String(lastHealthCheck.authEnabled)}</span>
                      </div>
                    )}
                    {lastHealthCheck.environment && (
                      <div>
                        <span className="text-slate-500">env:</span>{' '}
                        <span className="text-[#FFFFFF]">{lastHealthCheck.environment}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </SurfaceCard>

        {/* Theme & Dashboard preferences */}
        <SurfaceCard
          title="Theme & Dashboard Preferences"
          subtitle="Personalize accent color, card density, and polling cadence"
          action={<Palette className="h-4 w-4 text-tf-primary" />}
        >
          <div className="space-y-4">
            <div className="space-y-2 text-xs">
              <p className="font-medium text-[#A1A1AA]">Accent Palette</p>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                {THEME_LIST.map((opt) => {
                  const isActive = preferences.accentTheme === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      aria-pressed={isActive}
                      onClick={() => {
                        updatePreferences({ accentTheme: opt.id });
                        showToast('success', `${opt.label} theme applied immediately.`);
                      }}
                      className={cn(
                        'flex flex-col items-start gap-2 rounded-xl border p-3 text-left transition',
                        isActive
                          ? 'border-tf-primary bg-tf-primary/15 text-[#FFFFFF] shadow-[0_0_20px_-10px_var(--tf-accent-glow)]'
                          : 'border-white/10 bg-[#0A0A0A] text-[#A1A1AA] hover:border-white/25 hover:text-[#FFFFFF]',
                      )}
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <span
                          className="h-4 w-7 rounded-full border border-white/15"
                          style={{ background: opt.swatchStyle }}
                          aria-hidden="true"
                        />
                        {isActive && (
                          <Check className="h-3.5 w-3.5 text-tf-primary" aria-hidden="true" />
                        )}
                      </div>
                      <span className="text-[11px] font-semibold">{opt.label}</span>
                      <span className="text-[10px] leading-snug text-[#A1A1AA]">
                        {opt.description}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1.5 text-xs">
                <span className="font-medium text-[#A1A1AA]">Card Density</span>
                <select
                  value={preferences.density}
                  onChange={(e) =>
                    updatePreferences({ density: e.target.value as 'comfortable' | 'compact' })
                  }
                  className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF]"
                >
                  <option value="comfortable">Comfortable</option>
                  <option value="compact">Compact</option>
                </select>
              </label>

              <label className="block space-y-1.5 text-xs">
                <span className="font-medium text-[#A1A1AA]">Default Time Range</span>
                <select
                  value={preferences.defaultTimeRange}
                  onChange={(e) =>
                    updatePreferences({ defaultTimeRange: e.target.value as TimeRange })
                  }
                  className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF]"
                >
                  <option value="24h">Last 24 Hours</option>
                  <option value="7d">Last 7 Days</option>
                  <option value="30d">Last 30 Days</option>
                  <option value="90d">Last 90 Days</option>
                </select>
              </label>
            </div>

            <label className="block space-y-1.5 text-xs">
              <span className="font-medium text-[#A1A1AA]">Auto-Refresh Interval (Polling)</span>
              <select
                value={preferences.autoRefreshSeconds}
                onChange={(e) =>
                  updatePreferences({
                    autoRefreshSeconds: Number(e.target.value) as 0 | 15 | 30 | 60,
                  })
                }
                className="w-full rounded-xl border border-slate-700/60 bg-[#0A0A0A] px-3 py-2 text-xs text-[#FFFFFF]"
              >
                <option value={0}>Manual only</option>
                <option value={15}>Every 15 seconds</option>
                <option value={30}>Every 30 seconds</option>
                <option value={60}>Every 60 seconds</option>
              </select>
            </label>

            <ToggleRow
              label="Show Demo Data Banner"
              description="Displays a clear transparency banner whenever local mock datasets are active."
              checked={preferences.showDemoBanner}
              onChange={(checked) => updatePreferences({ showDemoBanner: checked })}
            />
          </div>
        </SurfaceCard>

        {/* Notification preferences */}
        <SurfaceCard
          title="Notification Preferences"
          subtitle="Configure incident escalation and budget threshold warnings"
          action={<Bell className="h-4 w-4 text-[#F59E0B]" />}
        >
          <div className="space-y-3">
            <ToggleRow
              label="Critical System Alerts"
              description="Highlight outage and critical provider degradation alerts immediately."
              checked={preferences.notifyCriticalAlerts}
              onChange={(checked) => updatePreferences({ notifyCriticalAlerts: checked })}
            />
            <ToggleRow
              label="API Loop Detection Alerts"
              description="Notify whenever a confirmed loop or repeated-request burst is flagged."
              checked={preferences.notifyLoopDetection}
              onChange={(checked) => updatePreferences({ notifyLoopDetection: checked })}
            />
            <ToggleRow
              label="Budget Utilization Warning"
              description={`Trigger warning when expenditure exceeds ${preferences.budgetAlertPercent}% of monthly budget.`}
              checked={preferences.notifyBudgetThreshold}
              onChange={(checked) => updatePreferences({ notifyBudgetThreshold: checked })}
            />

            <div className="rounded-xl border border-slate-700/35 bg-[#0A0A0A]/70 p-3.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-medium text-[#FFFFFF]">Budget Alert Threshold</span>
                <span className="font-mono text-[#FBBF24]">{preferences.budgetAlertPercent}%</span>
              </div>
              <input
                type="range"
                min={50}
                max={95}
                step={5}
                value={preferences.budgetAlertPercent}
                onChange={(e) =>
                  updatePreferences({ budgetAlertPercent: Number(e.target.value) })
                }
                aria-label="Budget alert threshold percentage"
                className="mt-2.5 w-full accent-[var(--tf-accent-primary)]"
              />
              {errors.budgetAlertPercent && (
                <p className="mt-1 text-[11px] text-tf-secondary-text">{errors.budgetAlertPercent}</p>
              )}
            </div>

            <ToggleRow
              label="Daily Email Digest"
              description="Receive a summary of token consumption, spend, and resolved loops."
              checked={preferences.notifyEmailDigest}
              onChange={(checked) => updatePreferences({ notifyEmailDigest: checked })}
            />
          </div>
        </SurfaceCard>
      </div>

      {/* Explicit Save & Reset actions */}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <button
          type="button"
          onClick={handleReset}
          className="inline-flex items-center gap-2 rounded-xl border border-slate-700/70 bg-[#111111] px-4 py-2 text-xs font-medium text-[#A1A1AA] transition hover:border-[#F59E0B]/40 hover:text-[#FFFFFF]"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          Reset Preferences to Default
        </button>
        <button
          type="button"
          onClick={handleSaveForm}
          className="tf-btn-gradient inline-flex items-center gap-2 rounded-xl px-5 py-2 text-xs font-semibold text-white"
        >
          <Save className="h-3.5 w-3.5" />
          Save Settings
        </button>
      </div>
    </div>
  );
}
