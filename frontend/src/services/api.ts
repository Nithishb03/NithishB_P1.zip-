import axios, { AxiosError, AxiosResponse } from 'axios';
import type {
  AllocationExplanationResponse,
  CheckoutRequest,
  CheckoutResponse,
  HealthResponse,
  InventorySummary,
  MockPaymentOutcome,
  NginxProbeSample,
  NormalizedApiError,
  OrderResponse,
  PaymentChargeResponse,
  ReservationCreateRequest,
  ReservationResponse,
  ServiceProbeResult,
  SystemHealthSnapshot,
} from '../types/api';

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api';
export const API1_BASE_URL = import.meta.env.VITE_API1_BASE_URL || '/api-replica-1';
export const PAYMENT_BASE_URL = import.meta.env.VITE_PAYMENT_BASE_URL || '/payment-api';

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15000,
});

const api1Client = axios.create({
  baseURL: API1_BASE_URL,
  timeout: 6000,
});

const paymentClient = axios.create({
  baseURL: PAYMENT_BASE_URL,
  timeout: 6000,
});

export function extractReplicaId(headers: unknown): string | null {
  if (!headers || typeof headers !== 'object') return null;
  const h = headers as Record<string, unknown>;
  const val = h['x-replica-id'] ?? h['X-Replica-Id'];
  return typeof val === 'string' ? val : null;
}

export function normalizeApiError(err: unknown): NormalizedApiError {
  if (axios.isAxiosError(err)) {
    const ax = err as AxiosError<Record<string, unknown>>;
    const status = ax.response?.status ?? 0;
    const data = ax.response?.data;
    const replicaId = extractReplicaId(ax.response?.headers);

    if (data && typeof data === 'object') {
      if (data.detail && typeof data.detail === 'object') {
        const detail = data.detail as Record<string, unknown>;
        const code = String(detail.error ?? 'API_ERROR');
        const msg = detail.sku_id
          ? `${code}: ${String(detail.sku_id)} (requested qty ${String(detail.qty ?? '?')}${
              detail.preferred_node_id ? ` on ${String(detail.preferred_node_id)}` : ''
            })`
          : JSON.stringify(detail);
        return { status, code, message: msg, replicaId, raw: data };
      }
      if (typeof data.error === 'string') {
        return {
          status,
          code: data.error,
          message: typeof data.message === 'string' ? data.message : data.error,
          replicaId,
          raw: data,
        };
      }
      if (typeof data.detail === 'string') {
        return { status, code: 'HTTP_ERROR', message: data.detail, replicaId, raw: data };
      }
      if (Array.isArray(data.detail)) {
        const first = data.detail[0] as Record<string, unknown> | undefined;
        return {
          status,
          code: 'VALIDATION_ERROR',
          message: first?.msg ? String(first.msg) : 'Request validation failed',
          replicaId,
          raw: data,
        };
      }
    }

    return {
      status,
      code: ax.code || 'NETWORK_ERROR',
      message: ax.message || 'Unable to reach backend API',
      replicaId,
      raw: data ?? null,
    };
  }

  return {
    status: 0,
    code: 'UNKNOWN_ERROR',
    message: err instanceof Error ? err.message : 'Unexpected error',
    replicaId: null,
    raw: err,
  };
}

export interface ApiResult<T> {
  data: T;
  status: number;
  replicaId: string | null;
}

function wrapResponse<T>(res: AxiosResponse<T>): ApiResult<T> {
  return {
    data: res.data,
    status: res.status,
    replicaId: extractReplicaId(res.headers),
  };
}

export async function fetchInventoryBySku(skuId: string): Promise<InventorySummary> {
  const res = await apiClient.get<InventorySummary>(
    `/inventory/${encodeURIComponent(skuId.trim())}`,
  );
  return res.data;
}

export async function fetchInventoryByNode(
  skuId: string,
  nodeId: string,
): Promise<InventorySummary> {
  const res = await apiClient.get<InventorySummary>(
    `/inventory/${encodeURIComponent(skuId.trim())}/${encodeURIComponent(nodeId.trim())}`,
  );
  return res.data;
}

export async function fetchInventoryBatch(
  skuIds: string[],
  nodeId?: string | null,
  concurrency = 10,
): Promise<InventorySummary[]> {
  const results: InventorySummary[] = new Array(skuIds.length);
  let cursor = 0;

  async function worker() {
    while (cursor < skuIds.length) {
      const idx = cursor++;
      const sku = skuIds[idx];
      results[idx] = nodeId
        ? await fetchInventoryByNode(sku, nodeId)
        : await fetchInventoryBySku(sku);
    }
  }

  const workerCount = Math.min(concurrency, Math.max(1, skuIds.length));
  await Promise.all(Array.from({ length: workerCount }, () => worker()));
  return results;
}

