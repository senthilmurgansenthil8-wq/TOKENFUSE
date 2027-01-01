import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/contexts/AuthContext';
import { pingBackendHealth, setApiBaseUrl } from '@/services/apiClient';
import { ENV_CONFIG, resolveMockDataMode } from '@/services/config';
import { telemetrySocket } from '@/services/socketService';
import { telemetryService } from '@/services/telemetryService';
import {
  applyThemeToDocument,
  DEFAULT_THEME_ID,
  getThemePalette,
  normalizeThemeId,
  type ThemePalette,
} from '@/utils/theme';
import type {
  BackendHealthDetails,
  ConnectionState,
  LoopStatus,
  TimeRange,
  UserPreferences,
} from '@/types/api';

const PREFS_STORAGE_KEY = 'tokenfuse.preferences.v1';

const DEFAULT_PREFERENCES: UserPreferences = {
  displayName: '',
  email: '',
  organization: 'TokenFuse Labs',
  role: 'Platform Engineer',
  accentTheme: DEFAULT_THEME_ID,
  density: 'comfortable',
  autoRefreshSeconds: 30,
  defaultTimeRange: '24h',
  showDemoBanner: true,
  notifyCriticalAlerts: true,
  notifyLoopDetection: true,
  notifyBudgetThreshold: true,
  budgetAlertPercent: 75,
  notifyEmailDigest: false,
  useMockDataOverride: null,
};

