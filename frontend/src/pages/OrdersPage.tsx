import React, { useMemo, useState } from 'react';
import { ArrowRight, GitBranch, Search, ShoppingBag } from 'lucide-react';
import { CopyableId, EmptyState } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import type { TrackedOrderRecord } from '../types/api';
import { formatTimestamp, isValidUuid } from '../utils/format';

export const OrdersPage: React.FC = () => {
  const {
    trackedOrders,
    lookupOrderById,
    setActivePage,
    setSelectedAllocationOrderId,
    loadAllocationExplanation,
    notify,
  } = useDashboardStore();

  const [lookupUuid, setLookupUuid] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [selected, setSelected] = useState<TrackedOrderRecord | null>(null);
  const [busy, setBusy] = useState(false);

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return trackedOrders.filter((rec) => {
      if (statusFilter !== 'ALL' && rec.order.status !== statusFilter) return false;
      if (!q) return true;
      const inId = rec.order.order_id.toLowerCase().includes(q);
      const inRef = (rec.order.payment_ref ?? '').toLowerCase().includes(q);
      const inKey = (rec.idempotencyKey ?? '').toLowerCase().includes(q);
      const inSkus = rec.order.allocations.some(
        (a) =>
          a.sku_id.toLowerCase().includes(q) || a.node_id.toLowerCase().includes(q),
      );
      return inId || inRef || inKey || inSkus;
    });
  }, [trackedOrders, searchQuery, statusFilter]);

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const id = lookupUuid.trim();
    if (!isValidUuid(id)) {
      notify('warning', 'Invalid Order ID', 'Enter a valid order UUID.');
      return;
    }
    setBusy(true);
    try {
      const rec = await lookupOrderById(id);
      if (rec) {
        setSelected(rec);
        setLookupUuid('');
      }
    } finally {
      setBusy(false);
    }
  };

  const openAllocation = (orderId: string) => {
    setSelectedAllocationOrderId(orderId);
    void loadAllocationExplanation(orderId);
    setActivePage('allocation');
  };

  return (
    <div className="space-y-5">
      {/* Lookup + Filter */}
      <div className="flex flex-col gap-3 rounded-xl border border-white/[0.08] bg-[#101014] p-3.5 lg:flex-row lg:items-center lg:justify-between">
        <form onSubmit={handleLookup} className="flex flex-1 items-center gap-2">
          <div className="flex flex-1 items-center rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5">
            <Search className="mr-2 h-3.5 w-3.5 text-zinc-500" />
            <input
              type="text"
              value={lookupUuid}
              onChange={(e) => setLookupUuid(e.target.value)}
              placeholder="Order UUID…"
              className="w-full bg-transparent font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-50"
          >
            {busy ? 'Loading…' : 'Lookup'}
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Filter (ID, SKU, ref)…"
            className="w-44 rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-500 focus:outline-none"
          />
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter by order status"
            className="rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5 text-xs text-zinc-200 focus:outline-none"
          >
            <option value="ALL">All Statuses</option>
            <option value="CONFIRMED">CONFIRMED</option>
            <option value="PAYMENT_PENDING">PAYMENT_PENDING</option>
            <option value="PAYMENT_UNKNOWN">PAYMENT_UNKNOWN</option>
            <option value="PAYMENT_SUCCEEDED">PAYMENT_SUCCEEDED</option>
            <option value="ALLOCATING">ALLOCATING</option>
            <option value="PAYMENT_DECLINED">PAYMENT_DECLINED</option>
          </select>
        </div>
      </div>

      {/* Table + Inspector */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-xl border border-white/[0.08] bg-[#101014] lg:col-span-2">
          {filtered.length === 0 ? (
            <div className="p-4">
              <EmptyState title="No orders" icon={ShoppingBag} />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-[11px] uppercase tracking-wider text-zinc-500">
                    <th className="px-4 py-2.5 font-medium">Order ID</th>
                    <th className="px-4 py-2.5 font-medium">Order Status</th>
                    <th className="px-4 py-2.5 font-medium">Payment Ref</th>
                    <th className="px-4 py-2.5 font-medium">Reservation</th>
                    <th className="px-4 py-2.5 font-medium">Created</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {filtered.map((rec) => {
                    const o = rec.order;
                    const isSelected = selected?.order.order_id === o.order_id;
                    return (
                      <tr
                        key={o.order_id}
                        onClick={() => setSelected(rec)}
                        className={`cursor-pointer transition ${
                          isSelected ? 'bg-indigo-500/[0.08]' : 'hover:bg-white/[0.03]'
                        }`}
                      >
                        <td className="px-4 py-2 text-zinc-100">
                          <CopyableId value={o.order_id} />
                        </td>
                        <td className="px-4 py-2">
                          <StatusBadge value={o.status} />
                        </td>
                        <td className="px-4 py-2 font-mono text-[11px] text-zinc-400">
                          {o.payment_ref ?? '—'}
                        </td>
                        <td className="px-4 py-2">
                          {rec.reservation ? (
                            <StatusBadge value={rec.reservation.status} />
                          ) : (
                            <span className="text-zinc-500">—</span>
                          )}
                        </td>
                        <td className="px-4 py-2 text-zinc-400">
                          {formatTimestamp(o.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Order Details
          </h3>

          {!selected ? (
            <div className="mt-3">
              <EmptyState title="Select an order row" icon={ShoppingBag} />
            </div>
          ) : (
            <div className="mt-3 space-y-3.5">
              <div className="space-y-2 rounded-lg border border-white/[0.07] bg-[#141419] p-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Order</span>
                  <CopyableId value={selected.order.order_id} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Reservation</span>
                  <CopyableId value={selected.order.reservation_id} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Status</span>
                  <StatusBadge value={selected.order.status} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Payment Ref</span>
                  <span className="font-mono text-[11px] text-zinc-200">
                    {selected.order.payment_ref ?? '—'}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Created</span>
                  <span className="text-zinc-300">
                    {formatTimestamp(selected.order.created_at)}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-zinc-500">Updated</span>
                  <span className="text-zinc-300">
                    {formatTimestamp(selected.order.updated_at)}
                  </span>
                </div>
              </div>

              <div>
                <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-zinc-500">
                  Allocations ({selected.order.allocations.length})
                </p>
                {selected.order.allocations.length === 0 ? (
                  <p className="rounded-lg border border-white/[0.06] bg-[#141419] p-2.5 text-xs text-zinc-500">
                    None
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {selected.order.allocations.map((a, idx) => (
                      <div
                        key={`${a.sku_id}-${a.node_id}-${idx}`}
                        className="flex items-center justify-between rounded-lg border border-white/[0.06] bg-[#141419] px-3 py-1.5 text-xs"
                      >
                        <span className="font-mono text-zinc-200">
                          {a.sku_id} → {a.node_id}
                        </span>
                        <span className="font-mono text-zinc-400">
                          ×{a.qty} · {a.distance_km.toFixed(2)} km
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <button
                type="button"
                onClick={() => openAllocation(selected.order.order_id)}
                className="flex w-full items-center justify-center gap-2 rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-2 text-xs font-semibold text-indigo-200 transition hover:bg-indigo-500/25"
              >
                <GitBranch className="h-3.5 w-3.5" />
                <span>Allocation</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
