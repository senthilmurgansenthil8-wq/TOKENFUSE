import {
  Activity,
  Bell,
  Bot,
  Coins,
  Cpu,
  GitCompareArrows,
  LayoutDashboard,
  MessageSquare,
  Repeat2,
  Settings,
  ShieldCheck,
  Wallet,
  type LucideIcon,
} from 'lucide-react';

export interface NavItem {
  path: string;
  label: string;
  subtitle: string;
  icon: LucideIcon;
  badgeKey?: 'alerts' | 'loops';
}

export const NAV_ITEMS: NavItem[] = [
  {
    path: '/',
    label: 'Dashboard',
    subtitle: 'Live backend metrics, token throughput, provider usage, cost & system health',
    icon: LayoutDashboard,
  },
  {
    path: '/chat',
    label: 'AI Chat',
    subtitle: 'Interactive AI chat workspace routed through POST /api/v1/chat',
    icon: MessageSquare,
  },
  {
    path: '/monitoring',
    label: 'Request Monitor',
    subtitle: 'Request history, status, tokens, cost, latency, and trace inspection',
    icon: Activity,
  },
  {
    path: '/tokens',
    label: 'Token Analytics',
    subtitle: 'Input vs output tokens, model share, and provider throughput',
    icon: Cpu,
  },
  {
    path: '/costs',
    label: 'Cost Analytics',
    subtitle: 'Authoritative backend-reported expenditure trends and breakdown',
    icon: Coins,
  },
  {
    path: '/budget',
    label: 'Budget',
    subtitle: 'Configure token budget limits, track utilization, and review budget alerts',
    icon: Wallet,
  },
  {
    path: '/loops',
    label: 'Loop Detection',
    subtitle: 'Confirmed API loops versus suspected repeated-request patterns',
    icon: Repeat2,
    badgeKey: 'loops',
  },
  {
    path: '/protection',
    label: 'Protection',
    subtitle: 'Runtime protection status, policies, and backend verification state',
    icon: ShieldCheck,
  },
  {
    path: '/comparison',
    label: 'Before vs After',
    subtitle: 'Workload impact comparison & savings calculator (demo/manual only)',
    icon: GitCompareArrows,
  },
  {
    path: '/alerts',
    label: 'Alerts',
    subtitle: 'Prioritized incidents, thresholds, acknowledgements, and history',
    icon: Bell,
    badgeKey: 'alerts',
  },
  {
    path: '/agent',
    label: 'Autonomous Agent',
    subtitle: 'Plan and execute autonomous agent tasks via POST /api/v1/agent/runs',
    icon: Bot,
  },
  {
    path: '/settings',
    label: 'Settings',
    subtitle: 'Backend URL, session API key, GET /health check, theme & preferences',
    icon: Settings,
  },
];
