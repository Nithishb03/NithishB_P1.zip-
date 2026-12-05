import React from 'react';
import { cn } from '../utils/format';

type Tone = 'emerald' | 'amber' | 'rose' | 'indigo' | 'cyan' | 'zinc';

const TONE_MAP: Record<Tone, string> = {
  emerald: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25',
  amber: 'bg-amber-500/10 text-amber-400 border-amber-500/25',
  rose: 'bg-rose-500/10 text-rose-400 border-rose-500/25',
  indigo: 'bg-indigo-500/10 text-indigo-400 border-indigo-500/25',
  cyan: 'bg-cyan-500/10 text-cyan-400 border-cyan-500/25',
  zinc: 'bg-zinc-500/10 text-zinc-400 border-zinc-500/25',
};

const DOT_MAP: Record<Tone, string> = {
  emerald: 'bg-emerald-400',
  amber: 'bg-amber-400',
  rose: 'bg-rose-400',
  indigo: 'bg-indigo-400',
  cyan: 'bg-cyan-400',
  zinc: 'bg-zinc-400',
};

function resolveTone(value: string): Tone {
  const upper = value.toUpperCase();
  if (
    upper === 'CONFIRMED' ||
    upper === 'COMMITTED' ||
    upper === 'SUCCEEDED' ||
    upper === 'HEALTHY' ||
    upper === 'OK' ||
    upper === 'SELLABLE' ||
    upper === 'PROVEN OPTIMAL'
  ) {
    return 'emerald';
  }
  if (upper === 'ACTIVE' || upper === 'PAYMENT_SUCCEEDED' || upper === 'ALLOCATING') {
    return 'indigo';
  }
  if (
    upper === 'PAYMENT_UNKNOWN' ||
    upper === 'PAYMENT_PENDING' ||
    upper === 'CHECKOUT_LOCKED' ||
    upper === 'DEGRADED' ||
    upper === 'LOW STOCK' ||
    upper === 'UNKNOWN' ||
    upper === 'INCUMBENT'
  ) {
    return 'amber';
  }
  if (
    upper === 'PAYMENT_DECLINED' ||
    upper === 'DECLINED' ||
    upper === 'DOWN' ||
    upper === 'EXPIRED' ||
    upper === 'OUT OF STOCK' ||
    upper === 'SAFETY ONLY'
  ) {
    return 'rose';
  }
  if (upper === 'RELEASED' || upper === 'NOT_FOUND') {
    return 'cyan';
  }
  return 'zinc';
}

interface StatusBadgeProps {
  value: string;
  tone?: Tone;
  dot?: boolean;
  className?: string;
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  value,
  tone,
  dot = true,
  className,
}) => {
  const resolved = tone ?? resolveTone(value);
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium tracking-wide',
        TONE_MAP[resolved],
        className,
      )}
    >
      {dot && <span className={cn('h-1.5 w-1.5 rounded-full', DOT_MAP[resolved])} />}
      <span>{value}</span>
    </span>
  );
};
