import React from 'react';
import { LucideIcon } from 'lucide-react';
import { cn } from '../utils/format';

interface KpiCardProps {
  label: string;
  value: string | number;
  sublabel?: string;
  icon?: LucideIcon;
  accent?: 'default' | 'emerald' | 'amber' | 'rose' | 'indigo' | 'cyan';
  loading?: boolean;
}

const ACCENT_ICON: Record<NonNullable<KpiCardProps['accent']>, string> = {
  default: 'text-zinc-400 bg-zinc-800/70 border-white/10',
  emerald: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20',
  amber: 'text-amber-400 bg-amber-500/10 border-amber-500/20',
  rose: 'text-rose-400 bg-rose-500/10 border-rose-500/20',
  indigo: 'text-indigo-400 bg-indigo-500/10 border-indigo-500/20',
  cyan: 'text-cyan-400 bg-cyan-500/10 border-cyan-500/20',
};

export const KpiCard: React.FC<KpiCardProps> = ({
  label,
  value,
  sublabel,
  icon: Icon,
  accent = 'default',
  loading = false,
}) => {
  return (
    <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-3.5 transition-colors hover:border-white/[0.14]">
      <div className="flex items-start justify-between gap-2.5">
        <div className="min-w-0">
          <p className="text-xs font-medium text-zinc-400">{label}</p>
          {loading ? (
            <div className="mt-2 h-7 w-24 animate-pulse rounded bg-zinc-800" />
          ) : (
            <p className="mt-1.5 text-2xl font-semibold tracking-tight text-zinc-100 tabular-nums">
              {value}
            </p>
          )}
          {sublabel && (
            <p className="mt-1 truncate text-[11px] text-zinc-500">{sublabel}</p>
          )}
        </div>
        {Icon && (
          <div
            className={cn(
              'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border',
              ACCENT_ICON[accent],
            )}
          >
            <Icon className="h-4 w-4" />
          </div>
        )}
      </div>
    </div>
  );
};
