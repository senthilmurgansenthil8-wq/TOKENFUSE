import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Bell,
  CheckCheck,
  Database,
  LogOut,
  Menu,
  Radio,
  Search,
  Settings,
  User,
  WifiOff,
  X,
} from 'lucide-react';
import { useAppState } from '@/hooks/useAppState';
import { SeverityBadge } from '@/components/cards/Badge';
import { formatRelativeTime } from '@/utils/format';
import { cn } from '@/utils/cn';
import type { SystemAlert } from '@/types/api';

interface TopNavbarProps {
  pageTitle: string;
  onOpenMobileMenu: () => void;
  alerts: SystemAlert[];
  unreadCount: number;
}

export function TopNavbar({
  pageTitle,
  onOpenMobileMenu,
  alerts,
  unreadCount,
}: TopNavbarProps) {
  const navigate = useNavigate();
  const {
    globalSearch,
    setGlobalSearch,
    connectionState,
    preferences,
    markAllAlertsRead,
    toggleAlertRead,
    checkBackendConnection,
    isCheckingBackend,
  } = useAppState();

  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const notifRef = useRef<HTMLDivElement>(null);
  const profileRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
      }
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) {
        setProfileOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const initials = preferences.displayName
    .split(' ')
    .filter(Boolean)
    .slice(0, 2)
    .map((n) => n[0]?.toUpperCase() ?? '')
    .join('');

  const connectionChip = {
    mock: {
      icon: Database,
      label: 'Demo Preview',
      cls: 'border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#FCD34D]',
    },
    connected: {
      icon: Radio,
      label: 'API Online',
      cls: 'border-[#22C55E]/35 bg-[#22C55E]/10 text-[#4ADE80]',
    },
    degraded: {
      icon: Radio,
      label: 'Check Health',
      cls: 'border-[#00A3FE]/40 bg-[#00A3FE]/10 text-[#00A3FE]',
    },
    disconnected: {
      icon: WifiOff,
      label: 'API Offline',
      cls: 'border-[#FF2E88]/40 bg-[#FF2E88]/12 text-[#FF6EB0]',
    },
  }[connectionState];

  const ConnIcon = connectionChip.icon;

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between gap-3 border-b border-white/10 bg-[#000000]/85 px-4 backdrop-blur-xl sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="rounded-lg border border-white/12 bg-[#111111] p-2 text-[#A1A1AA] transition hover:border-[#00A3FE]/50 hover:text-white lg:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>

        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-white sm:text-base">{pageTitle}</p>
        </div>
      </div>

      {/* Search bar */}
      <div className="relative hidden max-w-sm flex-1 md:block">
        <Search
          className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#A1A1AA]"
          aria-hidden="true"
        />
        <input
          type="search"
          value={globalSearch}
          onChange={(e) => setGlobalSearch(e.target.value)}
          placeholder="Search models, providers, traces, alerts…"
          aria-label="Global dashboard search"
          className="w-full rounded-xl border border-white/12 bg-[#0A0A0A] py-2 pl-9 pr-8 text-xs text-white placeholder:text-zinc-500 transition focus:border-[#00A3FE]/60 focus:bg-[#111111]"
        />
        {globalSearch && (
          <button
            type="button"
            onClick={() => setGlobalSearch('')}
            aria-label="Clear search"
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#A1A1AA] hover:text-white"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {/* Right actions */}
      <div className="flex shrink-0 items-center gap-2 sm:gap-3">
        <button
          type="button"
          onClick={() => void checkBackendConnection()}
          disabled={isCheckingBackend}
          title="Ping GET /health on the configured backend"
          className={cn(
            'hidden items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition hover:brightness-110 sm:inline-flex',
            connectionChip.cls,
          )}
        >
          <ConnIcon className={cn('h-3 w-3', isCheckingBackend && 'animate-pulse')} />
          <span>{isCheckingBackend ? 'Checking…' : connectionChip.label}</span>
        </button>

        {/* Notifications */}
        <div className="relative" ref={notifRef}>
          <button
            type="button"
            onClick={() => {
              setNotifOpen((prev) => !prev);
              setProfileOpen(false);
            }}
            aria-label={`Notifications (${unreadCount} unread)`}
            aria-expanded={notifOpen}
            className="relative flex h-9 w-9 items-center justify-center rounded-xl border border-white/12 bg-[#111111] text-[#A1A1AA] transition hover:border-[#00A3FE]/50 hover:text-white"
          >
            <Bell className="h-4 w-4" />
            {unreadCount > 0 && (
              <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[#FF2E88] px-1 font-mono text-[9px] font-bold text-white shadow-[0_0_12px_rgba(255,46,136,0.7)]">
                {unreadCount > 9 ? '9+' : unreadCount}
              </span>
            )}
          </button>

          {notifOpen && (
            <div className="absolute right-0 mt-2 w-80 max-w-[90vw] overflow-hidden rounded-2xl border border-white/12 bg-[#0A0A0A] shadow-2xl shadow-black">
              <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
                <div>
                  <h3 className="text-xs font-semibold text-white">System Notifications</h3>
                  <p className="text-[10px] text-[#A1A1AA]">{unreadCount} unread</p>
                </div>
                {unreadCount > 0 && (
                  <button
                    type="button"
                    onClick={() => markAllAlertsRead(alerts.map((a) => a.id))}
                    className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[10px] font-medium text-[#00A3FE] transition hover:bg-[#00A3FE]/10"
                  >
                    <CheckCheck className="h-3 w-3" />
                    Mark all read
                  </button>
                )}
              </div>

              <div className="max-h-72 divide-y divide-white/8 overflow-y-auto">
                {alerts.length === 0 ? (
                  <p className="px-4 py-6 text-center text-xs text-[#A1A1AA]">
                    No active alerts returned by backend.
                  </p>
                ) : (
                  alerts.slice(0, 5).map((alert) => (
                    <button
                      key={alert.id}
                      type="button"
                      onClick={() => {
                        if (!alert.read) toggleAlertRead(alert.id, alert.read);
                        setNotifOpen(false);
                        navigate('/alerts');
                      }}
                      className={cn(
                        'w-full px-4 py-3 text-left transition hover:bg-[#171717]',
                        !alert.read && 'bg-[#111111]',
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <SeverityBadge severity={alert.severity} />
                        <span className="text-[10px] text-[#A1A1AA]">
                          {formatRelativeTime(alert.timestamp)}
                        </span>
                      </div>
                      <p className="mt-1.5 text-xs font-medium text-white">{alert.title}</p>
                      <p className="mt-0.5 line-clamp-2 text-[11px] text-[#A1A1AA]">
                        {alert.description}
                      </p>
                    </button>
                  ))
                )}
              </div>

              <div className="border-t border-white/10 bg-[#000000] p-2 text-center">
                <Link
                  to="/alerts"
                  onClick={() => setNotifOpen(false)}
                  className="block rounded-lg py-1.5 text-xs font-medium text-[#00A3FE] transition hover:bg-[#00A3FE]/10"
                >
                  View all alerts
                </Link>
              </div>
            </div>
          )}
        </div>

        {/* User profile menu */}
        <div className="relative" ref={profileRef}>
          <button
            type="button"
            onClick={() => {
              setProfileOpen((prev) => !prev);
              setNotifOpen(false);
            }}
            aria-label="Open user menu"
            aria-expanded={profileOpen}
            className="flex items-center gap-2.5 rounded-xl border border-white/12 bg-[#111111] py-1.5 pl-1.5 pr-2.5 transition hover:border-[#00A3FE]/50"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-[#00A3FE] to-[#FF2E88] text-[11px] font-bold text-white">
              {initials || 'TF'}
            </div>
            <div className="hidden text-left leading-tight xl:block">
              <p className="text-xs font-semibold text-white">{preferences.displayName}</p>
              <p className="text-[10px] text-[#A1A1AA]">{preferences.role}</p>
            </div>
          </button>

          {profileOpen && (
            <div className="absolute right-0 mt-2 w-56 overflow-hidden rounded-2xl border border-white/12 bg-[#0A0A0A] shadow-2xl shadow-black">
              <div className="border-b border-white/10 px-4 py-3">
                <p className="text-xs font-semibold text-white">{preferences.displayName}</p>
                <p className="truncate text-[11px] text-[#A1A1AA]">{preferences.email}</p>
                <p className="mt-1 text-[10px] font-medium text-[#00A3FE]">{preferences.organization}</p>
              </div>
              <div className="p-1.5">
                <Link
                  to="/settings"
                  onClick={() => setProfileOpen(false)}
                  className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-white transition hover:bg-[#171717]"
                >
                  <User className="h-3.5 w-3.5 text-[#A1A1AA]" />
                  Profile &amp; API Settings
                </Link>
                <Link
                  to="/settings"
                  onClick={() => setProfileOpen(false)}
                  className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-white transition hover:bg-[#171717]"
                >
                  <Settings className="h-3.5 w-3.5 text-[#A1A1AA]" />
                  Preferences
                </Link>
                <button
                  type="button"
                  onClick={() => {
                    setProfileOpen(false);
                    setGlobalSearch('');
                    navigate('/');
                  }}
                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[#A1A1AA] transition hover:bg-[#171717] hover:text-white"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Return to Dashboard
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
