import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import {
  fetchAllocationExplanation,
  fetchInventoryBatch,
  fetchInventoryByNode,
  fetchInventoryBySku,
  fetchOrder,
  fetchPaymentCharge,
  fetchReservation,
  normalizeApiError,
  probeSystemHealth,
} from '../services/api';
import type {
  AllocationExplanationResponse,
  CheckoutAttemptLog,
  InventorySummary,
  PageId,
  SystemHealthSnapshot,
  TrackedOrderRecord,
  TrackedReservationRecord,
} from '../types/api';
import { SEEDED_SKUS } from '../utils/format';
import type { ToastItem, ToastType } from '../components/ToastContainer';

const STORAGE_ORDER_IDS = 'aptos_p1_tracked_order_ids';
const STORAGE_RES_IDS = 'aptos_p1_tracked_reservation_ids';
const STORAGE_CHECKOUT_LOGS = 'aptos_p1_checkout_logs';

function readStoredList<T>(key: string): T[] {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeStoredList<T>(key: string, items: T[]): void {
  try {
    localStorage.setItem(key, JSON.stringify(items));
  } catch {
    // Ignore storage quota errors
  }
}

interface DashboardContextValue {
  activePage: PageId;
  setActivePage: (page: PageId) => void;
  selectedAllocationOrderId: string;
  setSelectedAllocationOrderId: (id: string) => void;

  // Inventory
  inventoryItems: InventorySummary[];
  inventoryLoading: boolean;
  inventoryError: string | null;
  selectedNodeFilter: string;
  setSelectedNodeFilter: (node: string) => void;
  refreshInventoryCatalog: (nodeFilter?: string) => Promise<void>;
  lookupSingleInventory: (skuId: string, nodeId?: string) => Promise<InventorySummary | null>;

  // Tracked orders & reservations (IDs persisted; values always live-fetched from backend)
  trackedOrders: TrackedOrderRecord[];
  trackedReservations: TrackedReservationRecord[];
  ordersLoading: boolean;
  lookupOrderById: (
    orderId: string,
    idempotencyKey?: string,
    silent?: boolean,
  ) => Promise<TrackedOrderRecord | null>;
  lookupReservationById: (
    reservationId: string,
    idempotencyKey?: string,
    linkedOrderId?: string,
    silent?: boolean,
  ) => Promise<TrackedReservationRecord | null>;
  refreshTrackedRecords: () => Promise<void>;

  // Allocation explanation
  allocationData: AllocationExplanationResponse | null;
  allocationLoading: boolean;
  allocationError: string | null;
  loadAllocationExplanation: (orderId: string) => Promise<void>;

  // Checkout attempt telemetry (local UI request log)
  checkoutLogs: CheckoutAttemptLog[];
  recordCheckoutAttempt: (log: CheckoutAttemptLog) => void;

  // System health
  healthSnapshot: SystemHealthSnapshot | null;
  healthLoading: boolean;
  healthError: string | null;
  refreshHealth: (probeCount?: number) => Promise<void>;

  // Global refresh & toasts
  globalRefreshing: boolean;
  refreshAll: () => Promise<void>;
  toasts: ToastItem[];
  notify: (type: ToastType, title: string, message?: string) => void;
  dismissToast: (id: string) => void;
}

const DashboardContext = createContext<DashboardContextValue | null>(null);

export const DashboardProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [activePage, setActivePage] = useState<PageId>('overview');
  const [selectedAllocationOrderId, setSelectedAllocationOrderId] = useState<string>('');

  const [inventoryItems, setInventoryItems] = useState<InventorySummary[]>([]);
  const [inventoryLoading, setInventoryLoading] = useState<boolean>(false);
  const [inventoryError, setInventoryError] = useState<string | null>(null);
  const [selectedNodeFilter, setSelectedNodeFilter] = useState<string>('ALL');

  const [trackedOrders, setTrackedOrders] = useState<TrackedOrderRecord[]>([]);
  const [trackedReservations, setTrackedReservations] = useState<TrackedReservationRecord[]>([]);
  const [ordersLoading, setOrdersLoading] = useState<boolean>(false);

  const [allocationData, setAllocationData] =
    useState<AllocationExplanationResponse | null>(null);
  const [allocationLoading, setAllocationLoading] = useState<boolean>(false);
  const [allocationError, setAllocationError] = useState<string | null>(null);

  const [checkoutLogs, setCheckoutLogs] = useState<CheckoutAttemptLog[]>(() =>
    readStoredList<CheckoutAttemptLog>(STORAGE_CHECKOUT_LOGS),
  );

  const [healthSnapshot, setHealthSnapshot] = useState<SystemHealthSnapshot | null>(null);
  const [healthLoading, setHealthLoading] = useState<boolean>(false);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [globalRefreshing, setGlobalRefreshing] = useState<boolean>(false);

  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback(
    (type: ToastType, title: string, message?: string) => {
      const id = `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
      setToasts((prev) => [...prev.slice(-4), { id, type, title, message }]);
      setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 5000);
    },
    [],
  );

  const refreshHealth = useCallback(async (probeCount = 6) => {
    setHealthLoading(true);
    setHealthError(null);
    try {
      const snapshot = await probeSystemHealth(probeCount);
      setHealthSnapshot(snapshot);
    } catch (err) {
      const norm = normalizeApiError(err);
      setHealthError(norm.message);
    } finally {
      setHealthLoading(false);
    }
  }, []);

  const refreshInventoryCatalog = useCallback(
    async (nodeFilter?: string) => {
      const activeNode = nodeFilter ?? selectedNodeFilter;
      setInventoryLoading(true);
      setInventoryError(null);
      try {
        const nodeParam = activeNode && activeNode !== 'ALL' ? activeNode : null;
        const rows = await fetchInventoryBatch(SEEDED_SKUS, nodeParam, 10);
        setInventoryItems(rows);
      } catch (err) {
        const norm = normalizeApiError(err);
        setInventoryError(norm.message);
        notify('error', 'Inventory Load Failed', norm.message);
      } finally {
        setInventoryLoading(false);
      }
    },
    [notify, selectedNodeFilter],
  );

  const lookupSingleInventory = useCallback(
    async (skuId: string, nodeId?: string): Promise<InventorySummary | null> => {
      try {
        const row = nodeId
          ? await fetchInventoryByNode(skuId, nodeId)
          : await fetchInventoryBySku(skuId);
        setInventoryItems((prev) => {
          const exists = prev.some(
            (x) => x.sku_id === row.sku_id && (x.node_id ?? 'ALL') === (row.node_id ?? 'ALL'),
          );
          if (exists) {
            return prev.map((x) =>
              x.sku_id === row.sku_id && (x.node_id ?? 'ALL') === (row.node_id ?? 'ALL')
                ? row
                : x,
            );
          }
          return [row, ...prev];
        });
        return row;
      } catch (err) {
        const norm = normalizeApiError(err);
        notify('error', `Inventory Lookup Failed (${skuId})`, norm.message);
        return null;
      }
    },
    [notify],
  );

  const persistOrderId = useCallback((orderId: string) => {
    const existing = readStoredList<string>(STORAGE_ORDER_IDS);
    const next = [orderId, ...existing.filter((x) => x !== orderId)].slice(0, 50);
    writeStoredList(STORAGE_ORDER_IDS, next);
  }, []);

  const persistReservationId = useCallback((reservationId: string) => {
    const existing = readStoredList<string>(STORAGE_RES_IDS);
    const next = [reservationId, ...existing.filter((x) => x !== reservationId)].slice(0, 50);
    writeStoredList(STORAGE_RES_IDS, next);
  }, []);

  const lookupReservationById = useCallback(
    async (
      reservationId: string,
      idempotencyKey?: string,
      linkedOrderId?: string,
      silent = false,
    ): Promise<TrackedReservationRecord | null> => {
      try {
        const reservation = await fetchReservation(reservationId);
        persistReservationId(reservation.reservation_id);
        const record: TrackedReservationRecord = {
          reservation,
          idempotencyKey,
          linkedOrderId,
          lastCheckedAt: new Date().toISOString(),
        };
        setTrackedReservations((prev) => {
          const prevItem = prev.find(
            (x) => x.reservation.reservation_id === reservation.reservation_id,
          );
          const merged: TrackedReservationRecord = {
            ...record,
            idempotencyKey: idempotencyKey ?? prevItem?.idempotencyKey,
            linkedOrderId: linkedOrderId ?? prevItem?.linkedOrderId,
          };
          return [
            merged,
            ...prev.filter(
              (x) => x.reservation.reservation_id !== reservation.reservation_id,
            ),
          ];
        });
        if (!silent) {
          notify('success', 'Reservation Loaded', `${reservation.reservation_id} (${reservation.status})`);
        }
        return record;
      } catch (err) {
        const norm = normalizeApiError(err);
        if (!silent) {
          notify('error', 'Reservation Lookup Failed', norm.message);
        }
        return null;
      }
    },
    [notify, persistReservationId],
  );

  const lookupOrderById = useCallback(
    async (
      orderId: string,
      idempotencyKey?: string,
      silent = false,
    ): Promise<TrackedOrderRecord | null> => {
      try {
        const order = await fetchOrder(orderId);
        persistOrderId(order.order_id);
        const [reservation, charge] = await Promise.all([
          fetchReservation(order.reservation_id).catch(() => null),
          fetchPaymentCharge(order.order_id).catch(() => null),
        ]);
        if (reservation) {
          persistReservationId(reservation.reservation_id);
          setTrackedReservations((prev) => {
            const prevItem = prev.find(
              (x) => x.reservation.reservation_id === reservation.reservation_id,
            );
            const updated: TrackedReservationRecord = {
              reservation,
              idempotencyKey: prevItem?.idempotencyKey,
              linkedOrderId: order.order_id,
              lastCheckedAt: new Date().toISOString(),
            };
            return [
              updated,
              ...prev.filter(
                (x) => x.reservation.reservation_id !== reservation.reservation_id,
              ),
            ];
          });
        }

        const record: TrackedOrderRecord = {
          order,
          reservation,
          charge,
          idempotencyKey,
          lastCheckedAt: new Date().toISOString(),
        };
        setTrackedOrders((prev) => {
          const prevItem = prev.find((x) => x.order.order_id === order.order_id);
          const merged: TrackedOrderRecord = {
            ...record,
            idempotencyKey: idempotencyKey ?? prevItem?.idempotencyKey,
          };
          return [merged, ...prev.filter((x) => x.order.order_id !== order.order_id)];
        });
        if (!silent) {
          notify('success', 'Order Loaded', `${order.order_id} (${order.status})`);
        }
        return record;
      } catch (err) {
        const norm = normalizeApiError(err);
        if (!silent) {
          notify('error', 'Order Lookup Failed', norm.message);
        }
        return null;
      }
    },
    [notify, persistOrderId, persistReservationId],
  );

  const refreshTrackedRecords = useCallback(async () => {
    const orderIds = readStoredList<string>(STORAGE_ORDER_IDS);
    const resIds = readStoredList<string>(STORAGE_RES_IDS);
    if (orderIds.length === 0 && resIds.length === 0) return;
    setOrdersLoading(true);
    try {
      await Promise.all([
        ...orderIds.map((id) => lookupOrderById(id, undefined, true)),
        ...resIds.map((id) => lookupReservationById(id, undefined, undefined, true)),
      ]);
    } finally {
      setOrdersLoading(false);
    }
  }, [lookupOrderById, lookupReservationById]);

  const loadAllocationExplanation = useCallback(async (orderId: string) => {
    const clean = orderId.trim();
    if (!clean) return;
    setSelectedAllocationOrderId(clean);
    setAllocationLoading(true);
    setAllocationError(null);
    try {
      const data = await fetchAllocationExplanation(clean);
      setAllocationData(data);
    } catch (err) {
      const norm = normalizeApiError(err);
      setAllocationData(null);
      setAllocationError(norm.message);
    } finally {
      setAllocationLoading(false);
    }
  }, []);

  const recordCheckoutAttempt = useCallback((log: CheckoutAttemptLog) => {
    setCheckoutLogs((prev) => {
      const next = [log, ...prev].slice(0, 50);
      writeStoredList(STORAGE_CHECKOUT_LOGS, next);
      return next;
    });
  }, []);

  const refreshAll = useCallback(async () => {
    setGlobalRefreshing(true);
    try {
      await Promise.all([
        refreshHealth(6),
        refreshInventoryCatalog(),
        refreshTrackedRecords(),
      ]);
    } finally {
      setGlobalRefreshing(false);
    }
  }, [refreshHealth, refreshInventoryCatalog, refreshTrackedRecords]);

  useEffect(() => {
    void refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const value = useMemo<DashboardContextValue>(
    () => ({
      activePage,
      setActivePage,
      selectedAllocationOrderId,
      setSelectedAllocationOrderId,
      inventoryItems,
      inventoryLoading,
      inventoryError,
      selectedNodeFilter,
      setSelectedNodeFilter,
      refreshInventoryCatalog,
      lookupSingleInventory,
      trackedOrders,
      trackedReservations,
      ordersLoading,
      lookupOrderById,
      lookupReservationById,
      refreshTrackedRecords,
      allocationData,
      allocationLoading,
      allocationError,
      loadAllocationExplanation,
      checkoutLogs,
      recordCheckoutAttempt,
      healthSnapshot,
      healthLoading,
      healthError,
      refreshHealth,
      globalRefreshing,
      refreshAll,
      toasts,
      notify,
      dismissToast,
    }),
    [
      activePage,
      selectedAllocationOrderId,
      inventoryItems,
      inventoryLoading,
      inventoryError,
      selectedNodeFilter,
      refreshInventoryCatalog,
      lookupSingleInventory,
      trackedOrders,
      trackedReservations,
      ordersLoading,
      lookupOrderById,
      lookupReservationById,
      refreshTrackedRecords,
      allocationData,
      allocationLoading,
      allocationError,
      loadAllocationExplanation,
      checkoutLogs,
      recordCheckoutAttempt,
      healthSnapshot,
      healthLoading,
      healthError,
      refreshHealth,
      globalRefreshing,
      refreshAll,
      toasts,
      notify,
      dismissToast,
    ],
  );

  return (
    <DashboardContext.Provider value={value}>{children}</DashboardContext.Provider>
  );
};

export function useDashboardStore(): DashboardContextValue {
  const ctx = useContext(DashboardContext);
  if (!ctx) {
    throw new Error('useDashboardStore must be used inside DashboardProvider');
  }
  return ctx;
}
