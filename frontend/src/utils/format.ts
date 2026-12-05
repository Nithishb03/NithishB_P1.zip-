export const SEEDED_SKUS: string[] = Array.from({ length: 50 }, (_, idx) => {
  const num = String(idx + 1).padStart(3, '0');
  return `SKU-${num}`;
});

export const SEEDED_WAREHOUSES: string[] = ['W1', 'W2', 'W3', 'W4', 'W5'];

export function generateIdempotencyKey(prefix = 'ui'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export function shortUuid(value: string | null | undefined, head = 8, tail = 4): string {
  if (!value) return '—';
  if (value.length <= head + tail + 3) return value;
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatTimeRemaining(expiresAt: string | null | undefined): string {
  if (!expiresAt) return '—';
  const target = new Date(expiresAt).getTime();
  if (Number.isNaN(target)) return '—';
  const diffSec = Math.floor((target - Date.now()) / 1000);
  if (diffSec <= 0) return 'Expired window';
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
}

export function isValidUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
    value.trim(),
  );
}

export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ');
}
