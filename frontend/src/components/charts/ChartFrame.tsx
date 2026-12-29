import type { ReactNode } from 'react';
import { SurfaceCard } from '@/components/cards/SurfaceCard';

export const CHART_COLORS = {
  blue: '#00A3FE',
  rose: '#FF2E88',
  purple: '#00A3FE',
  cyan: '#38BDF8',
  green: '#22C55E',
  orange: '#F59E0B',
  red: '#FF2E88',
  indigo: '#00A3FE',
  sky: '#38BDF8',
  slate: '#A1A1AA',
  grid: 'rgba(255, 255, 255, 0.08)',
  axisText: '#A1A1AA',
} as const;

interface ChartFrameProps {
  title: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  legend?: Array<{ label: string; color: string }>;
}

export function ChartFrame({
  title,
  subtitle,
  action,
  children,
  className,
  legend,
}: ChartFrameProps) {
  return (
    <SurfaceCard
      title={title}
      subtitle={subtitle}
      action={action}
      className={className}
      interactive
    >
      {children}
      {legend && legend.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-white/10 pt-3 text-xs text-[#A1A1AA]">
          {legend.map((item) => (
            <span key={item.label} className="inline-flex items-center gap-2">
              <span
                className="h-2.5 w-2.5 rounded-sm"
                style={{ backgroundColor: item.color }}
              />
              {item.label}
            </span>
          ))}
        </div>
      )}
    </SurfaceCard>
  );
}
