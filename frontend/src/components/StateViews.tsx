import React, { useState } from 'react';
import {
  AlertCircle,
  Check,
  Copy,
  Database,
  Loader2,
  LucideIcon,
} from 'lucide-react';
import { cn, shortUuid } from '../utils/format';

export const LoadingState: React.FC<{ message?: string }> = ({
  message = 'Loading…',
}) => (
  <div className="flex flex-col items-center justify-center gap-2.5 rounded-xl border border-white/[0.08] bg-[#101014] px-6 py-8 text-center">
    <Loader2 className="h-5 w-5 animate-spin text-indigo-400" />
    <p className="text-xs text-zinc-400">{message}</p>
  </div>
);

export const EmptyState: React.FC<{
  title: string;
  description?: string;
  icon?: LucideIcon;
  action?: React.ReactNode;
}> = ({ title, description, icon: Icon = Database, action }) => (
  <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-white/[0.1] bg-[#101014]/60 px-5 py-8 text-center">
    <Icon className="h-5 w-5 text-zinc-500" />
    <p className="text-xs font-medium text-zinc-300">{title}</p>
    {description && (
      <p className="max-w-sm text-[11px] text-zinc-500">{description}</p>
    )}
    {action && <div className="mt-1">{action}</div>}
  </div>
);

export const ErrorBanner: React.FC<{
  title?: string;
  message: string;
  onRetry?: () => void;
}> = ({ title = 'Request Error', message, onRetry }) => (
  <div className="flex flex-col justify-between gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 sm:flex-row sm:items-center">
    <div className="flex items-start gap-2.5">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
      <div className="space-y-0.5">
        <p className="text-xs font-semibold text-rose-300">{title}</p>
        <p className="text-xs text-rose-200/80">{message}</p>
      </div>
    </div>
    {onRetry && (
      <button
        type="button"
        onClick={onRetry}
        className="shrink-0 rounded-lg border border-rose-500/30 bg-rose-500/20 px-3 py-1 text-xs font-medium text-rose-200 transition hover:bg-rose-500/30"
      >
        Retry
      </button>
    )}
  </div>
);

export const CopyableId: React.FC<{
  value: string;
  truncate?: boolean;
  className?: string;
}> = ({ value, truncate = true, className }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Ignore clipboard errors in restricted contexts
    }
  };

  return (
    <span className={cn('inline-flex items-center gap-1.5 font-mono text-xs', className)}>
      <span title={value}>{truncate ? shortUuid(value) : value}</span>
      <button
        type="button"
        onClick={handleCopy}
        title={`Copy ${value}`}
        className="rounded p-0.5 text-zinc-500 transition hover:bg-white/10 hover:text-zinc-200"
      >
        {copied ? (
          <Check className="h-3 w-3 text-emerald-400" />
        ) : (
          <Copy className="h-3 w-3" />
        )}
      </button>
    </span>
  );
};
