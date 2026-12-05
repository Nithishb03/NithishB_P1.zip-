import React, { useState } from 'react';
import {
  Activity,
  Boxes,
  Clock,
  CreditCard,
  GitBranch,
  LayoutDashboard,
  Menu,
  RefreshCw,
  Search,
  ShoppingBag,
  X,
} from 'lucide-react';
import { useDashboardStore } from '../hooks/useDashboardStore';
import type { PageId } from '../types/api';
import { cn, isValidUuid } from '../utils/format';

interface NavItem {
  id: PageId;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

export const NAV_ITEMS: NavItem[] = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'inventory', label: 'Inventory', icon: Boxes },
  { id: 'reservations', label: 'Reservations', icon: Clock },
  { id: 'orders', label: 'Orders', icon: ShoppingBag },
  { id: 'allocation', label: 'Allocation', icon: GitBranch },
  { id: 'payments', label: 'Checkout & Payments', icon: CreditCard },
  { id: 'health', label: 'System Health', icon: Activity },
];

export const DashboardLayout: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const {
    activePage,
    setActivePage,
    healthSnapshot,
    globalRefreshing,
    refreshAll,
    lookupOrderById,
    lookupReservationById,
    setSelectedAllocationOrderId,
    notify,
  } = useDashboardStore();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [quickUuid, setQuickUuid] = useState('');
  const [quickMode, setQuickMode] = useState<'order' | 'reservation'>('order');
  const [quickBusy, setQuickBusy] = useState(false);

  const currentNav = NAV_ITEMS.find((n) => n.id === activePage) ?? NAV_ITEMS[0];

  const healthyCount =
    healthSnapshot?.services.filter((s) => s.state === 'healthy').length ?? 0;
  const totalServices = healthSnapshot?.services.length ?? 5;
  const allHealthy = healthSnapshot !== null && healthyCount === totalServices;

  const handleQuickLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = quickUuid.trim();
    if (!isValidUuid(trimmed)) {
      notify('warning', 'Invalid UUID', 'Enter a valid order or reservation UUID.');
      return;
    }
    setQuickBusy(true);
    try {
      if (quickMode === 'order') {
        const res = await lookupOrderById(trimmed);
        if (res) {
          setSelectedAllocationOrderId(trimmed);
          setActivePage('orders');
          setQuickUuid('');
        }
      } else {
        const res = await lookupReservationById(trimmed);
        if (res) {
          setActivePage('reservations');
          setQuickUuid('');
        }
      }
    } finally {
      setQuickBusy(false);
    }
  };

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between">
      <div>
        {/* Brand */}
        <div className="flex h-14 items-center justify-between border-b border-white/[0.08] px-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-cyan-500 text-xs font-bold text-white shadow-lg shadow-indigo-500/20">
              A1
            </div>
            <div>
              <span className="text-sm font-semibold tracking-tight text-zinc-100">
                APTOS P1
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="rounded-lg p-1 text-zinc-400 hover:bg-white/5 hover:text-zinc-200 lg:hidden"
            aria-label="Close sidebar"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Navigation */}
        <nav className="space-y-1 px-2.5 py-4" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setActivePage(item.id);
                  setMobileOpen(false);
                }}
                className={cn(
                  'group flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-[13px] font-medium transition-all',
                  active
                    ? 'bg-white/[0.08] text-zinc-100 shadow-inner ring-1 ring-white/[0.08]'
                    : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200',
                )}
              >
                <Icon
                  className={cn(
                    'h-4 w-4 shrink-0 transition-colors',
                    active
                      ? 'text-indigo-400'
                      : 'text-zinc-500 group-hover:text-zinc-300',
                  )}
                />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      {/* Footer health indicator */}
      <div className="border-t border-white/[0.08] p-3">
        <button
          type="button"
          onClick={() => {
            setActivePage('health');
            setMobileOpen(false);
          }}
          className="flex w-full items-center justify-between rounded-lg border border-white/[0.07] bg-[#141419] px-3 py-2.5 text-left transition hover:border-white/[0.14]"
        >
          <div className="min-w-0">
            <p className="text-[11px] font-medium text-zinc-300">Cluster</p>
            <p className="truncate text-[10px] text-zinc-500">
              {healthSnapshot
                ? `${healthyCount}/${totalServices} healthy`
                : 'Checking…'}
            </p>
          </div>
          <span
            className={cn(
              'h-2 w-2 shrink-0 rounded-full',
              !healthSnapshot
                ? 'animate-pulse bg-zinc-500'
                : allHealthy
                  ? 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.7)]'
                  : healthyCount > 0
                    ? 'bg-amber-400'
                    : 'bg-rose-400',
            )}
          />
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-[#09090b] text-zinc-100">
      {/* Desktop Sidebar */}
      <aside className="hidden w-60 shrink-0 border-r border-white/[0.08] bg-[#0c0c10] lg:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/70 backdrop-blur-sm"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-50 w-64 border-r border-white/[0.08] bg-[#0c0c10]">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Bar */}
        <header className="sticky top-0 z-30 border-b border-white/[0.08] bg-[#09090b]/85 backdrop-blur-md">
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setMobileOpen(true)}
                className="rounded-lg border border-white/10 bg-zinc-900 p-1.5 text-zinc-300 hover:bg-zinc-800 lg:hidden"
                aria-label="Open navigation"
              >
                <Menu className="h-4 w-4" />
              </button>
              <h1 className="text-sm font-semibold tracking-tight text-zinc-100 sm:text-base">
                {currentNav.label}
              </h1>
            </div>

            <div className="flex flex-1 items-center justify-end gap-2 sm:flex-initial">
              <form
                onSubmit={handleQuickLookup}
                className="hidden items-center overflow-hidden rounded-lg border border-white/[0.09] bg-[#101014] md:flex"
              >
                <select
                  value={quickMode}
                  onChange={(e) =>
                    setQuickMode(e.target.value as 'order' | 'reservation')
                  }
                  aria-label="Lookup target"
                  className="border-r border-white/[0.08] bg-transparent px-2.5 py-1.5 text-[11px] text-zinc-300 focus:outline-none"
                >
                  <option value="order" className="bg-zinc-900">
                    Order ID
                  </option>
                  <option value="reservation" className="bg-zinc-900">
                    Reservation ID
                  </option>
                </select>
                <div className="flex items-center px-2.5">
                  <Search className="mr-1.5 h-3.5 w-3.5 text-zinc-500" />
                  <input
                    type="text"
                    value={quickUuid}
                    onChange={(e) => setQuickUuid(e.target.value)}
                    placeholder="Lookup UUID…"
                    className="w-44 bg-transparent py-1.5 font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none lg:w-56"
                  />
                </div>
                <button
                  type="submit"
                  disabled={quickBusy}
                  className="border-l border-white/[0.08] bg-white/[0.04] px-3 py-1.5 text-[11px] font-medium text-zinc-200 transition hover:bg-white/[0.09] disabled:opacity-50"
                >
                  {quickBusy ? '…' : 'Go'}
                </button>
              </form>

              <button
                type="button"
                onClick={() => void refreshAll()}
                disabled={globalRefreshing}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#141419] px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-white/20 hover:bg-zinc-800 disabled:opacity-50"
              >
                <RefreshCw
                  className={cn('h-3.5 w-3.5', globalRefreshing && 'animate-spin')}
                />
                <span>Refresh</span>
              </button>
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
          {children}
        </main>
      </div>
    </div>
  );
};
