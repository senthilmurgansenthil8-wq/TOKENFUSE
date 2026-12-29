import { RefreshCw } from 'lucide-react';
import { useAppState } from '@/hooks/useAppState';
import { cn } from '@/utils/cn';
import type { TimeRange } from '@/types/api';

const OPTIONS: Array<{ value: TimeRange; label: string }> = [
  { value: '24h', label: '24H' },
  { value: '7d', label: '7D' },
  { value: '30d', label: '30D' },
  { value: '90d', label: '90D' },
];

export function TimeRangeSelector({
  onRefresh,
  isRefreshing = false,
}: {
  onRefresh?: () => void;
  isRefreshing?: boolean;
}) {
  const { timeRange, setTimeRange } = useAppState();

  return (
    <div className="flex items-center gap-2">
      <div
        role="group"
        aria-label="Select time range"
        className="inline-flex items-center rounded-xl border border-white/12 bg-[#0A0A0A] p-1"
      >
        {OPTIONS.map((opt) => {
          const active = timeRange === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              onClick={() => setTimeRange(opt.value)}
              aria-pressed={active}
              className={cn(
                'rounded-lg px-2.5 py-1 font-mono text-[11px] font-medium transition',
                active
                  ? 'bg-tf-primary text-white shadow-[0_0_16px_-4px_var(--tf-accent-glow)]'
                  : 'text-[#A1A1AA] hover:text-white',
              )}
            >
              {opt.label}
            </button>
          );
        })}
      </div>

      {onRefresh && (
        <button
          type="button"
          onClick={onRefresh}
          disabled={isRefreshing}
          aria-label="Refresh telemetry data"
          className="inline-flex h-[34px] w-[34px] items-center justify-center rounded-xl border border-white/12 bg-[#0A0A0A] text-[#A1A1AA] transition hover:border-tf-primary/60 hover:text-tf-primary disabled:opacity-60"
        >
          <RefreshCw className={cn('h-3.5 w-3.5', isRefreshing && 'animate-spin')} />
        </button>
      )}
    </div>
  );
}
