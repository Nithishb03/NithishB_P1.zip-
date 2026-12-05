export type PageId =
  | 'overview'
  | 'inventory'
  | 'reservations'
  | 'orders'
  | 'allocation'
  | 'payments'
  | 'health';

export interface HealthResponse {
  status: string;
  replica_id: string;
  database: string;
}

export interface InventorySummary {
  sku_id: string;
  node_id: string | null;
  initial_qty: number;
  safety_stock: number;
  sellable_available: number;
  available_total: number;
  reserved: number;
  sold: number;
}

export interface ReservationItemRequest {
  sku_id: string;
  qty: number;
  preferred_node_id?: string | null;
}

export interface ReservationCreateRequest {
  items: ReservationItemRequest[];
  customer_lat?: number | null;
  customer_lon?: number | null;
  ttl_seconds?: number | null;
}

export interface ReservationItemResponse {
  sku_id: string;
  node_id: string;
  shard_id: number;
  qty: number;
}

export type ReservationStatus =
  | 'ACTIVE'
  | 'CHECKOUT_LOCKED'
  | 'COMMITTED'
  | 'RELEASED'
  | 'EXPIRED'
  | string;

export interface ReservationResponse {
  reservation_id: string;
  status: ReservationStatus;
  expires_at: string;
  items: ReservationItemResponse[];
}

export type MockPaymentOutcome =
  | 'succeed'
  | 'decline'
  | 'timeout_charged'
  | 'timeout_uncharged';

export interface CheckoutRequest {
  reservation_id?: string | null;
  items?: ReservationItemRequest[] | null;
  customer_lat?: number | null;
  customer_lon?: number | null;
  amount_cents: number;
}

export interface CheckoutResponse {
  order_id: string;
  reservation_id: string;
  status: string;
  payment_ref: string | null;
}

export interface OrderAllocation {
  sku_id: string;
  node_id: string;
  qty: number;
  distance_km: number;
}

export type OrderStatus =
  | 'PAYMENT_PENDING'
  | 'PAYMENT_UNKNOWN'
  | 'PAYMENT_SUCCEEDED'
  | 'ALLOCATING'
  | 'CONFIRMED'
  | 'PAYMENT_DECLINED'
  | string;

export interface OrderResponse {
  order_id: string;
  reservation_id: string;
  status: OrderStatus;
  payment_ref: string | null;
  allocations: OrderAllocation[];
  created_at: string;
  updated_at: string;
}

export interface ChosenNodeItem {
  sku_id: string;
  qty: number;
}

export interface ChosenNodeExplanation {
  node_id: string;
  node_type?: string;
  distance_km: number;
  items: ChosenNodeItem[];
  reason: string;
}

export interface SkippedCloserNode {
  node_id: string;
  distance_km: number;
  reason: string;
  detail?: string;
}

export interface SolverStats {
  strategy?: string;
  elapsed_ms?: number;
  time_limit_ms?: number;
  node_limit?: number;
  nodes_explored?: number;
  proven_optimal?: boolean;
  dominated_pruned?: number;
  candidates_considered?: number;
}

export interface BaselineComparison {
  beat_greedy?: boolean;
  shipments_saved?: number;
  distance_delta_km?: number;
  naive_greedy_shipments?: number;
  naive_greedy_distance_km?: number;
}

export interface AllocationExplanationDetail {
  order_id?: string;
  reservation_id?: string;
  chosen_nodes?: ChosenNodeExplanation[];
  solver_stats?: SolverStats;
  shipment_count?: number;
  total_distance_km?: number;
  baseline_comparison?: BaselineComparison;
  skipped_closer_nodes?: SkippedCloserNode[];
  committed_allocations?: OrderAllocation[];
}

export interface AllocationExplanationResponse {
  order_id: string;
  reservation_id: string;
  order_status: OrderStatus;
  allocations: OrderAllocation[];
  allocation_explanation: AllocationExplanationDetail;
}

export interface PaymentChargeResponse {
  charge_key: string;
  status: 'SUCCEEDED' | 'DECLINED' | 'NOT_FOUND' | 'UNKNOWN' | string;
  payment_ref: string | null;
}

export interface TrackedOrderRecord {
  order: OrderResponse;
  reservation?: ReservationResponse | null;
  charge?: PaymentChargeResponse | null;
  idempotencyKey?: string;
  lastCheckedAt: string;
}

export interface TrackedReservationRecord {
  reservation: ReservationResponse;
  linkedOrderId?: string;
  idempotencyKey?: string;
  lastCheckedAt: string;
}

export interface CheckoutAttemptLog {
  id: string;
  timestamp: string;
  idempotencyKey: string;
  mode: 'direct' | 'reservation';
  mockOutcome: string;
  httpStatus: number;
  replicaId: string | null;
  orderId?: string;
  reservationId?: string;
  orderStatus?: string;
  paymentRef?: string | null;
  isReplay: boolean;
  responseBody: unknown;
}

export type ServiceCheckState = 'healthy' | 'degraded' | 'down' | 'unchecked';

export interface ServiceProbeResult {
  id: 'nginx' | 'api-1' | 'api-2' | 'postgres' | 'payment-mock';
  name: string;
  endpoint: string;
  state: ServiceCheckState;
  latencyMs: number | null;
  detail: string;
  checkedAt: string;
}

export interface NginxProbeSample {
  seq: number;
  replicaId: string;
  status: number;
  latencyMs: number;
}

export interface SystemHealthSnapshot {
  services: ServiceProbeResult[];
  nginxSamples: NginxProbeSample[];
  lastUpdated: string;
}

export interface NormalizedApiError {
  status: number;
  code: string;
  message: string;
  replicaId: string | null;
  raw: unknown;
}
