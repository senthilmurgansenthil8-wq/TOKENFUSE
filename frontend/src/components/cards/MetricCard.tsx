import type { LucideIcon } from 'lucide-react';
import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react';
import { cn } from '@/utils/cn';
import type { KpiDelta } from '@/types/api';

type AccentVariant = 'purple' | 'cyan' | 'green' | 'orange' | 'red';

interface MetricCardProps {
  title: string;
  value: string;
  icon: LucideIcon;
  accent?: AccentVariant;
  delta?: KpiDelta;
  invertDeltaColor?: boolean;
  subtitle?: string;
  footer?: string;
}

const ACCENT_MAP: Record<AccentVariant, { iconBg: string; iconText: string; glow: string; bar: string }> = {
  purple: {
    iconBg: 'bg-[#00A3FE]/12 border-[#00A3FE]/35',
    iconText: 'text-[#00A3FE]',
    glow: 'hover:border-[#00A3FE]/50 hover:shadow-[0_0_28px_-10px_rgba(0,163,254,0.45)]',
    bar: 'from-[#00A3FE] to-[#38BDF8]',
  },
  cyan: {
    iconBg: 'bg-[#00A3FE]/12 border-[#00A3FE]/35',
    iconText: 'text-[#38BDF8]',
    glow: 'hover:border-[#00A3FE]/50 hover:shadow-[0_0_28px_-10px_rgba(0,163,254,0.45)]',
    bar: 'from-[#00A3FE] to-[#FF2E88]',
  },
  green: {
    iconBg: 'bg-[#22C55E]/12 border-[#22C55E]/35',
    iconText: 'text-[#4ADE80]',
    glow: 'hover:border-[#22C55E]/45 hover:shadow-[0_0_28px_-10px_rgba(34,197,94,0.35)]',
    bar: 'from-[#22C55E] to-[#00A3FE]',
  },
  orange: {
    iconBg: 'bg-[#FF2E88]/12 border-[#FF2E88]/35',
    iconText: 'text-[#FF6EB0]',
    glow: 'hover:border-[#FF2E88]/50 hover:shadow-[0_0_28px_-10px_rgba(255,46,136,0.4)]',
    bar: 'from-[#FF2E88] to-[#F59E0B]',
  },
  red: {
    iconBg: 'bg-[#FF2E88]/15 border-[#FF2E88]/40',
    iconText: 'text-[#FF2E88]',
    glow: 'hover:border-[#FF2E88]/55 hover:shadow-[0_0_28px_-10px_rgba(255,46,136,0.48)]',
    bar: 'from-[#FF2E88] to-[#00A3FE]',
  },
};

export function MetricCard({
  title,
  value,
  icon: Icon,
  accent = 'purple',
  delta,
  invertDeltaColor = false,
  subtitle,
  footer,
}: MetricCardProps) {
  const styles = ACCENT_MAP[accent];

  const isPositiveGood = !invertDeltaColor;
  const deltaTone = !delta || delta.trend === 'neutral'
    ? 'bg-[#171717] text-[#A1A1AA] border-white/10'
    : (delta.trend === 'up' && isPositiveGood) || (delta.trend === 'down' && !isPositiveGood)
      ? 'bg-[#22C55E]/12 text-[#4ADE80] border-[#22C55E]/35'
      : 'bg-[#FF2E88]/12 text-[#FF6EB0] border-[#FF2E88]/35';

  const DeltaIcon =
    delta?.trend === 'up' ? ArrowUpRight : delta?.trend === 'down' ? ArrowDownRight : Minus;

  return (
    <article
      className={cn(
        'tf-surface group relative overflow-hidden rounded-2xl p-5 transition-all duration-200',
        styles.glow,
      )}
    >
      <div
        className={cn(
          'absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r opacity-75 transition-opacity group-hover:opacity-100',
          styles.bar,
        )}
      />

      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">{title}</p>
          <p className="mt-2.5 font-mono text-2xl font-bold tracking-tight text-white tabular-nums sm:text-[1.75rem]">
            {value}
          </p>
        </div>

        <div
          className={cn(
            'flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border',
            styles.iconBg,
            styles.iconText,
          )}
        >
          <Icon className="h-5 w-5" aria-hidden="true" />
        </div>
      </div>

      {(delta || subtitle) && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {delta && (
            <span
              className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums',
                deltaTone,
              )}
            >
              <DeltaIcon className="h-3 w-3" aria-hidden="true" />
              {delta.value > 0 ? `+${delta.value.toFixed(1)}%` : `${delta.value.toFixed(1)}%`}
            </span>
          )}
          <span className="text-xs text-[#A1A1AA]">{subtitle ?? delta?.label}</span>
        </div>
      )}

      {footer && (
        <p className="mt-3 border-t border-white/8 pt-2.5 text-[11px] text-[#A1A1AA]">
          {footer}
        </p>
      )}
    </article>
  );
}
