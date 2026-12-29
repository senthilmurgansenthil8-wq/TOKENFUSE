import { Check, Clock } from 'lucide-react';
import { SeverityBadge } from '@/components/cards/Badge';
import { cn } from '@/utils/cn';
import { formatRelativeTime, formatTimestamp } from '@/utils/format';
import type { AlertSeverity, SystemAlert } from '@/types/api';

const BORDER_BY_SEVERITY: Record<AlertSeverity, string> = {
  critical: 'border-l-tf-secondary',
  high: 'border-l-[#F59E0B]',
  medium: 'border-l-tf-primary',
  low: 'border-l-tf-soft',
};

interface AlertItemProps {
  alert: SystemAlert;
  compact?: boolean;
  onToggleRead?: (id: string) => void;
  onAcknowledge?: (id: string) => void;
}

export function AlertItem({
  alert,
  compact = false,
  onToggleRead,
  onAcknowledge,
}: AlertItemProps) {
  return (
    <article
      className={cn(
        'rounded-xl border border-l-2 border-white/10 bg-white/[0.03] backdrop-blur-md transition-colors hover:border-white/20 hover:bg-white/[0.05]',
        BORDER_BY_SEVERITY[alert.severity],
        !alert.read && 'bg-tf-primary/[0.07] border-white/15',
        compact ? 'p-3' : 'p-4',
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            {!alert.read && (
              <span
                className="h-2 w-2 rounded-full bg-tf-primary"
                title="Unread alert"
                aria-label="Unread"
              />
            )}
            <SeverityBadge severity={alert.severity} />
            <span className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] uppercase text-[#A1A1AA]">
              {alert.category}
            </span>
            {alert.acknowledged && (
              <span className="inline-flex items-center gap-1 rounded bg-[#22C55E]/10 px-1.5 py-0.5 text-[10px] font-medium text-[#4ADE80]">
                <Check className="h-3 w-3" />
                Acknowledged
              </span>
            )}
          </div>
          <h3 className={cn('mt-2 font-semibold text-[#FFFFFF]', compact ? 'text-xs' : 'text-sm')}>
            {alert.title}
          </h3>
          <p className={cn('mt-1 text-[#A1A1AA]', compact ? 'line-clamp-2 text-[11px]' : 'text-xs leading-relaxed')}>
            {alert.description}
          </p>
        </div>

        <div className="flex shrink-0 flex-col items-end gap-1.5 text-[11px] text-[#A1A1AA]">
          <span
            className="inline-flex items-center gap-1"
            title={formatTimestamp(alert.timestamp)}
          >
            <Clock className="h-3 w-3" />
            {formatRelativeTime(alert.timestamp)}
          </span>
          <span className="font-mono text-[10px] text-slate-400">{alert.source}</span>
        </div>
      </div>

      {!compact && (alert.metricValue || alert.threshold || onToggleRead || onAcknowledge) && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-700/35 pt-2.5">
          <div className="flex flex-wrap items-center gap-3 text-[11px]">
            {alert.metricValue && (
              <span className="text-[#A1A1AA]">
                Observed:{' '}
                <strong className="font-mono text-[#FFFFFF]">{alert.metricValue}</strong>
              </span>
            )}
            {alert.threshold && (
              <span className="text-[#A1A1AA]">
                Threshold:{' '}
                <strong className="font-mono text-[#A1A1AA]">{alert.threshold}</strong>
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {onToggleRead && (
              <button
                type="button"
                onClick={() => onToggleRead(alert.id)}
                className="rounded-lg border border-slate-700/70 bg-slate-800/50 px-2.5 py-1 text-[11px] font-medium text-[#FFFFFF] transition hover:border-tf-primary/50 hover:bg-tf-primary/15"
              >
                Mark {alert.read ? 'unread' : 'read'}
              </button>
            )}
            {onAcknowledge && !alert.acknowledged && (
              <button
                type="button"
                onClick={() => onAcknowledge(alert.id)}
                className="rounded-lg border border-[#22C55E]/35 bg-[#22C55E]/10 px-2.5 py-1 text-[11px] font-medium text-[#4ADE80] transition hover:bg-[#22C55E]/20"
              >
                Acknowledge
              </button>
            )}
          </div>
        </div>
      )}
    </article>
  );
}
