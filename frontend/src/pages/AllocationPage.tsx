import React, { useEffect, useMemo, useState } from 'react';
import { Cpu, GitBranch, MapPin, Search, ShieldCheck, Truck } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { KpiCard } from '../components/KpiCard';
import {
  CopyableId,
  EmptyState,
  ErrorBanner,
  LoadingState,
} from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import { isValidUuid } from '../utils/format';

export const AllocationPage: React.FC = () => {
  const {
    trackedOrders,
    selectedAllocationOrderId,
    allocationData,
    allocationLoading,
    allocationError,
    loadAllocationExplanation,
    notify,
  } = useDashboardStore();

  const [orderInput, setOrderInput] = useState(selectedAllocationOrderId);
  const [expandedSkipIdx, setExpandedSkipIdx] = useState<number | null>(null);

  useEffect(() => {
    if (selectedAllocationOrderId) {
      setOrderInput(selectedAllocationOrderId);
      if (allocationData?.order_id !== selectedAllocationOrderId) {
        void loadAllocationExplanation(selectedAllocationOrderId);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedAllocationOrderId]);

  const handleLoad = (e: React.FormEvent) => {
    e.preventDefault();
    const id = orderInput.trim();
    if (!isValidUuid(id)) {
      notify('warning', 'Invalid Order ID', 'Enter a valid order UUID.');
      return;
    }
    setExpandedSkipIdx(null);
    void loadAllocationExplanation(id);
  };

  const exp = allocationData?.allocation_explanation;
  const solver = exp?.solver_stats;
  const baseline = exp?.baseline_comparison;
  const chosenNodes = exp?.chosen_nodes ?? [];
  const skippedNodes = exp?.skipped_closer_nodes ?? [];

  const comparisonChartData = useMemo(() => {
    if (!exp || !baseline) return [];
    return [
      {
        metric: 'Shipments',
        'Naive Greedy': baseline.naive_greedy_shipments ?? 0,
        'Branch-and-Bound': exp.shipment_count ?? chosenNodes.length,
      },
      {
        metric: 'Distance (km)',
        'Naive Greedy': Number((baseline.naive_greedy_distance_km ?? 0).toFixed(2)),
        'Branch-and-Bound': Number((exp.total_distance_km ?? 0).toFixed(2)),
      },
    ];
  }, [exp, baseline, chosenNodes.length]);

  const nodeDistanceChartData = useMemo(() => {
    return chosenNodes.map((n) => ({
      node: n.node_id,
      distanceKm: Number(n.distance_km.toFixed(2)),
      units: n.items.reduce((s, item) => s + item.qty, 0),
    }));
  }, [chosenNodes]);

  const confirmedTracked = trackedOrders.filter(
    (t) => t.order.status === 'CONFIRMED',
  );

  return (
    <div className="space-y-5">
      {/* Selector / Lookup Bar */}
      <div className="flex flex-col gap-3 rounded-xl border border-white/[0.08] bg-[#101014] p-3.5 lg:flex-row lg:items-center lg:justify-between">
        <form onSubmit={handleLoad} className="flex flex-1 items-center gap-2">
          <div className="flex flex-1 items-center rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5">
            <Search className="mr-2 h-3.5 w-3.5 text-zinc-500" />
            <input
              type="text"
              value={orderInput}
              onChange={(e) => setOrderInput(e.target.value)}
              placeholder="Order UUID…"
              className="w-full bg-transparent font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={allocationLoading}
            className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {allocationLoading ? 'Loading…' : 'Lookup'}
          </button>
        </form>

        {confirmedTracked.length > 0 && (
          <select
            value={allocationData?.order_id ?? ''}
            onChange={(e) => {
              if (e.target.value) {
                setOrderInput(e.target.value);
                setExpandedSkipIdx(null);
                void loadAllocationExplanation(e.target.value);
              }
            }}
            aria-label="Select tracked order"
            className="rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-200 focus:outline-none"
          >
            <option value="">Tracked orders…</option>
            {confirmedTracked.map((rec) => (
              <option key={rec.order.order_id} value={rec.order.order_id}>
                {rec.order.order_id.slice(0, 12)}… ({rec.order.allocations.length})
              </option>
            ))}
          </select>
        )}
      </div>

      {allocationError && (
        <ErrorBanner title="Lookup Failed" message={allocationError} />
      )}

      {allocationLoading ? (
        <LoadingState />
      ) : !allocationData || !exp ? (
        <EmptyState title="Enter an Order UUID" icon={GitBranch} />
      ) : (
        <div className="space-y-5">
          {/* Compact Metadata Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#101014] px-4 py-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <CopyableId value={allocationData.order_id} truncate={false} />
              <StatusBadge value={allocationData.order_status} />
              <span className="font-mono text-xs text-zinc-400">
                {solver?.strategy ?? '—'}
              </span>
            </div>
            <div>
              {solver?.proven_optimal === true ? (
                <StatusBadge value="PROVEN OPTIMAL" tone="emerald" />
              ) : solver?.proven_optimal === false ? (
                <StatusBadge value="INCUMBENT" tone="amber" />
              ) : (
                <StatusBadge value="UNSPECIFIED" tone="zinc" />
              )}
            </div>
          </div>

          {/* KPI Strip */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Shipments"
              value={exp.shipment_count ?? chosenNodes.length}
              sublabel={
                baseline
                  ? `Greedy: ${baseline.naive_greedy_shipments ?? '—'}`
                  : undefined
              }
              icon={Truck}
              accent="emerald"
            />
            <KpiCard
              label="Total Distance"
              value={`${(exp.total_distance_km ?? 0).toFixed(2)} km`}
              sublabel={
                baseline?.naive_greedy_distance_km !== undefined
                  ? `Greedy: ${baseline.naive_greedy_distance_km.toFixed(2)} km`
                  : undefined
              }
              icon={MapPin}
              accent="cyan"
            />
            <KpiCard
              label="Execution Time"
              value={
                solver?.elapsed_ms !== undefined
                  ? `${solver.elapsed_ms.toFixed(3)} ms`
                  : '—'
              }
              sublabel={`Limit: ${solver?.time_limit_ms ?? 20} ms`}
              icon={Cpu}
              accent="indigo"
            />
            <KpiCard
              label="Nodes Explored"
              value={solver?.nodes_explored ?? '—'}
              sublabel={`Limit: ${solver?.node_limit ?? 2000}`}
              icon={ShieldCheck}
            />
          </div>

          {/* Charts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                Greedy vs. Branch-and-Bound
              </h3>

              {comparisonChartData.length === 0 ? (
                <EmptyState title="No comparison data" />
              ) : (
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={comparisonChartData}>
                      <CartesianGrid
                        strokeDasharray="3 3"
                        stroke="rgba(255,255,255,0.06)"
                      />
                      <XAxis
                        dataKey="metric"
                        tick={{ fill: '#a1a1aa', fontSize: 11 }}
                        axisLine={{ stroke: 'rgba(255,255,255,0.1)' }}
                      />
                      <YAxis tick={{ fill: '#a1a1aa', fontSize: 11 }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: '#141418',
                          border: '1px solid rgba(255,255,255,0.12)',
                          borderRadius: '0.75rem',
                          fontSize: '12px',
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: '11px' }} />
                      <Bar dataKey="Naive Greedy" fill="#71717a" radius={[4, 4, 0, 0]} />
                      <Bar
                        dataKey="Branch-and-Bound"
                        fill="#34d399"
                        radius={[4, 4, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>

            <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                Selected Nodes
              </h3>

              {nodeDistanceChartData.length === 0 ? (
                <EmptyState title="No selected nodes" />
              ) : (
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={nodeDistanceChartData}>
                      <CartesianGrid
                        strokeDasharray="3 3"
                        stroke="rgba(255,255,255,0.06)"
                      />
                      <XAxis
                        dataKey="node"
                        tick={{ fill: '#a1a1aa', fontSize: 11 }}
                        axisLine={{ stroke: 'rgba(255,255,255,0.1)' }}
                      />
                      <YAxis tick={{ fill: '#a1a1aa', fontSize: 11 }} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: '#141418',
                          border: '1px solid rgba(255,255,255,0.12)',
                          borderRadius: '0.75rem',
                          fontSize: '12px',
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: '11px' }} />
                      <Bar
                        dataKey="distanceKm"
                        name="Distance (km)"
                        fill="#38bdf8"
                        radius={[4, 4, 0, 0]}
                      />
                      <Bar
                        dataKey="units"
                        name="Qty"
                        fill="#818cf8"
                        radius={[4, 4, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          {/* Compact Tables: Chosen Nodes & Skipped Nodes */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-white/[0.08] bg-[#101014]">
              <div className="border-b border-white/[0.08] px-4 py-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  Selected Nodes ({chosenNodes.length})
                </h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-white/[0.06] text-[11px] text-zinc-500">
                      <th className="px-4 py-2 font-medium">Node</th>
                      <th className="px-4 py-2 font-medium">Type</th>
                      <th className="px-4 py-2 font-medium">SKU / Qty</th>
                      <th className="px-4 py-2 text-right font-medium">Distance</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {chosenNodes.map((node) => (
                      <tr key={node.node_id}>
                        <td className="px-4 py-2 font-mono font-semibold text-emerald-400">
                          {node.node_id}
                        </td>
                        <td className="px-4 py-2 font-mono text-zinc-400">
                          {node.node_type ?? '—'}
                        </td>
                        <td className="px-4 py-2 font-mono text-zinc-200">
                          {node.items.map((it) => `${it.sku_id}×${it.qty}`).join(', ')}
                        </td>
                        <td className="px-4 py-2 text-right font-mono text-zinc-300 tabular-nums">
                          {node.distance_km.toFixed(2)} km
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="rounded-xl border border-white/[0.08] bg-[#101014]">
              <div className="border-b border-white/[0.08] px-4 py-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  Skipped Nodes ({skippedNodes.length})
                </h3>
              </div>
              {skippedNodes.length === 0 ? (
                <div className="p-4">
                  <EmptyState title="None skipped" />
                </div>
              ) : (
                <div className="max-h-72 overflow-y-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-white/[0.06] text-[11px] text-zinc-500">
                        <th className="px-4 py-2 font-medium">Node</th>
                        <th className="px-4 py-2 text-right font-medium">Distance</th>
                        <th className="px-4 py-2 font-medium">Reason</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.05]">
                      {skippedNodes.map((sk, idx) => (
                        <React.Fragment key={`${sk.node_id}-${idx}`}>
                          <tr
                            onClick={() =>
                              setExpandedSkipIdx(expandedSkipIdx === idx ? null : idx)
                            }
                            title={sk.detail}
                            className="cursor-pointer transition hover:bg-white/[0.03]"
                          >
                            <td className="px-4 py-2 font-mono font-medium text-zinc-200">
                              {sk.node_id}
                            </td>
                            <td className="px-4 py-2 text-right font-mono text-zinc-400 tabular-nums">
                              {sk.distance_km.toFixed(2)} km
                            </td>
                            <td className="px-4 py-2">
                              <StatusBadge value={sk.reason} tone="amber" dot={false} />
                            </td>
                          </tr>
                          {expandedSkipIdx === idx && sk.detail && (
                            <tr className="bg-white/[0.02]">
                              <td
                                colSpan={3}
                                className="px-4 py-2 text-[11px] text-zinc-400"
                              >
                                {sk.detail}
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
