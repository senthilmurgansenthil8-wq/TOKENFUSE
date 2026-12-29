import type { ReactNode } from 'react';
import { SurfaceCard } from '@/components/cards/SurfaceCard';

interface DataTableShellProps {
  title: string;
  subtitle?: string;
  toolbar?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}

export function DataTableShell({
  title,
  subtitle,
  toolbar,
  footer,
  children,
}: DataTableShellProps) {
  return (
    <SurfaceCard
      title={title}
      subtitle={subtitle}
      action={toolbar}
      className="[&>.tf-card-pad]:p-0"
    >
      <div className="overflow-x-auto">{children}</div>
      {footer && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-700/35 px-5 py-3 text-xs text-[#A1A1AA]">
          {footer}
        </div>
      )}
    </SurfaceCard>
  );
}
