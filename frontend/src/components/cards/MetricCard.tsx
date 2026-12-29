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
    iconBg: 'bg-tf-primary/12 border-tf-primary/35',
    iconText: 'text-tf-primary',
    glow: 'hover:border-tf-primary/55 hover:shadow-[0_0_28px_-10px_var(--tf-accent-glow)]',
    bar: 'from-tf-primary to-tf-soft',
  },
  cyan: {
    iconBg: 'bg-tf-primary/12 border-tf-primary/35',
    iconText: 'text-tf-soft',
    glow: 'hover:border-tf-primary/55 hover:shadow-[0_0_28px_-10px_var(--tf-accent-glow)]',
    bar: 'from-tf-primary to-tf-secondary',
  },
  green: {
    iconBg: 'bg-[#22C55E]/12 border-[#22C55E]/35',
    iconText: 'text-[#4ADE80]',
    glow: 'hover:border-[#22C55E]/45 hover:shadow-[0_0_28px_-10px_rgba(34,197,94,0.35)]',
    bar: 'from-[#22C55E] to-tf-primary',
  },
  orange: {
    iconBg: 'bg-tf-secondary/12 border-tf-secondary/35',
    iconText: 'text-tf-secondary-text',
    glow: 'hover:border-tf-secondary/55 hover:shadow-[0_0_28px_-10px_var(--tf-secondary-glow)]',
    bar: 'from-tf-secondary to-[#F59E0B]',
  },
  red: {
    iconBg: 'bg-tf-secondary/15 border-tf-secondary/40',
    iconText: 'text-tf-secondary',
    glow: 'hover:border-tf-secondary/55 hover:shadow-[0_0_28px_-10px_var(--tf-secondary-glow)]',
    bar: 'from-tf-secondary to-tf-primary',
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
      : 'bg-tf-secondary/12 text-tf-secondary-text border-tf-secondary/35';

  const DeltaIcon =
    delta?.trend === 'up' ? ArrowUpRight : delta?.trend === 'down' ? ArrowDownRight : Minus;

  return (
    <article
      className={cn(
        'tf-surface tf-surface-interactive tf-hud-corners group relative overflow-hidden rounded-2xl p-5',
        styles.glow,
      )}
    >
      {/* Subtle radial glow behind icon */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-8 -top-8 h-28 w-28 rounded-full opacity-25 blur-2xl transition-opacity duration-300 group-hover:opacity-50"
        style={{ background: accent === 'green' ? '#22C55E' : accent === 'orange' || accent === 'red' ? 'var(--tf-accent-secondary)' : 'var(--tf-accent-primary)' }}
      />
      <div
        className={cn(
          'absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r opacity-85 transition-opacity group-hover:opacity-100',
          styles.bar,
        )}
      />

      <div className="relative flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[#A1A1AA]">
            <span className={cn('h-1.5 w-1.5 rounded-full opacity-80', accent === 'green' ? 'bg-[#22C55E]' : accent === 'orange' || accent === 'red' ? 'bg-tf-secondary' : 'bg-tf-primary')} />
            {title}
          </p>
          <p className="mt-2.5 font-mono text-2xl font-bold tracking-tight text-white tabular-nums sm:text-[1.75rem]">
            {value}
          </p>
        </div>

        <div
          className={cn(
            'flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border backdrop-blur-md shadow-inner',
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
