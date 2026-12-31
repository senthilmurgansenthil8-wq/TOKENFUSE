import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Bell,
  CheckCheck,
  Database,
  LogOut,
  Menu,
  Radio,
  Settings,
  User,
  WifiOff,
} from 'lucide-react';
import { useAppState } from '@/hooks/useAppState';
import { useAuth } from '@/contexts/AuthContext';
import { SeverityBadge } from '@/components/cards/Badge';
import { GlobalSearchBox } from './GlobalSearchBox';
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
    setGlobalSearch,
    connectionState,
    preferences,
    markAllAlertsRead,
    toggleAlertRead,
    checkBackendConnection,
    isCheckingBackend,
  } = useAppState();
  const { authRequired, user: authUser, logout } = useAuth();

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
      cls: 'border-tf-primary/40 bg-tf-primary/10 text-tf-primary',
    },
    disconnected: {
      icon: WifiOff,
      label: 'API Offline',
      cls: 'border-tf-secondary/45 bg-tf-secondary/12 text-tf-secondary-text',
    },
  }[connectionState];

  const ConnIcon = connectionChip.icon;

  return (
    <header className="tf-navbar-glass sticky top-0 z-20 flex h-16 items-center justify-between gap-3 px-4 sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="rounded-lg border border-white/12 bg-[#111111] p-2 text-[#A1A1AA] transition hover:border-tf-primary/50 hover:text-white lg:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>

        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-white sm:text-base">{pageTitle}</p>
        </div>
      </div>

      {/* Global search with live observed models, providers, pages & requests */}
      <GlobalSearchBox className="hidden max-w-md flex-1 md:block" />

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
          <ConnIcon className={cn('h-3 w-3', isCheckingBackend ? 'animate-pulse' : connectionState === 'connected' && 'tf-live-dot')} />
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
            className="relative flex h-9 w-9 items-center justify-center rounded-xl border border-white/12 bg-[#111111] text-[#A1A1AA] transition hover:border-tf-primary/50 hover:text-white"
          >
            <Bell className="h-4 w-4" />
            {unreadCount > 0 && (
              <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-tf-secondary px-1 font-mono text-[9px] font-bold text-white shadow-[0_0_12px_var(--tf-secondary-glow)]">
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
                    className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[10px] font-medium text-tf-primary transition hover:bg-tf-primary/10"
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
                  className="block rounded-lg py-1.5 text-xs font-medium text-tf-primary transition hover:bg-tf-primary/10"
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
            className="flex items-center gap-2.5 rounded-xl border border-white/12 bg-[#111111] py-1.5 pl-1.5 pr-2.5 transition hover:border-tf-primary/50"
          >
            <div className="tf-brand-mark flex h-7 w-7 items-center justify-center rounded-lg text-[11px] font-bold text-white">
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
                <p className="mt-1 text-[10px] font-medium text-tf-primary">{preferences.organization}</p>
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
                    if (authRequired) {
                      logout();
                    } else {
                      navigate('/');
                    }
                  }}
                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs text-[#A1A1AA] transition hover:bg-[#171717] hover:text-white"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  {authRequired ? `Sign Out (${authUser?.username ?? 'user'})` : 'Return to Dashboard'}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