export async function createReservation(
  payload: ReservationCreateRequest,
  idempotencyKey: string,
  testDelayMs?: number,
): Promise<ApiResult<ReservationResponse>> {
  const headers: Record<string, string> = {
    'Idempotency-Key': idempotencyKey,
  };
  if (typeof testDelayMs === 'number' && testDelayMs > 0) {
    headers['X-Test-Delay-Ms'] = String(testDelayMs);
  }
  const res = await apiClient.post<ReservationResponse>('/reservations', payload, { headers });
  return wrapResponse(res);
}

export async function fetchReservation(reservationId: string): Promise<ReservationResponse> {
  const res = await apiClient.get<ReservationResponse>(
    `/reservations/${encodeURIComponent(reservationId.trim())}`,
  );
  return res.data;
}

export interface SubmitCheckoutOptions {
  mockOutcome?: MockPaymentOutcome | '';
  testDelayMs?: number;
}

export async function submitCheckout(
  payload: CheckoutRequest,
  idempotencyKey: string,
  options?: SubmitCheckoutOptions,
): Promise<ApiResult<CheckoutResponse>> {
  const headers: Record<string, string> = {
    'Idempotency-Key': idempotencyKey,
  };
  if (options?.mockOutcome) {
    headers['X-Mock-Outcome'] = options.mockOutcome;
  }
  if (typeof options?.testDelayMs === 'number' && options.testDelayMs > 0) {
    headers['X-Test-Delay-Ms'] = String(options.testDelayMs);
  }

  // Note: 201 and 202 are resolved normally; 402/409 throw AxiosError unless validated.
  // We accept 201, 202, and 402 as structured saga responses while throwing on 400/404/409/5xx.
  const res = await apiClient.post<CheckoutResponse>('/checkout', payload, {
    headers,
    validateStatus: (s) => s === 200 || s === 201 || s === 202 || s === 402,
  });
  return wrapResponse(res);
}

export async function fetchOrder(orderId: string): Promise<OrderResponse> {
  const res = await apiClient.get<OrderResponse>(
    `/orders/${encodeURIComponent(orderId.trim())}`,
  );
  return res.data;
}

export async function fetchAllocationExplanation(
  orderId: string,
): Promise<AllocationExplanationResponse> {
  const res = await apiClient.get<AllocationExplanationResponse>(
    `/orders/${encodeURIComponent(orderId.trim())}/allocation-explanation`,
  );
  return res.data;
}

export async function fetchPaymentCharge(orderId: string): Promise<PaymentChargeResponse> {
  const res = await paymentClient.get<PaymentChargeResponse>(
    `/charges/${encodeURIComponent(orderId.trim())}`,
  );
  return res.data;
}

export async function probeNginxRoundRobin(count = 6): Promise<NginxProbeSample[]> {
  const samples: NginxProbeSample[] = [];
  for (let i = 0; i < count; i += 1) {
    const start = performance.now();
    try {
      const res = await apiClient.get<HealthResponse>('/health', {
        params: { _probe: `${Date.now()}-${i}` },
      });
      const latencyMs = Math.round(performance.now() - start);
      const replicaId =
        extractReplicaId(res.headers) || res.data?.replica_id || 'unknown';
      samples.push({
        seq: i + 1,
        replicaId,
        status: res.status,
        latencyMs,
      });
    } catch (err) {
      const normalized = normalizeApiError(err);
      samples.push({
        seq: i + 1,
        replicaId: normalized.replicaId || 'unreachable',
        status: normalized.status || 0,
        latencyMs: Math.round(performance.now() - start),
      });
    }
  }
  return samples;
}

