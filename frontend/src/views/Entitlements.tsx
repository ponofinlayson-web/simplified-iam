import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { KeyRound, ShieldAlert } from 'lucide-react';
import { catalogApi, entitlementsApi, sourcesApi } from '../api';
import type { Entitlement, Holder } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Card, DataTable, Drawer, PageSkeleton, Select, Toggle, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { CatalogRoleChip } from '../components/CatalogBadges';
import { EntitlementCatalogCard } from '../components/catalog/EntitlementCatalogCard';
import { EntitlementOwnerField } from '../components/catalog/EntitlementOwnerField';
import { WhoHasPanel } from '../components/governance/WhoHasPanel';
import { BulkBar } from '../components/BulkBar';
import { SavedViewsMenu } from '../components/SavedViewsMenu';
import type { SavedView } from '../api/types';

export function Entitlements() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [query, setQuery] = useState('');
  const [source, setSource] = useState('');
  const [privilegedOnly, setPrivilegedOnly] = useState(false);
  const [searchParams] = useSearchParams();
  const [vendorRole, setVendorRole] = useState(searchParams.get('vendor_role') ?? '');
  const [detail, setDetail] = useState<Entitlement | null>(null);
  const [holders, setHolders] = useState<Holder[] | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());

  const list = useAsync(
    () => entitlementsApi.list({ q: query || undefined, source_id: source ? Number(source) : undefined, privileged: privilegedOnly || undefined, vendor_role: vendorRole || undefined, limit: 200 }),
    [query, source, privilegedOnly, vendorRole],
  );
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const vendors = useAsync(() => catalogApi.vendors(), []);

  // Keep the drawer in sync with list reloads (link/unlink refreshes the row).
  const detailFresh = detail ? (list.data?.items ?? []).find((item) => item.id === detail.id) ?? detail : null;

  const openHolders = async (entitlement: Entitlement) => {
    setDetail(entitlement);
    setHolders(null);
    try {
      setHolders(await entitlementsApi.holders(entitlement.id));
    } catch {
      setHolders([]);
    }
  };

  const togglePrivileged = async (entitlement: Entitlement) => {
    try {
      await entitlementsApi.update(entitlement.id, { is_privileged: !entitlement.is_privileged });
      void list.reload();
      toast('success', entitlement.is_privileged ? 'Privilege removed' : 'Marked as privileged');
    } catch (err) {
      toast('error', 'Update failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  const columns = useMemo<Column<Entitlement>[]>(
    () => [
      {
        key: 'name',
        header: 'Entitlement',
        sortValue: (row) => row.name,
        render: (row) => (
          <div>
            <p className="font-medium text-slate-900 dark:text-slate-100">{row.display_name ?? row.name}</p>
            {row.display_name ? <p className="font-mono text-xs text-slate-500 dark:text-slate-400">{row.name}</p> : null}
          </div>
        ),
      },
      { key: 'type', header: 'Type', sortValue: (row) => row.entitlement_type, render: (row) => <Badge tone="slate" className="capitalize">{row.entitlement_type.replace('_', ' ')}</Badge> },
      {
        key: 'source',
        header: 'Source',
        sortValue: (row) => row.source_id,
        render: (row) => <span>{(sources.data?.items ?? []).find((item) => item.id === row.source_id)?.name ?? `#${row.source_id}`}</span>,
      },
      { key: 'holders', header: 'Holders', sortValue: (row) => row.holder_count, render: (row) => <span className="font-medium">{row.holder_count}</span> },
      {
        key: 'vendor_role',
        header: 'Vendor role',
        sortValue: (row) => row.catalog?.role_name ?? '',
        render: (row) => (row.catalog ? <CatalogRoleChip catalog={row.catalog} /> : <span className="text-xs text-slate-400">—</span>),
      },
      {
        key: 'privileged',
        header: 'Privileged',
        sortValue: (row) => ((row.effective_privileged ?? row.is_privileged) ? 1 : 0),
        render: (row) => (
          <div className="flex items-center gap-2">
            <Toggle checked={row.effective_privileged ?? row.is_privileged} onChange={() => void togglePrivileged(row)} disabled={!isAdmin} label="Privileged" />
            {row.is_privileged && row.effective_privileged === false ? (
              <Badge
                tone="amber"
                testId="dormant-privileged"
                title="The catalog role that raised this flag belongs to a disabled vendor. The flag returns when the vendor is enabled again."
              >
                <ShieldAlert className="h-3 w-3" /> Dormant
              </Badge>
            ) : row.is_privileged ? (
              <Badge tone="rose" title={row.privileged_source === 'catalog' ? 'Raised by the linked catalog role' : 'Set manually'}>
                <ShieldAlert className="h-3 w-3" /> Privileged{row.privileged_source === 'catalog' ? ' (catalog)' : ''}
              </Badge>
            ) : null}
          </div>
        ),
      },
    ],
    [isAdmin, sources.data],
  );

  const holderColumns: Column<Holder>[] = [
    { key: 'native_id', header: 'Native ID', render: (row) => <span className="font-mono text-xs">{row.native_id}</span> },
    { key: 'account', header: 'Account', render: (row) => row.account_name ?? row.display_name ?? '—' },
    { key: 'email', header: 'Email', render: (row) => row.email ?? '—' },
    { key: 'identity', header: 'Identity', render: (row) => (row.identity_id ? `Identity #${row.identity_id}` : <Badge tone="amber" dot>Uncorrelated</Badge>) },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  const savedViewFilters = {
    q: query || null,
    source_id: source ? Number(source) : null,
    privileged: privilegedOnly || null,
    vendor_role: vendorRole || null,
  };

  const applySavedView = (view: SavedView) => {
    const filters = view.filters ?? {};
    setQuery(typeof filters.q === 'string' ? filters.q : '');
    setSource(filters.source_id ? String(filters.source_id) : '');
    setPrivilegedOnly(Boolean(filters.privileged));
    setVendorRole(typeof filters.vendor_role === 'string' ? filters.vendor_role : '');
  };

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Entitlements</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Groups, roles, permissions and licenses held by accounts. Flag the dangerous ones.</p>
        </div>
        <SavedViewsMenu
          page="entitlements"
          filters={savedViewFilters}
          columns={columns.map((column) => column.key)}
          sort={null}
          onApply={applySavedView}
        />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input type="search" className="input w-64" placeholder="Search entitlements…" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search entitlements" />
        <Select value={source} onChange={(event) => setSource(event.target.value)} className="w-56" aria-label="Filter by source">
          <option value="">All sources</option>
          {(sources.data?.items ?? []).map((item) => (
            <option key={item.id} value={item.id}>{item.name}</option>
          ))}
        </Select>
        <Select value={vendorRole} onChange={(event) => setVendorRole(event.target.value)} className="w-52" aria-label="Vendor role">
          <option value="">All vendors</option>
          {(vendors.data?.items ?? []).map((item) => (
            <option key={item.code} value={item.code}>{item.vendor} · {item.product}</option>
          ))}
        </Select>
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          <Toggle checked={privilegedOnly} onChange={setPrivilegedOnly} label="Privileged only" />
          <KeyRound className="h-4 w-4" /> Privileged only
        </label>
      </div>

      {selectedIds.size > 0 ? (
        <BulkBar count={selectedIds.size} onClear={() => setSelectedIds(new Set())}>
          <a
            className="btn-secondary"
            href={entitlementsApi.exportCsvUrl([...selectedIds])}
            data-testid="bulk-export-csv"
          >
            Export CSV
          </a>
        </BulkBar>
      ) : null}

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        selectable
        selected={selectedIds}
        onSelectionChange={(next) => setSelectedIds(new Set([...next].map(Number)))}
        onRowClick={(row) => void openHolders(row)}
        emptyTitle="No entitlements"
        emptyDescription="Entitlements are discovered when accounts carry groups, roles or permissions."
      />

      <Drawer
        open={detailFresh !== null}
        title={detailFresh ? (detailFresh.display_name ?? detailFresh.name) : ''}
        subtitle={detailFresh ? `${detailFresh.entitlement_type} · ${detailFresh.holder_count} holder${detailFresh.holder_count === 1 ? '' : 's'}` : undefined}
        onClose={() => setDetail(null)}
      >
        {detailFresh ? (
          <div className="space-y-4">
            <EntitlementCatalogCard entitlement={detailFresh} canWrite={isAdmin} onChanged={() => void list.reload()} />
            <EntitlementOwnerField
              entitlement={detailFresh}
              canWrite={isAdmin}
              onChanged={() => void list.reload()}
            />
            {detailFresh.description ? <p className="text-sm text-slate-600 dark:text-slate-300">{detailFresh.description}</p> : null}
            <WhoHasPanel selector={{ entitlement_id: detailFresh.id }} kind="entitlement" />
            <Card title={`Holders (${holders?.length ?? '…'})`} padded={false}>
              <DataTable columns={holderColumns} rows={holders ?? []} loading={holders === null} rowKey={(row) => row.id} pageSize={10} emptyTitle="No holders" />
            </Card>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
