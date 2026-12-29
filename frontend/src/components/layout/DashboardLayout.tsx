import { useMemo, useState } from 'react';
import { Link, Outlet, useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { Info } from 'lucide-react';
import { Sidebar } from './Sidebar';
import { TopNavbar } from './TopNavbar';
import { TimeRangeSelector } from './TimeRangeSelector';
import { HolographicBackground } from './HolographicBackground';
import { GlobalSearchBox } from './GlobalSearchBox';
import { NAV_ITEMS } from './navItems';
import { useAppState } from '@/hooks/useAppState';
import { useAlerts, useLoops } from '@/hooks/useTelemetry';

const HIDE_TIMERANGE_ROUTES = ['/settings', '/comparison', '/protection', '/chat'];

export function DashboardLayout() {
  const location = useLocation();
  const queryClient = useQueryClient();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const {
    useMockData,
    preferences,
    alertOverrides,
    loopStatusOverrides,
  } = useAppState();

  const alertsQuery = useAlerts();
  const loopsQuery = useLoops();

  const currentNav =
    NAV_ITEMS.find((item) => item.path === location.pathname) ?? NAV_ITEMS[0];

  const effectiveAlerts = useMemo(() => {
    const raw = alertsQuery.data?.data.alerts ?? [];
    return raw.map((a) => ({
      ...a,
      read: alertOverrides[a.id]?.read ?? a.read,
      acknowledged: alertOverrides[a.id]?.acknowledged ?? a.acknowledged,
    }));
  }, [alertsQuery.data, alertOverrides]);

  const unreadAlertsCount = effectiveAlerts.filter((a) => !a.read).length;

  const activeLoopsCount = useMemo(() => {
    const raw = loopsQuery.data?.data.events ?? [];
    return raw.filter((e) => (loopStatusOverrides[e.id] ?? e.status) === 'active').length;
  }, [loopsQuery.data, loopStatusOverrides]);

  const handleRefresh = async () => {
    setIsRefreshing(true);
    try {
      await queryClient.invalidateQueries({ queryKey: ['telemetry'] });
    } finally {
      setTimeout(() => setIsRefreshing(false), 350);
    }
  };

  return (
    <div className="relative min-h-screen text-white">
      <HolographicBackground />

      <Sidebar
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        unreadAlertsCount={unreadAlertsCount}
        activeLoopsCount={activeLoopsCount}
      />

      <div className="relative z-10 flex min-h-screen flex-col lg:pl-64">
        <TopNavbar
          pageTitle={currentNav.label}
          onOpenMobileMenu={() => setMobileOpen(true)}
          alerts={effectiveAlerts}
          unreadCount={unreadAlertsCount}
        />

        <main className="mx-auto w-full max-w-[1440px] flex-1 space-y-6 px-4 py-6 sm:px-6">
          {/* Opt-in demo transparency banner */}
          {useMockData && preferences.showDemoBanner && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#F59E0B]/35 bg-[#F59E0B]/10 px-4 py-2.5 text-xs">
              <div className="flex items-center gap-2.5 text-[#FCD34D]">
                <Info className="h-4 w-4 shrink-0" />
                <span>
                  <strong className="font-semibold">DEMO DATA Active (Not Real Metrics):</strong>{' '}
                  Showing opt-in mock telemetry for UI preview. Switch to Live Mode in Settings to
                  query the real FastAPI backend.
                </span>
              </div>
              <Link
                to="/settings"
                className="shrink-0 rounded-lg border border-[#F59E0B]/40 bg-[#F59E0B]/15 px-2.5 py-1 text-[11px] font-medium text-[#FCD34D] transition hover:bg-[#F59E0B]/25"
              >
                Switch to Live API
              </Link>
            </div>
          )}

          {/* Mobile search input */}
          <GlobalSearchBox className="md:hidden" />

          {/* Page header + time range */}
          <div className="tf-surface tf-hud-corners flex flex-col gap-4 rounded-2xl px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="mb-1 inline-flex items-center gap-2 font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-tf-primary">
                <span className="tf-live-dot h-1.5 w-1.5 rounded-full bg-tf-primary" />
                TOKENFUSE // AI COMMAND CENTER
              </p>
              <h1 className="text-xl font-bold tracking-tight text-white sm:text-2xl">
                {currentNav.label}
              </h1>
              <p className="mt-1 text-xs text-[#A1A1AA] sm:text-sm">{currentNav.subtitle}</p>
            </div>

            {!HIDE_TIMERANGE_ROUTES.includes(location.pathname) && (
              <TimeRangeSelector onRefresh={handleRefresh} isRefreshing={isRefreshing} />
            )}
          </div>

          <div key={location.pathname} className="tf-fade-in">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
