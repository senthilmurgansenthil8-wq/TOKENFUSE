import type { ReactNode } from 'react';
import { cn } from '@/utils/cn';
import type {
  AlertSeverity,
  HealthStatus,
  LoopClassification,
  LoopStatus,
  RequestStatus,
} from '@/types/api';

type BadgeTone = 'purple' | 'cyan' | 'green' | 'orange' | 'red' | 'slate';

const TONE_MAP: Record<BadgeTone, string> = {
  purple: 'bg-[#00A3FE]/15 text-[#7DD3FC] border-[#00A3FE]/35',
  cyan: 'bg-[#00A3FE]/12 text-[#00A3FE] border-[#00A3FE]/35',
  green: 'bg-[#22C55E]/12 text-[#4ADE80] border-[#22C55E]/35',
  orange: 'bg-[#F59E0B]/12 text-[#FCD34D] border-[#F59E0B]/35',
  red: 'bg-[#FF2E88]/15 text-[#FF6EB0] border-[#FF2E88]/40',
  slate: 'bg-[#171717] text-[#A1A1AA] border-white/12',
};

export function Badge({
  children,
  tone = 'slate',
  dot = false,
  className,
}: {
  children: ReactNode;
  tone?: BadgeTone;
  dot?: boolean;
  className?: string;
}) {
  const dotColor: Record<BadgeTone, string> = {
    purple: 'bg-[#00A3FE]',
    cyan: 'bg-[#00A3FE]',
    green: 'bg-[#22C55E]',
    orange: 'bg-[#F59E0B]',
    red: 'bg-[#FF2E88]',
    slate: 'bg-[#A1A1AA]',
  };

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-medium',
        TONE_MAP[tone],
        className,
      )}
    >
      {dot && <span className={cn('h-1.5 w-1.5 rounded-full', dotColor[tone])} />}
      {children}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: AlertSeverity }) {
  const map: Record<AlertSeverity, { label: string; tone: BadgeTone }> = {
    critical: { label: 'Critical', tone: 'red' },
    high: { label: 'High', tone: 'orange' },
    medium: { label: 'Medium', tone: 'purple' },
    low: { label: 'Low', tone: 'cyan' },
  };
  const cfg = map[severity];
  return (
    <Badge tone={cfg.tone} dot>
      {cfg.label}
    </Badge>
  );
}

export function RequestStatusBadge({ status }: { status: RequestStatus }) {
  const map: Record<RequestStatus, { label: string; tone: BadgeTone }> = {
    success: { label: 'Success', tone: 'green' },
    failed: { label: 'Failed', tone: 'red' },
    pending: { label: 'Pending', tone: 'cyan' },
    rate_limited: { label: 'Rate Limited', tone: 'orange' },
  };
  const cfg = map[status];
  return (
    <Badge tone={cfg.tone} dot>
      {cfg.label}
    </Badge>
  );
}

export function LoopClassificationBadge({ classification }: { classification: LoopClassification }) {
  if (classification === 'confirmed_loop') {
    return (
      <Badge tone="red" dot>
        Confirmed Loop
      </Badge>
    );
  }
  return (
    <Badge tone="orange" dot>
      Suspected Pattern
    </Badge>
  );
}

export function LoopStatusBadge({ status }: { status: LoopStatus }) {
  const map: Record<LoopStatus, { label: string; tone: BadgeTone }> = {
    active: { label: 'Active', tone: 'red' },
    investigating: { label: 'Investigating', tone: 'orange' },
    resolved: { label: 'Resolved', tone: 'green' },
  };
  const cfg = map[status];
  return <Badge tone={cfg.tone}>{cfg.label}</Badge>;
}

export function HealthBadge({ status }: { status: HealthStatus }) {
  const map: Record<HealthStatus, { label: string; tone: BadgeTone }> = {
    healthy: { label: 'Operational', tone: 'green' },
    degraded: { label: 'Degraded', tone: 'orange' },
    critical: { label: 'Critical', tone: 'red' },
  };
  const cfg = map[status];
  return (
    <Badge tone={cfg.tone} dot>
      {cfg.label}
    </Badge>
  );
}
