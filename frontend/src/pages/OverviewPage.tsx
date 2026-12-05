import React, { useMemo, useState } from 'react';
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  CreditCard,
  PackageCheck,
  Search,
  ShieldCheck,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { KpiCard } from '../components/KpiCard';
import { EmptyState, ErrorBanner } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import { isValidUuid } from '../utils/format';

const ORDER_CHART_COLORS: Record<string, string> = {
  CONFIRMED: '#34d399',
  PAYMENT_DECLINED: '#fb7185',
  PAYMENT_UNKNOWN: '#fbbf24',
  PAYMENT_PENDING: '#f59e0b',
  PAYMENT_SUCCEEDED: '#818cf8',
  ALLOCATING: '#38bdf8',
};

export const OverviewPage: React.FC = () => {
  const {
    inventoryItems,
    inventoryLoading,
    inventoryError,
    refreshInventoryCatalog,
    trackedOrders,
    lookupOrderById,
    healthSnapshot,
    refreshHealth,
    setActivePage,
    notify,
  } = useDashboardStore();

  const [orderLookupInput, setOrderLookupInput] = useState('');
  const [lookupBusy, setLookupBusy] = useState(false);

  const inventoryTotals = useMemo(() => {
    return inventoryItems.reduce(
      (acc, item) => {
        const safetyProtected = Math.max(
          0,
          item.available_total - item.sellable_available,
        );
        acc.sellable += item.sellable_available;
        acc.safety += safetyProtected;
        acc.reserved += item.reserved;
        acc.sold += item.sold;
        return acc;
      },
      { sellable: 0, safety: 0, reserved: 0, sold: 0 },
    );
  }, [inventoryItems]);

  const inventoryChartData = useMemo(() => {
    return inventoryItems.slice(0, 12).map((item) => ({
      sku: item.sku_id,
      Sellable: item.sellable_available,
      Reserved: item.reserved,
      Sold: item.sold,
      Safety: Math.max(0, item.available_total - item.sellable_available),
    }));
  }, [inventoryItems]);

  const orderSummary = useMemo(() => {
    const byStatus = new Map<string, number>();
    let confirmed = 0;
    let declined = 0;

    for (const rec of trackedOrders) {
      const st = rec.order.status;
      byStatus.set(st, (byStatus.get(st) ?? 0) + 1);
      if (st === 'CONFIRMED') confirmed += 1;
      else if (st === 'PAYMENT_DECLINED') declined += 1;
    }

    return {
      confirmed,
      declined,
      chart: Array.from(byStatus.entries()).map(([status, count]) => ({
        status,
        count,
        fill: ORDER_CHART_COLORS[status] || '#a1a1aa',
      })),
    };
  }, [trackedOrders]);

  const handleTrackOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    const id = orderLookupInput.trim();
    if (!isValidUuid(id)) {
      notify('warning', 'Invalid Order ID', 'Enter a valid UUID.');
      return;
    }
    setLookupBusy(true);
    try {
      const rec = await lookupOrderById(id);
      if (rec) setOrderLookupInput('');
    } finally {
      setLookupBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {inventoryError && (
        <ErrorBanner
          title="Inventory Fetch Failed"
          message={inventoryError}
          onRetry={() => void refreshInventoryCatalog()}
        />
      )}

      {/* 5 Focused KPIs */}
      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <KpiCard
          label="Available Inventory"
          value={inventoryTotals.sellable.toLocaleString()}
          sublabel={`Safety: ${inventoryTotals.safety.toLocaleString()}`}
          icon={CheckCircle2}
          accent="emerald"
          loading={inventoryLoading && inventoryItems.length === 0}
        />
        <KpiCard
          label="Reserved Inventory"
          value={inventoryTotals.reserved.toLocaleString()}
          icon={Clock}
          accent="amber"
          loading={inventoryLoading && inventoryItems.length === 0}
        />
        <KpiCard
          label="Sold Inventory"
          value={inventoryTotals.sold.toLocaleString()}
          icon={PackageCheck}
          accent="indigo"
          loading={inventoryLoading && inventoryItems.length === 0}
        />
        <KpiCard
          label="Confirmed Orders"
          value={orderSummary.confirmed}
          icon={ShieldCheck}
          accent="emerald"
        />
        <KpiCard
          label="Declined Orders"
          value={orderSummary.declined}
          icon={CreditCard}
          accent="rose"
        />
      </section>

      {/* Inventory & Order Status Charts */}
      <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Inventory ({inventoryItems.length} SKUs)
            </h2>
            <button
              type="button"
              onClick={() => setActivePage('inventory')}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-400 hover:text-indigo-300"
            >
              <span>All SKUs</span>
              <ArrowUpRight className="h-3.5 w-3.5" />
            </button>
          </div>

          {inventoryChartData.length === 0 ? (
            <EmptyState title="No inventory loaded" />
          ) : (
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={inventoryChartData}
                  margin={{ top: 6, right: 8, left: -16, bottom: 0 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                  <XAxis
                    dataKey="sku"
                    tick={{ fill: '#a1a1aa', fontSize: 11 }}
                    axisLine={{ stroke: 'rgba(255,255,255,0.1)' }}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fill: '#a1a1aa', fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#141418',
                      border: '1px solid rgba(255,255,255,0.12)',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                      color: '#f4f4f5',
                    }}
                  />
                  <Bar dataKey="Sellable" stackId="a" fill="#34d399" />
                  <Bar dataKey="Reserved" stackId="a" fill="#fbbf24" />
                  <Bar dataKey="Sold" stackId="a" fill="#818cf8" />
                  <Bar dataKey="Safety" stackId="a" fill="#52525b" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* Order Status Chart */}
        <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Orders ({trackedOrders.length})
            </h2>
            <button
              type="button"
              onClick={() => setActivePage('orders')}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-400 hover:text-indigo-300"
            >
              <span>Orders</span>
              <ArrowUpRight className="h-3.5 w-3.5" />
            </button>
          </div>

          <form onSubmit={handleTrackOrder} className="mb-3 flex items-center gap-1.5">
            <div className="flex flex-1 items-center rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1">
              <Search className="mr-1.5 h-3.5 w-3.5 text-zinc-500" />
              <input
                type="text"
                value={orderLookupInput}
                onChange={(e) => setOrderLookupInput(e.target.value)}
                placeholder="Track order UUID…"
                className="w-full bg-transparent font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              disabled={lookupBusy}
              className="rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-2.5 py-1 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25 disabled:opacity-50"
            >
              {lookupBusy ? '…' : 'Track'}
            </button>
          </form>

          {orderSummary.chart.length === 0 ? (
            <EmptyState title="No orders tracked" />
          ) : (
            <div className="space-y-3">
              <div className="h-40 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={orderSummary.chart}
                      dataKey="count"
                      nameKey="status"
                      innerRadius={40}
                      outerRadius={66}
                      paddingAngle={3}
                    >
                      {orderSummary.chart.map((entry) => (
                        <Cell key={entry.status} fill={entry.fill} />
                      ))}
                    </Pie>
                    <Tooltip
                      contentStyle={{
                        backgroundColor: '#141418',
                        border: '1px solid rgba(255,255,255,0.12)',
                        borderRadius: '0.75rem',
                        fontSize: '12px',
                        color: '#f4f4f5',
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-1">
                {orderSummary.chart.map((item) => (
                  <div
                    key={item.status}
                    className="flex items-center justify-between text-xs"
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ backgroundColor: item.fill }}
                      />
                      <span className="font-mono text-zinc-300">{item.status}</span>
                    </div>
                    <span className="font-mono font-semibold text-zinc-100 tabular-nums">
                      {item.count}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </section>

      {/* Service Health Summary */}
      <section className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-indigo-400" />
            <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Service Health
            </h2>
          </div>
          <button
            type="button"
            onClick={() => void refreshHealth(6)}
            className="text-xs font-medium text-indigo-400 hover:text-indigo-300"
          >
            Re-probe
          </button>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          {(healthSnapshot?.services ?? []).map((svc) => (
            <div
              key={svc.id}
              className="flex items-center justify-between rounded-lg border border-white/[0.06] bg-[#141419] px-3 py-2"
            >
              <div className="min-w-0 pr-2">
                <p className="truncate text-xs font-medium text-zinc-200">{svc.name}</p>
                <p className="font-mono text-[10px] text-zinc-500 tabular-nums">
                  {svc.latencyMs !== null ? `${svc.latencyMs}ms` : '—'}
                </p>
              </div>
              <StatusBadge value={svc.state.toUpperCase()} />
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
