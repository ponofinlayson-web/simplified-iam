import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BookOpen, ShieldAlert } from 'lucide-react';
import { catalogApi } from '../api';
import type { CatalogRole } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { CatalogRoleDrawer, PrivilegedExplained } from '../components/catalog/CatalogRoleDrawer';
import { CatalogAdminPanel } from '../components/catalog/CatalogAdminPanel';
import { CatalogRulesCard } from '../components/catalog/CatalogRulesCard';
import { Badge, Button, Card, DataTable, PageSkeleton, Select, Tabs, useToast } from '../components/ui';
import type { Column } from '../components/ui';

type Tab = 'roles' | 'admin';

export function RoleCatalog() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [tab, setTab] = useState<Tab>('roles');
  const [query, setQuery] = useState('');
  const [tier, setTier] = useState('');
  const [searchParams] = useSearchParams();
  const [privilegedOnly, setPrivilegedOnly] = useState(searchParams.get('privileged') === '1');
  const [vendor, setVendor] = useState(searchParams.get('vendor') ?? '');
  const [selected, setSelected] = useState<number | null>(null);

  const vendors = useAsync(() => catalogApi.vendors(), []);
  const roles = useAsync(
    () => catalogApi.roles({ q: query || undefined, vendor: vendor || undefined, tier: tier || undefined, privileged: privilegedOnly || undefined, limit: 500 }),
    [query, vendor, tier, privilegedOnly],
  );
  const meta = useAsync(() => catalogApi.meta(), []);

  const refresh = () => {
    void roles.reload();
    void vendors.reload();
  };

  const unlink = async (entitlementId: number) => {
    try {
      await catalogApi.unlink(entitlementId);
      toast('success', 'Entitlement unlinked', 'The privileged flag is kept; unlinking never downgrades.');
      refresh();
    } catch (err) {
      toast('error', 'Unlink failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  const columns = useMemo<Column<CatalogRole>[]>(
    () => [
      {
        key: 'name',
        header: 'Role',
        sortValue: (row) => row.name,
        render: (row) => (
          <div>
            <p className="font-medium text-slate-900 dark:text-slate-100">{row.name}</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {row.vendor ?? row.vendor_code}
              {row.product ? ` · ${row.product}` : ''}
            </p>
          </div>
        ),
      },
      { key: 'category', header: 'Category', sortValue: (row) => row.category, render: (row) => <Badge tone="slate">{row.category}</Badge> },
      {
        key: 'privileged',
        header: 'Privileged',
        sortValue: (row) => (row.privileged ? 1 : 0),
        render: (row) => (row.privileged ? <PrivilegedExplained basis={row.privileged_basis} /> : <span className="text-xs text-slate-500">No</span>),
      },
      { key: 'tier', header: 'Tier', sortValue: (row) => row.tier, render: (row) => (row.tier === 'none' ? '—' : <Badge tone="amber">{row.tier}</Badge>) },
      { key: 'default', header: 'Default', render: (row) => (row.is_default ? <Badge tone="indigo">Default</Badge> : '—') },
      { key: 'linked', header: 'Linked', sortValue: (row) => row.linked_count, render: (row) => <span className="font-medium">{row.linked_count}</span> },
    ],
    [],
  );

  if (roles.loading && !roles.data) return <PageSkeleton />;

  const totalPrivileged = vendors.data?.items.reduce((sum, item) => sum + item.privileged_count, 0) ?? 0;
  const totalRoles = meta.data?.role_count ?? vendors.data?.items.reduce((sum, item) => sum + item.role_count, 0) ?? 0;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Role Catalog</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Built-in vendor role definitions with vendor-documented descriptions and an explainable privileged classification.
          </p>
        </div>
        {meta.data ? (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Catalog {meta.data.version} · {totalRoles} roles · {totalPrivileged} privileged
          </p>
        ) : null}
      </div>

      {isAdmin ? (
        <Tabs<Tab>
          tabs={[
            { key: 'roles', label: 'Browse' },
            { key: 'admin', label: 'Linking & suggestions' },
          ]}
          defaultTab="roles"
          onChange={setTab}
        />
      ) : null}

      {tab === 'admin' && isAdmin ? (
        <CatalogAdminPanel onChanged={refresh} />
      ) : (
        <>
          <CatalogRulesCard />
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {(vendors.data?.items ?? []).map((item) => {
              const active = vendor === item.code;
              return (
                <button
                  key={item.code}
                  type="button"
                  onClick={() => setVendor(active ? '' : item.code)}
                  aria-pressed={active}
                  className={`card flex items-start justify-between gap-3 p-4 text-left transition-shadow hover:shadow-card ${active ? 'ring-2 ring-indigo-500' : ''}`}
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100">
                      {item.vendor} <span className="font-normal text-slate-500 dark:text-slate-400">· {item.product}</span>
                    </p>
                    <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                      {item.role_count} roles · {item.privileged_count} privileged · reviewed {item.reviewed_at}
                    </p>
                  </div>
                  <a
                    href={item.docs_url}
                    target="_blank"
                    rel="noreferrer"
                    onClick={(event) => event.stopPropagation()}
                    className="shrink-0 rounded-lg p-2 text-slate-400 hover:bg-slate-100 hover:text-indigo-600 dark:hover:bg-slate-800"
                    title="Vendor documentation"
                  >
                    <BookOpen className="h-4 w-4" />
                  </a>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              className="input w-64"
              placeholder="Search roles…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              aria-label="Search catalog roles"
            />
            <Select value={tier} onChange={(event) => setTier(event.target.value)} className="w-40" aria-label="Tier">
              <option value="">All tiers</option>
              <option value="tier0">Tier 0</option>
              <option value="tier1">Tier 1</option>
              <option value="tier2">Tier 2</option>
            </Select>
            <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 dark:border-slate-600 dark:bg-slate-800"
                checked={privilegedOnly}
                onChange={(event) => setPrivilegedOnly(event.target.checked)}
              />
              <ShieldAlert className="h-4 w-4" /> Privileged only
            </label>
            {vendor ? (
              <Button variant="ghost" onClick={() => setVendor('')}>
                Clear vendor filter: {vendor}
              </Button>
            ) : null}
          </div>

          <Card padded={false}>
            <DataTable
              columns={columns}
              rows={roles.data?.items ?? []}
              loading={roles.loading}
              rowKey={(row) => row.id}
              onRowClick={(row) => setSelected(row.id)}
              pageSize={25}
              emptyTitle="No catalog roles match"
              emptyDescription="Adjust the search or filters."
            />
          </Card>
        </>
      )}

      <CatalogRoleDrawer roleId={selected} onClose={() => setSelected(null)} onUnlink={unlink} canWrite={isAdmin} />
    </div>
  );
}
