interface TooltipEntry {
  name?: string;
  value?: number | string;
  color?: string;
  dataKey?: string | number;
}

interface ChartTooltipProps {
  active?: boolean;
  payload?: TooltipEntry[];
  label?: string;
  valueFormatter?: (value: number, name: string) => string;
}

export function ChartTooltip({
  active,
  payload,
  label,
  valueFormatter,
}: ChartTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;

  return (
    <div className="min-w-[164px] rounded-xl border border-[#00A3FE]/35 bg-[#0A0A0A]/95 px-3.5 py-2.5 shadow-2xl shadow-black/80 backdrop-blur-md">
      {label && (
        <p className="mb-2 border-b border-white/10 pb-1.5 text-[11px] font-semibold uppercase tracking-wide text-[#A1A1AA]">
          {label}
        </p>
      )}
      <div className="space-y-1.5">
        {payload.map((entry, idx) => {
          const name = String(entry.name ?? entry.dataKey ?? 'Value');
          const rawVal = typeof entry.value === 'number' ? entry.value : Number(entry.value ?? 0);
          const display = valueFormatter
            ? valueFormatter(rawVal, name)
            : Number.isFinite(rawVal)
              ? rawVal.toLocaleString('en-US')
              : String(entry.value ?? '');

          return (
            <div key={`${name}-${idx}`} className="flex items-center justify-between gap-4 text-xs">
              <span className="flex items-center gap-2 text-[#A1A1AA]">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: entry.color ?? '#00A3FE' }}
                />
                {name}
              </span>
              <span className="font-mono font-semibold text-white tabular-nums">{display}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
