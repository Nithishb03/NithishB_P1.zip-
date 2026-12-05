import React, { useMemo, useState } from 'react';
import { Clock, Plus, Search, Trash2 } from 'lucide-react';
import { CopyableId, EmptyState, ErrorBanner } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import { createReservation, normalizeApiError } from '../services/api';
import type { ReservationItemRequest, TrackedReservationRecord } from '../types/api';
import {
  formatTimeRemaining,
  formatTimestamp,
  generateIdempotencyKey,
  isValidUuid,
  SEEDED_SKUS,
  SEEDED_WAREHOUSES,
} from '../utils/format';

export const ReservationsPage: React.FC = () => {
  const {
    trackedReservations,
    lookupReservationById,
    setActivePage,
    notify,
  } = useDashboardStore();

  const [lookupUuid, setLookupUuid] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('ALL');
  const [selected, setSelected] = useState<TrackedReservationRecord | null>(null);

  const [items, setItems] = useState<ReservationItemRequest[]>([
    { sku_id: 'SKU-001', qty: 1, preferred_node_id: null },
  ]);
  const [ttlSeconds, setTtlSeconds] = useState<number>(120);
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() =>
    generateIdempotencyKey('res'),
  );
  const [submitting, setSubmitting] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const filtered = useMemo(() => {
    return trackedReservations.filter((rec) => {
      if (statusFilter !== 'ALL' && rec.reservation.status !== statusFilter) {
        return false;
      }
      return true;
    });
  }, [trackedReservations, statusFilter]);

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const id = lookupUuid.trim();
    if (!isValidUuid(id)) {
      notify('warning', 'Invalid Reservation ID', 'Enter a valid UUID.');
      return;
    }
    const rec = await lookupReservationById(id);
    if (rec) {
      setSelected(rec);
      setLookupUuid('');
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setCreateError(null);
    try {
      const cleanedItems = items.map((x) => ({
        sku_id: x.sku_id.trim(),
        qty: Number(x.qty),
        preferred_node_id: x.preferred_node_id?.trim() || null,
      }));
      const res = await createReservation(
        {
          items: cleanedItems,
          ttl_seconds: ttlSeconds,
        },
        idempotencyKey.trim(),
      );
      notify(
        'success',
        `HTTP ${res.status} (${res.replicaId ?? 'api'})`,
        res.data.reservation_id,
      );
      const rec = await lookupReservationById(
        res.data.reservation_id,
        idempotencyKey.trim(),
        undefined,
        true,
      );
      if (rec) setSelected(rec);
      setIdempotencyKey(generateIdempotencyKey('res'));
    } catch (err) {
      const norm = normalizeApiError(err);
      setCreateError(`[HTTP ${norm.status || 'ERR'}] ${norm.message}`);
      notify('error', `HTTP ${norm.status}`, norm.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
      {/* Create Reservation */}
      <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
          New Reservation
        </h2>

        <form onSubmit={handleCreate} className="mt-3.5 space-y-3">
          {createError && <ErrorBanner title="Rejected" message={createError} />}

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs text-zinc-400">Items</label>
              <button
                type="button"
                onClick={() =>
                  setItems((prev) => [
                    ...prev,
                    { sku_id: 'SKU-002', qty: 1, preferred_node_id: null },
                  ])
                }
                className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-400 hover:text-indigo-300"
              >
                <Plus className="h-3 w-3" /> Add
              </button>
            </div>

            {items.map((item, idx) => (
              <div
                key={idx}
                className="grid grid-cols-12 items-center gap-1.5 rounded-lg border border-white/[0.07] bg-[#09090b] p-1.5"
              >
                <select
                  value={item.sku_id}
                  onChange={(e) =>
                    setItems((prev) =>
                      prev.map((x, i) =>
                        i === idx ? { ...x, sku_id: e.target.value } : x,
                      ),
                    )
                  }
                  className="col-span-5 rounded border border-white/10 bg-[#141419] px-2 py-1 font-mono text-xs text-zinc-100 focus:outline-none"
                >
                  {SEEDED_SKUS.map((sku) => (
                    <option key={sku} value={sku}>
                      {sku}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={item.qty}
                  onChange={(e) =>
                    setItems((prev) =>
                      prev.map((x, i) =>
                        i === idx ? { ...x, qty: Number(e.target.value) } : x,
                      ),
                    )
                  }
                  className="col-span-2 rounded border border-white/10 bg-[#141419] px-2 py-1 font-mono text-xs text-zinc-100 focus:outline-none"
                />
                <select
                  value={item.preferred_node_id ?? ''}
                  onChange={(e) =>
                    setItems((prev) =>
                      prev.map((x, i) =>
                        i === idx
                          ? { ...x, preferred_node_id: e.target.value || null }
                          : x,
                      ),
                    )
                  }
                  className="col-span-4 rounded border border-white/10 bg-[#141419] px-2 py-1 font-mono text-xs text-zinc-300 focus:outline-none"
                >
                  <option value="">Auto</option>
                  {SEEDED_WAREHOUSES.map((wh) => (
                    <option key={wh} value={wh}>
                      {wh}
                    </option>
                  ))}
                </select>
                {items.length > 1 && (
                  <button
                    type="button"
                    onClick={() =>
                      setItems((prev) => prev.filter((_, i) => i !== idx))
                    }
                    className="col-span-1 flex justify-center text-zinc-500 hover:text-rose-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-zinc-400">TTL (s)</label>
              <input
                type="number"
                min={1}
                max={300}
                value={ttlSeconds}
                onChange={(e) => setTtlSeconds(Number(e.target.value))}
                className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-zinc-400">
                Idempotency-Key
              </label>
              <input
                type="text"
                value={idempotencyKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
                className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {submitting ? 'Reserving…' : 'Create Reservation'}
          </button>
        </form>
      </div>

      {/* Reservations Lookup & Table */}
      <div className="space-y-4 lg:col-span-2">
        <div className="flex flex-col gap-2.5 rounded-xl border border-white/[0.08] bg-[#101014] p-3.5 sm:flex-row sm:items-center sm:justify-between">
          <form onSubmit={handleLookup} className="flex flex-1 items-center gap-2">
            <div className="flex flex-1 items-center rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5">
              <Search className="mr-2 h-3.5 w-3.5 text-zinc-500" />
              <input
                type="text"
                value={lookupUuid}
                onChange={(e) => setLookupUuid(e.target.value)}
                placeholder="Reservation UUID…"
                className="w-full bg-transparent font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              className="rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
            >
              Lookup
            </button>
          </form>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter reservation status"
            className="rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5 text-xs text-zinc-200 focus:outline-none"
          >
            <option value="ALL">All Statuses</option>
            <option value="ACTIVE">ACTIVE</option>
            <option value="CHECKOUT_LOCKED">CHECKOUT_LOCKED</option>
            <option value="COMMITTED">COMMITTED</option>
            <option value="RELEASED">RELEASED</option>
            <option value="EXPIRED">EXPIRED</option>
          </select>
        </div>

        <div className="rounded-xl border border-white/[0.08] bg-[#101014]">
          {filtered.length === 0 ? (
            <div className="p-4">
              <EmptyState title="No reservations" icon={Clock} />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-[11px] uppercase tracking-wider text-zinc-500">
                    <th className="px-4 py-2.5 font-medium">Reservation ID</th>
                    <th className="px-4 py-2.5 font-medium">Order ID</th>
                    <th className="px-4 py-2.5 font-medium">Items</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                    <th className="px-4 py-2.5 font-medium">Expires</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {filtered.map((rec) => {
                    const r = rec.reservation;
                    return (
                      <tr
                        key={r.reservation_id}
                        onClick={() => setSelected(rec)}
                        className={`cursor-pointer transition ${
                          selected?.reservation.reservation_id === r.reservation_id
                            ? 'bg-indigo-500/[0.08]'
                            : 'hover:bg-white/[0.03]'
                        }`}
                      >
                        <td className="px-4 py-2 text-zinc-100">
                          <CopyableId value={r.reservation_id} />
                        </td>
                        <td className="px-4 py-2 text-zinc-400">
                          {rec.linkedOrderId ? (
                            <CopyableId value={rec.linkedOrderId} />
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className="px-4 py-2 font-mono text-zinc-300">
                          {r.items
                            .map((x) => `${x.sku_id}@${x.node_id}#${x.shard_id}×${x.qty}`)
                            .join(', ')}
                        </td>
                        <td className="px-4 py-2">
                          <StatusBadge value={r.status} />
                        </td>
                        <td className="px-4 py-2 text-zinc-400">
                          <div>{formatTimestamp(r.expires_at)}</div>
                          {r.status === 'ACTIVE' && (
                            <div className="font-mono text-[10px] text-amber-400">
                              {formatTimeRemaining(r.expires_at)}
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {selected && (
          <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CopyableId
                value={selected.reservation.reservation_id}
                truncate={false}
                className="text-zinc-200"
              />
              <div className="flex items-center gap-2">
                <StatusBadge value={selected.reservation.status} />
                {selected.reservation.status === 'ACTIVE' && (
                  <button
                    type="button"
                    onClick={() => setActivePage('payments')}
                    className="rounded-lg border border-emerald-500/30 bg-emerald-500/15 px-3 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/25"
                  >
                    Checkout
                  </button>
                )}
              </div>
            </div>

            <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {selected.reservation.items.map((line, i) => (
                <div
                  key={`${line.sku_id}-${line.node_id}-${line.shard_id}-${i}`}
                  className="flex items-center justify-between rounded-lg border border-white/[0.07] bg-[#141419] px-3 py-2 text-xs"
                >
                  <span className="font-mono text-zinc-200">
                    {line.sku_id} · {line.node_id} · shard {line.shard_id}
                  </span>
                  <span className="font-mono font-semibold text-indigo-300">
                    ×{line.qty}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
