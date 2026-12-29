import type { ReactNode } from 'react';
import { cn } from '@/utils/cn';

interface SurfaceCardProps {
  children: ReactNode;
  className?: string;
  title?: string;
  subtitle?: string;
  action?: ReactNode;
  interactive?: boolean;
  accentTop?: boolean;
}

export function SurfaceCard({
  children,
  className,
  title,
  subtitle,
  action,
  interactive = false,
  accentTop = false,
}: SurfaceCardProps) {
  return (
    <section
      className={cn(
        'tf-surface relative overflow-hidden rounded-2xl',
        interactive && 'tf-surface-interactive',
        accentTop && 'tf-hud-corners',
        className,
      )}
    >
      {accentTop && <div className="tf-accent-line absolute inset-x-0 top-0 h-[2px] opacity-95" />}
      {(title || subtitle || action) && (
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-white/10 bg-white/[0.015] px-5 py-4">
          <div className="min-w-0">
            {title && (
              <h2 className="truncate text-sm font-semibold tracking-tight text-white">
                {title}
              </h2>
            )}
            {subtitle && <p className="mt-0.5 text-xs text-[#A1A1AA]">{subtitle}</p>}
          </div>
          {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
        </header>
      )}
      <div className="tf-card-pad">{children}</div>
    </section>
  );
}