function loadPreferences(): UserPreferences {
  try {
    const raw = localStorage.getItem(PREFS_STORAGE_KEY);
    if (!raw) return DEFAULT_PREFERENCES;
    const parsed = JSON.parse(raw) as Partial<UserPreferences>;
    return {
      ...DEFAULT_PREFERENCES,
      ...parsed,
      accentTheme: normalizeThemeId(parsed.accentTheme),
    };
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

interface AlertOverride {
  read?: boolean;
  acknowledged?: boolean;
}

interface AppStateContextValue {
  timeRange: TimeRange;
  setTimeRange: (range: TimeRange) => void;
  globalSearch: string;
  setGlobalSearch: (value: string) => void;
  preferences: UserPreferences;
  themePalette: ThemePalette;
  updatePreferences: (patch: Partial<UserPreferences>) => void;
  resetPreferences: () => void;
  useMockData: boolean;
  connectionState: ConnectionState;
  socketStatus: 'connected' | 'disconnected' | 'error';
  refreshModeLabel: string;
  lastHealthCheck: BackendHealthDetails | null;
  checkBackendConnection: () => Promise<void>;
  isCheckingBackend: boolean;
  alertOverrides: Record<string, AlertOverride>;
  toggleAlertRead: (id: string, currentRead: boolean) => void;
  acknowledgeAlert: (id: string) => void;
  markAllAlertsRead: (ids: string[]) => void;
  loopStatusOverrides: Record<string, LoopStatus>;
  setLoopStatus: (id: string, status: LoopStatus) => void;
}

const AppStateContext = createContext<AppStateContextValue | null>(null);

export function AppStateProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [preferences, setPreferences] = useState<UserPreferences>(loadPreferences);
  const [timeRange, setTimeRange] = useState<TimeRange>(() => loadPreferences().defaultTimeRange);
  const [globalSearch, setGlobalSearch] = useState('');
  const [socketStatus, setSocketStatus] = useState<'connected' | 'disconnected' | 'error'>('disconnected');
  const [isCheckingBackend, setIsCheckingBackend] = useState(false);
  const [lastHealthCheck, setLastHealthCheck] = useState<BackendHealthDetails | null>(null);
  const [alertOverrides, setAlertOverrides] = useState<Record<string, AlertOverride>>({});
  const [loopStatusOverrides, setLoopStatusOverrides] = useState<Record<string, LoopStatus>>({});

  const useMockData = resolveMockDataMode(
    import.meta.env.PROD,
    preferences.useMockDataOverride,
    ENV_CONFIG.useMockDataDefault,
  );

  useEffect(() => {
    try {
      localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(preferences));
    } catch {
      // Ignore storage quota errors in restricted contexts
    }
    applyThemeToDocument(preferences.accentTheme);
    document.documentElement.setAttribute('data-density', preferences.density);
    setApiBaseUrl(preferences.apiBaseUrlOverride || ENV_CONFIG.apiBaseUrl);
  }, [preferences]);

  const checkBackendConnection = useCallback(async () => {
    setIsCheckingBackend(true);
    try {
      const result = await pingBackendHealth();
      setLastHealthCheck(result);
    } finally {
      setIsCheckingBackend(false);
    }
  }, []);

  useEffect(() => {
    if (useMockData || !ENV_CONFIG.enableSocket) {
      setSocketStatus('disconnected');
      return;
    }
    const cleanup = telemetrySocket.connect(
      (status) => setSocketStatus(status),
      (event) => {
        if (event.type === 'metrics:tick' || event.type === 'request:completed') {
          void queryClient.invalidateQueries({ queryKey: ['telemetry'] });
        } else if (event.type === 'alert:new') {
          void queryClient.invalidateQueries({ queryKey: ['telemetry', 'alerts'] });
          void queryClient.invalidateQueries({ queryKey: ['telemetry', 'summary'] });
        } else if (event.type === 'loop:detected') {
          void queryClient.invalidateQueries({ queryKey: ['telemetry', 'loops'] });
          void queryClient.invalidateQueries({ queryKey: ['telemetry', 'summary'] });
        }
      },
    );
    return cleanup;
  }, [useMockData, queryClient]);

  const connectionState: ConnectionState = useMemo(() => {
    if (useMockData) return 'mock';
    if (lastHealthCheck?.reachable || socketStatus === 'connected') return 'connected';
    if (lastHealthCheck && !lastHealthCheck.reachable) return 'disconnected';
    return 'degraded';
  }, [useMockData, lastHealthCheck, socketStatus]);

  const updatePreferences = useCallback((patch: Partial<UserPreferences>) => {
    setPreferences((prev) => {
      const next: UserPreferences = {
        ...prev,
        ...patch,
        accentTheme:
          patch.accentTheme !== undefined
            ? normalizeThemeId(patch.accentTheme)
            : prev.accentTheme,
      };
      if (patch.accentTheme !== undefined) {
        applyThemeToDocument(next.accentTheme);
      }
      try {
        localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  }, []);

  const resetPreferences = useCallback(() => {
    applyThemeToDocument(DEFAULT_PREFERENCES.accentTheme);
    setPreferences(DEFAULT_PREFERENCES);
    setTimeRange(DEFAULT_PREFERENCES.defaultTimeRange);
  }, []);

  const themePalette = useMemo(
    () => getThemePalette(preferences.accentTheme),
    [preferences.accentTheme],
  );

  const refreshModeLabel = useMemo(() => {
    if (!useMockData && ENV_CONFIG.enableSocket && socketStatus === 'connected') {
      return 'Live Socket.IO stream connected';
    }
    if (preferences.autoRefreshSeconds > 0) {
      return `Polling every ${preferences.autoRefreshSeconds}s`;
    }
    return 'Manual refresh only';
  }, [useMockData, socketStatus, preferences.autoRefreshSeconds]);

  const toggleAlertRead = useCallback((id: string, currentRead: boolean) => {
    const nextRead = !currentRead;
    setAlertOverrides((prev) => ({
      ...prev,
      [id]: { ...prev[id], read: nextRead },
    }));
    void telemetryService.updateAlertFlags(id, { read: nextRead }, useMockData).catch(() => {
      // Keep local UI responsive; backend sync errors surface via query banner
    });
  }, [useMockData]);

  const acknowledgeAlert = useCallback((id: string) => {
    setAlertOverrides((prev) => ({
      ...prev,
      [id]: { ...prev[id], read: true, acknowledged: true },
    }));
    void telemetryService.updateAlertFlags(id, { read: true, acknowledged: true }, useMockData).catch(() => {});
  }, [useMockData]);

  const markAllAlertsRead = useCallback((ids: string[]) => {
    setAlertOverrides((prev) => {
      const next = { ...prev };
      for (const id of ids) {
        next[id] = { ...next[id], read: true };
      }
      return next;
    });
  }, []);

  const setLoopStatus = useCallback((id: string, status: LoopStatus) => {
    setLoopStatusOverrides((prev) => ({ ...prev, [id]: status }));
    void telemetryService.updateLoopStatus(id, status, useMockData).catch(() => {});
  }, [useMockData]);

  const resolvedPreferences = useMemo<UserPreferences>(() => {
    const customName = preferences.displayName.trim();
    const customEmail = preferences.email.trim();
    const isLegacyDefaultName = customName === 'Alex Morgan';
    const isLegacyDefaultEmail = customEmail === 'alex.morgan@tokenfuse.ai';
    return {
      ...preferences,
      displayName: (!isLegacyDefaultName && customName) || user?.username || 'User',
      email: (!isLegacyDefaultEmail && customEmail) || user?.email || '',
    };
  }, [preferences, user?.username, user?.email]);

  const value = useMemo<AppStateContextValue>(
    () => ({
      timeRange,
      setTimeRange,
      globalSearch,
      setGlobalSearch,
      preferences: resolvedPreferences,
      themePalette,
      updatePreferences,
      resetPreferences,
      useMockData,
      connectionState,
      socketStatus,
      refreshModeLabel,
      lastHealthCheck,
      checkBackendConnection,
      isCheckingBackend,
      alertOverrides,
      toggleAlertRead,
      acknowledgeAlert,
      markAllAlertsRead,
      loopStatusOverrides,
      setLoopStatus,
    }),
    [
      timeRange,
      globalSearch,
      resolvedPreferences,
      themePalette,
      updatePreferences,
      resetPreferences,
      useMockData,
      connectionState,
      socketStatus,
      refreshModeLabel,
      lastHealthCheck,
      checkBackendConnection,
      isCheckingBackend,
      alertOverrides,
      toggleAlertRead,
      acknowledgeAlert,
      markAllAlertsRead,
      loopStatusOverrides,
      setLoopStatus,
    ],
  );

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>;
}

export function useAppState(): AppStateContextValue {
  const ctx = useContext(AppStateContext);
  if (!ctx) {
    throw new Error('useAppState must be used inside AppStateProvider');
  }
  return ctx;
}
