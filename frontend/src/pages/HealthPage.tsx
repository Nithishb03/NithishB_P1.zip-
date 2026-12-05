import React, { useState } from 'react';
import { Activity, Database, RefreshCw, Server, ShieldCheck } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { EmptyState, ErrorBanner, LoadingState } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';

export const HealthPage: React.FC = () => {
  const { healthSnapshot, healthLoading, healthError, refreshHealth } =
    useDashboardStore();
  const [probeCount, setProbeCount] = useState(10);

  const services = healthSnapshot?.services ?? [];
  const samples = healthSnapshot?.nginxSamples ?? [];

  const replicaDistribution = samples.reduce<Record<string, number>>((acc, s) => {
    acc[s.replicaId] = (acc[s.replicaId] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#101014] px-4 py-2.5">
        <span className="font-mono text-xs text-zinc-400">
          {healthSnapshot
            ? new Date(healthSnapshot.lastUpdated).toLocaleTimeString()
            : '—'}
        </span>

        <div className="flex items-center gap-2">
          <select
            value={probeCount}
            onChange={(e) => setProbeCount(Number(e.target.value))}
            aria-label="Probe count"
            className="rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 text-xs text-zinc-200 focus:outline-none"
          >
            <option value={6}>6 probes</option>
            <option value={10}>10 probes</option>
            <option value={16}>16 probes</option>
          </select>
          <button
            type="button"
            onClick={() => void refreshHealth(probeCount)}
            disabled={healthLoading}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${healthLoading ? 'animate-spin' : ''}`} />
            <span>Probe</span>
          </button>
        </div>
      </div>

      {healthError && (
        <ErrorBanner
          title="Health Probe Error"
          message={healthError}
          onRetry={() => void refreshHealth(probeCount)}
        />
      )}

      {healthLoading && !healthSnapshot ? (
        <LoadingState />
      ) : services.length === 0 ? (
        <EmptyState title="No health data" icon={Activity} />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {services.map((svc) => {
              const Icon =
                svc.id === 'postgres'
                  ? Database
                  : svc.id === 'payment-mock'
                    ? ShieldCheck
                    : Server;
              return (
                <div
                  key={svc.id}
                  className="rounded-xl border border-white/[0.08] bg-[#101014] p-4"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Icon className="h-4 w-4 text-indigo-400" />
                      <h3 className="text-xs font-semibold text-zinc-100">{svc.name}</h3>
                    </div>
                    <StatusBadge value={svc.state.toUpperCase()} />
                  </div>

                  <div className="mt-3 flex items-center justify-between text-xs">
                    <span className="truncate font-mono text-[11px] text-zinc-500">
                      {svc.endpoint}
                    </span>
                    <span className="font-mono font-semibold text-zinc-200 tabular-nums">
                      {svc.latencyMs !== null ? `${svc.latencyMs} ms` : '—'}
                    </span>
                  </div>
                  <p className="mt-1.5 truncate font-mono text-[11px] text-zinc-400" title={svc.detail}>
                    {svc.detail}
                  </p>
                </div>
              );
            })}
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4 lg:col-span-2">
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                Nginx Probe Latency ({samples.length})
              </h3>

              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={samples}>
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="rgba(255,255,255,0.06)"
                    />
                    <XAxis
                      dataKey="seq"
                      tickFormatter={(v) => `#${v}`}
                      tick={{ fill: '#a1a1aa', fontSize: 11 }}
                    />
                    <YAxis tick={{ fill: '#a1a1aa', fontSize: 11 }} unit="ms" />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: '#141418',
                        border: '1px solid rgba(255,255,255,0.12)',
                        borderRadius: '0.75rem',
                        fontSize: '12px',
                      }}
                    />
                    <Bar dataKey="latencyMs" name="Latency (ms)" radius={[4, 4, 0, 0]}>
                      {samples.map((entry) => (
                        <Cell
                          key={entry.seq}
                          fill={
                            entry.replicaId === 'api-1'
                              ? '#34d399'
                              : entry.replicaId === 'api-2'
                                ? '#818cf8'
                                : '#fb7185'
                          }
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                Replica Split
              </h3>

              <div className="space-y-2">
                {Object.entries(replicaDistribution).map(([replica, count]) => (
                  <div
                    key={replica}
                    className="flex items-center justify-between rounded-lg border border-white/[0.07] bg-[#141419] px-3 py-2 text-xs"
                  >
                    <span className="font-mono text-zinc-200">{replica}</span>
                    <span className="font-mono font-semibold text-indigo-300 tabular-nums">
                      {count} / {samples.length}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
