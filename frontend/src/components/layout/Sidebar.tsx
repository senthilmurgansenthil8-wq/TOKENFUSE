import { useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import { Database, Radio, WifiOff, X, Zap } from 'lucide-react';
import { NAV_ITEMS } from './navItems';
import { useAppState } from '@/hooks/useAppState';
import { cn } from '@/utils/cn';

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  unreadAlertsCount: number;
  activeLoopsCount: number;
}

export function Sidebar({
  mobileOpen,
  onCloseMobile,
  unreadAlertsCount,
  activeLoopsCount,
}: SidebarProps) {
  const { connectionState, useMockData } = useAppState();

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseMobile();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileOpen, onCloseMobile]);

  const statusMeta = {
    mock: {
      icon: Database,
      label: 'Demo Preview',
      detail: 'Opt-in mock data active',
      color: 'text-[#FCD34D]',
      bg: 'bg-[#F59E0B]/10 border-[#F59E0B]/30',
    },
    connected: {
      icon: Radio,
      label: 'Backend Online',
      detail: 'GET /health verified',
      color: 'text-[#4ADE80]',
      bg: 'bg-[#22C55E]/10 border-[#22C55E]/30',
    },
    degraded: {
      icon: Radio,
      label: 'Live Mode',
      detail: 'Health check pending',
      color: 'text-[#00A3FE]',
      bg: 'bg-[#00A3FE]/10 border-[#00A3FE]/30',
    },
    disconnected: {
      icon: WifiOff,
      label: 'Disconnected',
      detail: 'Backend unreachable',
      color: 'text-[#FF2E88]',
      bg: 'bg-[#FF2E88]/10 border-[#FF2E88]/35',
    },
  }[connectionState];

  const StatusIcon = statusMeta.icon;

  const sidebarContent = (
    <div className="flex h-full flex-col border-r border-white/10 bg-[#0A0A0A]">
      {/* Brand header */}
      <div className="flex h-16 shrink-0 items-center justify-between border-b border-white/8 px-5">
        <NavLink to="/" onClick={onCloseMobile} className="group flex items-center gap-3">
          <div className="relative flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-[#00A3FE] to-[#FF2E88] shadow-[0_0_24px_-6px_rgba(0,163,254,0.75)] transition-transform group-hover:scale-105">
            <Zap className="h-5 w-5 text-white" strokeWidth={2.4} />
          </div>
          <div className="leading-tight">
            <span className="block text-[15px] font-bold tracking-[0.08em] text-white">
              TOKEN<span className="text-[#00A3FE]">FUSE</span>
            </span>
            <span className="block text-[10px] font-medium uppercase tracking-widest text-[#A1A1AA]">
              AI Gateway
            </span>
          </div>
        </NavLink>

        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="Close navigation menu"
          className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-[#171717] hover:text-white lg:hidden"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4" aria-label="Primary Navigation">
        <p className="mb-2 px-3 text-[10px] font-semibold uppercase tracking-[0.16em] text-zinc-500">
          Platform
        </p>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const badgeCount =
            item.badgeKey === 'alerts'
              ? unreadAlertsCount
              : item.badgeKey === 'loops'
                ? activeLoopsCount
                : 0;

          return (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              onClick={onCloseMobile}
              className={({ isActive }) =>
                cn(
                  'group relative flex items-center gap-3 rounded-xl px-3 py-2 text-[13px] font-medium transition-all duration-150',
                  isActive
                    ? 'border border-[#00A3FE]/40 bg-gradient-to-r from-[#00A3FE]/18 via-[#00A3FE]/8 to-transparent text-white shadow-[0_0_20px_-10px_rgba(0,163,254,0.8)]'
                    : 'border border-transparent text-[#A1A1AA] hover:bg-[#171717] hover:text-white',
                )
              }
            >
              {({ isActive }) => (
                <>
                  {isActive && (
                    <span className="absolute bottom-1.5 left-0 top-1.5 w-[3px] rounded-r-full bg-gradient-to-b from-[#00A3FE] to-[#FF2E88]" />
                  )}
                  <Icon
                    className={cn(
                      'h-4 w-4 shrink-0 transition-colors',
                      isActive ? 'text-[#00A3FE]' : 'text-[#A1A1AA] group-hover:text-[#00A3FE]',
                    )}
                    aria-hidden="true"
                  />
                  <span className="truncate">{item.label}</span>
                  {badgeCount > 0 && (
                    <span
                      className={cn(
                        'ml-auto rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold tabular-nums',
                        item.badgeKey === 'loops'
                          ? 'border border-[#FF2E88]/40 bg-[#FF2E88]/15 text-[#FF6EB0]'
                          : 'border border-[#00A3FE]/40 bg-[#00A3FE]/15 text-[#7DD3FC]',
                      )}
                    >
                      {badgeCount}
                    </span>
                  )}
                </>
              )}
            </NavLink>
          );
        })}
      </nav>

      {/* Bottom connection card */}
      <div className="shrink-0 border-t border-white/8 p-3">
        <NavLink
          to="/settings"
          onClick={onCloseMobile}
          className={cn('block rounded-xl border p-3 transition hover:brightness-110', statusMeta.bg)}
        >
          <div className="flex items-center gap-2.5">
            <StatusIcon className={cn('h-4 w-4 shrink-0', statusMeta.color)} />
            <div className="min-w-0">
              <p className={cn('text-xs font-semibold', statusMeta.color)}>{statusMeta.label}</p>
              <p className="truncate text-[11px] text-[#A1A1AA]">{statusMeta.detail}</p>
            </div>
          </div>
          {useMockData && (
            <p className="mt-1.5 text-[10px] leading-snug text-[#FCD34D]/80">
              Mock data is NOT live telemetry.
            </p>
          )}
        </NavLink>
      </div>
    </div>
  );

  return (
    <>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 lg:block">{sidebarContent}</aside>

      {mobileOpen && (
        <div
          className="fixed inset-0 z-50 lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Navigation menu"
        >
          <button
            type="button"
            aria-label="Close overlay"
            onClick={onCloseMobile}
            className="fixed inset-0 bg-black/80 backdrop-blur-sm"
          />
          <aside className="fixed inset-y-0 left-0 w-72 max-w-[85vw] shadow-2xl shadow-black">
            {sidebarContent}
          </aside>
        </div>
      )}
    </>
  );
}
