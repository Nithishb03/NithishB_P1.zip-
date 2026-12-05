import React, { useMemo, useState } from 'react';
import {
  CheckCircle2,
  Filter,
  Loader2,
  PackageCheck,
  Search,
  ShieldAlert,
  Warehouse,
} from 'lucide-react';
import { KpiCard } from '../components/KpiCard';
import { EmptyState, ErrorBanner, LoadingState } from '../components/StateViews';
import { StatusBadge } from '../components/StatusBadge';
import { useDashboardStore } from '../hooks/useDashboardStore';
import { fetchInventoryByNode } from '../services/api';
import type { InventorySummary } from '../types/api';
import { SEEDED_WAREHOUSES } from '../utils/format';

type StockFilter = 'ALL' | 'SELLABLE' | 'SAFETY_ONLY' | 'RESERVED';

function getStockStatusLabel(item: InventorySummary): string {
  if (item.sellable_available > 0) {
    return item.sellable_available <= 2 ? 'LOW STOCK' : 'SELLABLE';
  }
  if (item.reserved > 0) return 'RESERVED';
  return item.safety_stock > 0 ? 'SAFETY ONLY' : 'OUT OF STOCK';
}

export const InventoryPage: React.FC = () => {
  const {
    inventoryItems,
    inventoryLoading,
    inventoryError,
    selectedNodeFilter,
    setSelectedNodeFilter,
    refreshInventoryCatalog,
    lookupSingleInventory,
  } = useDashboardStore();

  const [skuSearch, setSkuSearch] = useState('');
  const [customSku, setCustomSku] = useState('');
  const [customNode, setCustomNode] = useState('');
  const [stockFilter, setStockFilter] = useState<StockFilter>('ALL');
  const [selectedSku, setSelectedSku] = useState<InventorySummary | null>(null);
  const [warehouseBreakdown, setWarehouseBreakdown] = useState<InventorySummary[]>([]);
  const [breakdownLoading, setBreakdownLoading] = useState(false);

  const filteredItems = useMemo(() => {
    const query = skuSearch.trim().toUpperCase();
    return inventoryItems.filter((item) => {
      if (query && !item.sku_id.toUpperCase().includes(query)) return false;
      if (stockFilter === 'SELLABLE' && item.sellable_available <= 0) return false;
      if (stockFilter === 'SAFETY_ONLY' && item.sellable_available > 0) return false;
      if (stockFilter === 'RESERVED' && item.reserved <= 0) return false;
      return true;
    });
  }, [inventoryItems, skuSearch, stockFilter]);

  const summary = useMemo(() => {
    return filteredItems.reduce(
      (acc, item) => {
        acc.safety += Math.max(0, item.available_total - item.sellable_available);
        acc.sellable += item.sellable_available;
        acc.reserved += item.reserved;
        acc.sold += item.sold;
        return acc;
      },
      { safety: 0, sellable: 0, reserved: 0, sold: 0 },
    );
  }, [filteredItems]);

  const handleNodeFilterChange = async (node: string) => {
    setSelectedNodeFilter(node);
    setSelectedSku(null);
    await refreshInventoryCatalog(node);
  };

  const handleCustomLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const sku = customSku.trim();
    if (!sku) return;
    const node = customNode.trim() || undefined;
    const res = await lookupSingleInventory(sku, node);
    if (res) {
      setSkuSearch(sku);
    }
  };

  const handleInspectSku = async (item: InventorySummary) => {
    setSelectedSku(item);
    setBreakdownLoading(true);
    try {
      const rows = await Promise.all(
        SEEDED_WAREHOUSES.map((wh) => fetchInventoryByNode(item.sku_id, wh)),
      );
      setWarehouseBreakdown(rows);
    } finally {
      setBreakdownLoading(false);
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

      {/* Summary KPIs */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Available"
          value={summary.sellable.toLocaleString()}
          icon={CheckCircle2}
          accent="emerald"
        />
        <KpiCard
          label="Safety Stock"
          value={summary.safety.toLocaleString()}
          icon={ShieldAlert}
          accent="amber"
        />
        <KpiCard
          label="Reserved"
          value={summary.reserved.toLocaleString()}
          icon={PackageCheck}
          accent="indigo"
        />
        <KpiCard
          label="Sold"
          value={summary.sold.toLocaleString()}
          icon={PackageCheck}
        />
      </div>

      {/* Controls */}
      <div className="flex flex-col gap-3 rounded-xl border border-white/[0.08] bg-[#101014] p-3.5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center rounded-lg border border-white/10 bg-[#09090b] px-3 py-1.5">
            <Search className="mr-2 h-3.5 w-3.5 text-zinc-500" />
            <input
              type="text"
              value={skuSearch}
              onChange={(e) => setSkuSearch(e.target.value)}
              placeholder="Search SKU…"
              className="w-36 bg-transparent text-xs text-zinc-200 placeholder:text-zinc-500 focus:outline-none sm:w-44"
            />
          </div>

          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5">
            <Warehouse className="h-3.5 w-3.5 text-zinc-500" />
            <select
              value={selectedNodeFilter}
              onChange={(e) => void handleNodeFilterChange(e.target.value)}
              aria-label="Filter by warehouse"
              className="bg-transparent text-xs text-zinc-200 focus:outline-none"
            >
              <option value="ALL" className="bg-zinc-900">
                All Nodes
              </option>
              {SEEDED_WAREHOUSES.map((wh) => (
                <option key={wh} value={wh} className="bg-zinc-900">
                  {wh}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5">
            <Filter className="h-3.5 w-3.5 text-zinc-500" />
            <select
              value={stockFilter}
              onChange={(e) => setStockFilter(e.target.value as StockFilter)}
              aria-label="Filter by stock status"
              className="bg-transparent text-xs text-zinc-200 focus:outline-none"
            >
              <option value="ALL" className="bg-zinc-900">
                All
              </option>
              <option value="SELLABLE" className="bg-zinc-900">
                Sellable &gt; 0
              </option>
              <option value="SAFETY_ONLY" className="bg-zinc-900">
                Safety Only
              </option>
              <option value="RESERVED" className="bg-zinc-900">
                Reserved &gt; 0
              </option>
            </select>
          </div>
        </div>

        <form onSubmit={handleCustomLookup} className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={customSku}
            onChange={(e) => setCustomSku(e.target.value)}
            placeholder="SKU"
            className="w-24 rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
          />
          <input
            type="text"
            value={customNode}
            onChange={(e) => setCustomNode(e.target.value)}
            placeholder="Node (opt.)"
            className="w-24 rounded-lg border border-white/10 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-200 placeholder:font-sans placeholder:text-zinc-500 focus:outline-none"
          />
          <button
            type="submit"
            className="rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 transition hover:bg-indigo-500/25"
          >
            Lookup
          </button>
        </form>
      </div>

      {/* Table + Warehouse Breakdown */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-xl border border-white/[0.08] bg-[#101014] lg:col-span-2">
          {inventoryLoading && inventoryItems.length === 0 ? (
            <LoadingState />
          ) : filteredItems.length === 0 ? (
            <div className="p-4">
              <EmptyState title="No matching inventory" />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-[11px] uppercase tracking-wider text-zinc-500">
                    <th className="px-4 py-2.5 font-medium">SKU</th>
                    <th className="px-4 py-2.5 font-medium">Node</th>
                    <th className="px-4 py-2.5 text-right font-medium">Available</th>
                    <th className="px-4 py-2.5 text-right font-medium">Safety</th>
                    <th className="px-4 py-2.5 text-right font-medium">Reserved</th>
                    <th className="px-4 py-2.5 text-right font-medium">Sold</th>
                    <th className="px-4 py-2.5 text-right font-medium">Initial</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05]">
                  {filteredItems.map((item) => {
                    const key = `${item.sku_id}-${item.node_id ?? 'ALL'}`;
                    const isSelected =
                      selectedSku?.sku_id === item.sku_id &&
                      selectedSku?.node_id === item.node_id;
                    return (
                      <tr
                        key={key}
                        onClick={() => void handleInspectSku(item)}
                        className={`cursor-pointer transition ${
                          isSelected ? 'bg-indigo-500/[0.08]' : 'hover:bg-white/[0.03]'
                        }`}
                      >
                        <td className="px-4 py-2 font-mono font-medium text-zinc-100">
                          {item.sku_id}
                        </td>
                        <td className="px-4 py-2 font-mono text-zinc-400">
                          {item.node_id ?? 'ALL'}
                        </td>
                        <td className="px-4 py-2 text-right font-mono font-semibold text-emerald-400 tabular-nums">
                          {item.sellable_available}
                        </td>
                        <td className="px-4 py-2 text-right font-mono text-zinc-400 tabular-nums">
                          {item.safety_stock}
                        </td>
                        <td className="px-4 py-2 text-right font-mono text-amber-400 tabular-nums">
                          {item.reserved}
                        </td>
                        <td className="px-4 py-2 text-right font-mono text-indigo-300 tabular-nums">
                          {item.sold}
                        </td>
                        <td className="px-4 py-2 text-right font-mono text-zinc-200 tabular-nums">
                          {item.initial_qty}
                        </td>
                        <td className="px-4 py-2">
                          <StatusBadge value={getStockStatusLabel(item)} />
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
            Warehouses (W1–W5)
          </h3>

          {!selectedSku ? (
            <div className="mt-3">
              <EmptyState title="Select a SKU row" icon={Warehouse} />
            </div>
          ) : breakdownLoading ? (
            <div className="mt-6 flex items-center justify-center gap-2 py-8 text-xs text-zinc-400">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
              <span>{selectedSku.sku_id}…</span>
            </div>
          ) : (
            <div className="mt-3 space-y-2.5">
              <div className="flex items-center justify-between rounded-lg border border-white/[0.08] bg-[#141419] px-3 py-2">
                <span className="font-mono text-xs font-semibold text-zinc-100">
                  {selectedSku.sku_id}
                </span>
                <StatusBadge value={getStockStatusLabel(selectedSku)} />
              </div>

              {warehouseBreakdown.map((wh) => (
                <div
                  key={wh.node_id ?? 'wh'}
                  className="rounded-lg border border-white/[0.06] bg-[#141419] p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold text-zinc-200">
                      {wh.node_id}
                    </span>
                    <span className="font-mono text-[11px] text-zinc-500">
                      safety {wh.safety_stock}
                    </span>
                  </div>
                  <div className="mt-1.5 grid grid-cols-3 gap-1.5 text-center">
                    <div className="rounded bg-[#09090b] px-2 py-1">
                      <p className="text-[10px] text-zinc-500">Avail</p>
                      <p className="font-mono font-semibold text-emerald-400 tabular-nums">
                        {wh.sellable_available}
                      </p>
                    </div>
                    <div className="rounded bg-[#09090b] px-2 py-1">
                      <p className="text-[10px] text-zinc-500">Res</p>
                      <p className="font-mono font-semibold text-amber-400 tabular-nums">
                        {wh.reserved}
                      </p>
                    </div>
                    <div className="rounded bg-[#09090b] px-2 py-1">
                      <p className="text-[10px] text-zinc-500">Sold</p>
                      <p className="font-mono font-semibold text-indigo-300 tabular-nums">
                        {wh.sold}
                      </p>
                    </div>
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