export async function probeSystemHealth(roundRobinCount = 6): Promise<SystemHealthSnapshot> {
  const checkedAt = new Date().toISOString();

  // Direct api-1 probe (:8002)
  const api1Promise = (async (): Promise<ServiceProbeResult> => {
    const start = performance.now();
    try {
      const res = await api1Client.get<HealthResponse>('/health');
      const latencyMs = Math.round(performance.now() - start);
      const ok = res.status === 200 && res.data.status === 'ok';
      return {
        id: 'api-1',
        name: 'API Replica 1 (api-1)',
        endpoint: `${API1_BASE_URL}/health`,
        state: ok ? 'healthy' : 'degraded',
        latencyMs,
        detail: `replica_id=${res.data.replica_id}, database=${res.data.database}`,
        checkedAt,
      };
    } catch (err) {
      const norm = normalizeApiError(err);
      return {
        id: 'api-1',
        name: 'API Replica 1 (api-1)',
        endpoint: `${API1_BASE_URL}/health`,
        state: 'down',
        latencyMs: Math.round(performance.now() - start),
        detail: norm.message,
        checkedAt,
      };
    }
  })();

  // Payment mock probe (:8001)
  const paymentPromise = (async (): Promise<ServiceProbeResult> => {
    const start = performance.now();
    try {
      const res = await paymentClient.get<{ status: string }>('/health');
      const latencyMs = Math.round(performance.now() - start);
      const ok = res.status === 200 && res.data.status === 'ok';
      return {
        id: 'payment-mock',
        name: 'Payment Simulator (payment-mock)',
        endpoint: `${PAYMENT_BASE_URL}/health`,
        state: ok ? 'healthy' : 'degraded',
        latencyMs,
        detail: `status=${res.data.status}`,
        checkedAt,
      };
    } catch (err) {
      const norm = normalizeApiError(err);
      return {
        id: 'payment-mock',
        name: 'Payment Simulator (payment-mock)',
        endpoint: `${PAYMENT_BASE_URL}/health`,
        state: 'down',
        latencyMs: Math.round(performance.now() - start),
        detail: norm.message,
        checkedAt,
      };
    }
  })();

  // Nginx + api-2 probe via round-robin /health
  const nginxSamplesPromise = (async () => {
    const samples = await probeNginxRoundRobin(roundRobinCount);
    const okSamples = samples.filter((s) => s.status === 200);
    const avgLatency =
      okSamples.length > 0
        ? Math.round(okSamples.reduce((acc, s) => acc + s.latencyMs, 0) / okSamples.length)
        : null;

    // Fetch one full HealthResponse to inspect database field directly
    let dbOk = false;
    let dbDetail = 'Not checked';
    try {
      const res = await apiClient.get<HealthResponse>('/health');
      dbOk = res.data.database === 'ok';
      dbDetail = `database=${res.data.database} (reported by ${res.data.replica_id})`;
    } catch (err) {
      dbDetail = normalizeApiError(err).message;
    }

    const sawApi2 = okSamples.some((s) => s.replicaId === 'api-2');
    const sawApi1 = okSamples.some((s) => s.replicaId === 'api-1');

    const nginxResult: ServiceProbeResult = {
      id: 'nginx',
      name: 'Nginx Load Balancer',
      endpoint: `${API_BASE_URL}/health`,
      state:
        okSamples.length === samples.length
          ? 'healthy'
          : okSamples.length > 0
            ? 'degraded'
            : 'down',
      latencyMs: avgLatency,
      detail: `${okSamples.length}/${samples.length} HTTP 200 (api-1=${
        okSamples.filter((s) => s.replicaId === 'api-1').length
      }, api-2=${okSamples.filter((s) => s.replicaId === 'api-2').length})`,
      checkedAt,
    };

    const api2LatencyList = okSamples
      .filter((s) => s.replicaId === 'api-2')
      .map((s) => s.latencyMs);
    const api2Avg =
      api2LatencyList.length > 0
        ? Math.round(api2LatencyList.reduce((a, b) => a + b, 0) / api2LatencyList.length)
        : null;

    const api2Result: ServiceProbeResult = {
      id: 'api-2',
      name: 'API Replica 2 (api-2)',
      endpoint: `${API_BASE_URL}/health (via Nginx)`,
      state: sawApi2 ? 'healthy' : okSamples.length > 0 ? 'degraded' : 'down',
      latencyMs: api2Avg,
      detail: sawApi2
        ? `Observed ${api2LatencyList.length}/${samples.length} responses from X-Replica-Id: api-2 (port 8000 internal)`
        : sawApi1
          ? 'Only api-1 responded across Nginx probes; api-2 may be stopped or unrouted'
          : 'Nginx did not return any healthy replica response',
      checkedAt,
    };

    const pgResult: ServiceProbeResult = {
      id: 'postgres',
      name: 'PostgreSQL 17',
      endpoint: 'Reported via /health',
      state: dbOk ? 'healthy' : okSamples.length > 0 ? 'degraded' : 'down',
      latencyMs: avgLatency,
      detail: dbDetail,
      checkedAt,
    };

    return { nginxResult, api2Result, pgResult, samples };
  })();

  const [api1Result, paymentResult, nginxBundle] = await Promise.all([
    api1Promise,
    paymentPromise,
    nginxSamplesPromise,
  ]);

  return {
    services: [
      nginxBundle.nginxResult,
      api1Result,
      nginxBundle.api2Result,
      nginxBundle.pgResult,
      paymentResult,
    ],
    nginxSamples: nginxBundle.samples,
    lastUpdated: checkedAt,
  };
}
