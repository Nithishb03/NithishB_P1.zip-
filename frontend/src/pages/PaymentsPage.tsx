import React, { useEffect, useState } from 'react';
import { CreditCard, Loader2, Play, Repeat } from 'lucide-react';
import { CopyableId, EmptyState, ErrorBanner } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import { fetchOrder, normalizeApiError, submitCheckout } from '../services/api';
import type { CheckoutRequest, MockPaymentOutcome } from '../types/api';
import {
  formatTimestamp,
  generateIdempotencyKey,
  SEEDED_SKUS,
  SEEDED_WAREHOUSES,
} from '../utils/format';

export const PaymentsPage: React.FC = () => {
  const {
    trackedOrders,
    trackedReservations,
    checkoutLogs,
    recordCheckoutAttempt,
    lookupOrderById,
    setActivePage,
    setSelectedAllocationOrderId,
    notify,
  } = useDashboardStore();

  const [mode, setMode] = useState<'direct' | 'reservation'>('direct');
  const [skuId, setSkuId] = useState('SKU-001');
  const [qty, setQty] = useState(1);
  const [preferredNode, setPreferredNode] = useState('');
  const [reservationId, setReservationId] = useState('');
  const [amountCents, setAmountCents] = useState(1000);
  const [mockOutcome, setMockOutcome] = useState<MockPaymentOutcome | ''>('succeed');
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    generateIdempotencyKey('chk'),
  );
  const [lastPayload, setLastPayload] = useState<CheckoutRequest | null>(null);
  const [lastKey, setLastKey] = useState<string>('');

  const [submitting, setSubmitting] = useState(false);
  const [checkoutError, setCheckoutError] = useState<string | null>(null);
  const [reconcilingOrderId, setReconcilingOrderId] = useState<string | null>(null);

  const activeReservations = trackedReservations.filter(
    (r) => r.reservation.status === 'ACTIVE',
  );

  useEffect(() => {
    if (!reconcilingOrderId) return;
    let cancelled = false;
    let attempts = 0;

    const timer = setInterval(async () => {
      attempts += 1;
      try {
        const latest = await fetchOrder(reconcilingOrderId);
        if (
          latest.status === 'CONFIRMED' ||
          latest.status === 'PAYMENT_DECLINED' ||
          attempts >= 20
        ) {
          if (!cancelled) {
            await lookupOrderById(reconcilingOrderId, undefined, true);
            setReconcilingOrderId(null);
            notify(
              latest.status === 'CONFIRMED' ? 'success' : 'warning',
              'Saga Reconciled',
              `${reconcilingOrderId.slice(0, 8)}… → ${latest.status}`,
            );
          }
        }
      } catch {
        // Keep polling until max attempts
      }
    }, 1500);

    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [reconcilingOrderId, lookupOrderById, notify]);

  const buildPayload = (): CheckoutRequest => {
    if (mode === 'reservation') {
      return {
        reservation_id: reservationId.trim(),
        amount_cents: Number(amountCents),
      };
    }
    return {
      items: [
        {
          sku_id: skuId.trim(),
          qty: Number(qty),
          preferred_node_id: preferredNode.trim() || null,
        },
      ],
      amount_cents: Number(amountCents),
    };
  };

  const executeCheckout = async (
    payload: CheckoutRequest,
    key: string,
    isReplay: boolean,
  ) => {
    setSubmitting(true);
    setCheckoutError(null);
    try {
      const res = await submitCheckout(payload, key, { mockOutcome });
      setLastPayload(payload);
      setLastKey(key);

      recordCheckoutAttempt({
        id: `${Date.now()}-${Math.random().toString(16).slice(2, 7)}`,
        timestamp: new Date().toISOString(),
        idempotencyKey: key,
        mode,
        mockOutcome: mockOutcome || 'random',
        httpStatus: res.status,
        replicaId: res.replicaId,
        orderId: res.data.order_id,
        reservationId: res.data.reservation_id,
        orderStatus: res.data.status,
        paymentRef: res.data.payment_ref,
        isReplay,
        responseBody: res.data,
      });

      if (res.data.order_id) {
        await lookupOrderById(res.data.order_id, key, true);
      }

      if (res.status === 201) {
        notify('success', `HTTP 201 · ${res.replicaId ?? 'api'}`, res.data.order_id);
      } else if (res.status === 202) {
        notify('warning', `HTTP 202 · PAYMENT_UNKNOWN`, res.data.order_id);
        if (res.data.order_id) setReconcilingOrderId(res.data.order_id);
      } else if (res.status === 402) {
        notify('warning', `HTTP 402 · PAYMENT_DECLINED`, res.data.order_id);
      }

      if (!isReplay) {
        setIdempotencyKey(generateIdempotencyKey('chk'));
      }
    } catch (err) {
      const norm = normalizeApiError(err);
      setLastPayload(payload);
      setLastKey(key);
      setCheckoutError(`[HTTP ${norm.status || 'ERR'}] ${norm.message}`);
      recordCheckoutAttempt({
        id: `${Date.now()}-${Math.random().toString(16).slice(2, 7)}`,
        timestamp: new Date().toISOString(),
        idempotencyKey: key,
        mode,
        mockOutcome: mockOutcome || 'random',
        httpStatus: norm.status,
        replicaId: norm.replicaId,
        isReplay,
        responseBody: norm.raw,
      });
      notify('error', `HTTP ${norm.status}`, norm.message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void executeCheckout(buildPayload(), idempotencyKey.trim(), false);
  };

  const handleReplay = () => {
    if (!lastPayload || !lastKey) return;
    void executeCheckout(lastPayload, lastKey, true);
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-5">
      {/* Checkout Form */}
      <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4 lg:col-span-2">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Checkout
          </h2>
          <div className="flex rounded-lg border border-white/10 bg-[#09090b] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setMode('direct')}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                mode === 'direct' ? 'bg-white/10 text-zinc-100' : 'text-zinc-500'
              }`}
            >
              Direct
            </button>
            <button
              type="button"
              onClick={() => setMode('reservation')}
              className={`rounded-md px-2.5 py-1 font-medium transition ${
                mode === 'reservation' ? 'bg-white/10 text-zinc-100' : 'text-zinc-500'
              }`}
            >
              Reservation
            </button>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-3.5 space-y-3">
          {checkoutError && <ErrorBanner title="Rejected" message={checkoutError} />}

          {reconcilingOrderId && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <span className="font-mono">{reconcilingOrderId.slice(0, 12)}…</span>
            </div>
          )}

          {mode === 'direct' ? (
            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1 block text-[11px] text-zinc-400">SKU</label>
                <select
                  value={skuId}
                  onChange={(e) => setSkuId(e.target.value)}
                  className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
                >
                  {SEEDED_SKUS.map((sku) => (
                    <option key={sku} value={sku}>
                      {sku}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-zinc-400">Qty</label>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={qty}
                  onChange={(e) => setQty(Number(e.target.value))}
                  className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-zinc-400">Node</label>
                <select
                  value={preferredNode}
                  onChange={(e) => setPreferredNode(e.target.value)}
                  className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2 py-1.5 font-mono text-xs text-zinc-200 focus:outline-none"
                >
                  <option value="">Auto</option>
                  {SEEDED_WAREHOUSES.map((w) => (
                    <option key={w} value={w}>
                      {w}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          ) : (
            <div>
              <label className="mb-1 block text-[11px] text-zinc-400">
                Reservation ID
              </label>
              <input
                type="text"
                value={reservationId}
                onChange={(e) => setReservationId(e.target.value)}
                placeholder="Reservation UUID…"
                className="w-full rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
              />
              {activeReservations.length > 0 && (
                <select
                  value=""
                  onChange={(e) => {
                    if (e.target.value) setReservationId(e.target.value);
                  }}
                  className="mt-1.5 w-full rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1 font-mono text-[11px] text-zinc-300 focus:outline-none"
                >
                  <option value="">Active reservations…</option>
                  {activeReservations.map((r) => (
                    <option
                      key={r.reservation.reservation_id}
                      value={r.reservation.reservation_id}
                    >
                      {r.reservation.reservation_id}
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-[11px] text-zinc-400">
                Amount (cents)
              </label>
              <input
                type="number"
                min={1}
                value={amountCents}
                onChange={(e) => setAmountCents(Number(e.target.value))}
                className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-zinc-400">
                X-Mock-Outcome
              </label>
              <select
                value={mockOutcome}
                onChange={(e) =>
                  setMockOutcome(e.target.value as MockPaymentOutcome | '')
                }
                className="w-full rounded-lg border border-white/10 bg-[#09090b] px-2 py-1.5 font-mono text-xs text-zinc-100 focus:outline-none"
              >
                <option value="succeed">succeed</option>
                <option value="decline">decline</option>
                <option value="timeout_charged">timeout_charged</option>
                <option value="timeout_uncharged">timeout_uncharged</option>
                <option value="">random</option>
              </select>
            </div>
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

          <div className="flex gap-2">
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              <span>{submitting ? 'Submitting…' : 'Checkout'}</span>
            </button>
            <button
              type="button"
              disabled={submitting || !lastPayload}
              onClick={handleReplay}
              title="Replay last request with same Idempotency-Key"
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#141419] px-3 py-2 text-xs font-medium text-zinc-200 transition hover:bg-white/10 disabled:opacity-40"
            >
              <Repeat className="h-3.5 w-3.5" />
              <span>Replay</span>
            </button>
          </div>
        </form>
      </div>

      {/* Payment & Checkout Results */}
      <div className="space-y-4 lg:col-span-3">
        <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Payment &amp; Saga Status ({trackedOrders.length})
          </h3>

          {trackedOrders.length === 0 ? (
            <EmptyState title="No orders tracked" icon={CreditCard} />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-white/[0.08] text-[11px] uppercase tracking-wider text-zinc-500">
                    <th className="pb-2 pr-3 font-medium">Order</th>
                    <th className="pb-2 pr-3 font-medium">Order Status</th>
                    <th className="pb-2 pr-3 font-medium">Payment</th>
                    <th className="pb-2 pr-3 font-medium">Payment Ref</th>
                    <th className="pb-2 font-medium">Reservation</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {trackedOrders.map((rec) => {
                    const o = rec.order;
                    return (
                      <tr
                        key={o.order_id}
                        onClick={() => {
                          setSelectedAllocationOrderId(o.order_id);
                          setActivePage('allocation');
                        }}
                        className="cursor-pointer transition hover:bg-white/[0.03]"
                      >
                        <td className="py-2 pr-3">
                          <CopyableId value={o.order_id} />
                        </td>
                        <td className="py-2 pr-3">
                          <StatusBadge value={o.status} />
                        </td>
                        <td className="py-2 pr-3">
                          <StatusBadge value={rec.charge?.status ?? 'UNKNOWN'} />
                        </td>
                        <td className="py-2 pr-3 font-mono text-[11px] text-zinc-400">
                          {o.payment_ref ?? '—'}
                        </td>
                        <td className="py-2">
                          {rec.reservation ? (
                            <StatusBadge value={rec.reservation.status} />
                          ) : (
                            <span className="text-zinc-500">—</span>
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

        <div className="rounded-xl border border-white/[0.08] bg-[#101014] p-4">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Attempt Log ({checkoutLogs.length})
          </h3>
          {checkoutLogs.length === 0 ? (
            <EmptyState title="No checkout attempts" />
          ) : (
            <div className="max-h-60 space-y-2 overflow-y-auto pr-1">
              {checkoutLogs.map((log) => (
                <div
                  key={log.id}
                  className="rounded-lg border border-white/[0.07] bg-[#141419] p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <StatusBadge
                        value={`HTTP ${log.httpStatus}`}
                        tone={
                          log.httpStatus === 201
                            ? 'emerald'
                            : log.httpStatus === 202
                              ? 'amber'
                              : 'rose'
                        }
                      />
                      {log.isReplay && (
                        <StatusBadge value="REPLAY" tone="cyan" dot={false} />
                      )}
                      <span className="font-mono text-[11px] text-zinc-400">
                        {log.replicaId ?? '—'} · {log.mockOutcome}
                      </span>
                    </div>
                    <span className="text-[11px] text-zinc-500">
                      {formatTimestamp(log.timestamp)}
                    </span>
                  </div>
                  <div className="mt-1 truncate font-mono text-[11px] text-zinc-400">
                    {log.idempotencyKey}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
