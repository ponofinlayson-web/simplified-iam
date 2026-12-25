import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BookOpen, Plus, ShieldAlert } from 'lucide-react';
import { catalogApi } from '../api';
import type { CatalogRole, CatalogVendorCard } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { CatalogRoleDrawer, PrivilegedExplained } from '../components/catalog/CatalogRoleDrawer';
import { CatalogAdminPanel } from '../components/catalog/CatalogAdminPanel';
import { CatalogRulesCard } from '../components/catalog/CatalogRulesCard';
import { CustomRoleModal } from '../components/catalog/CustomRoleModal';
import { Badge, Button, Card, DataTable, Modal, PageSkeleton, Select, Tabs, useToast } from '../components/ui';
import type { Column } from '../components/ui';

type Tab = 'roles' | 'admin';
type VendorMode = 'enable' | 'disable';

/** Stored tiers are the shipped vocabulary (owner | admin | member | other); labels name the tier level. */
const TIER_LABELS: Record<string, string> = {
  owner: 'Tier 0 · owner',
  admin: 'Tier 1 · admin',
  member: 'Tier 2 · member',
};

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
  const [confirmVendor, setConfirmVendor] = useState<{ vendor: CatalogVendorCard; mode: VendorMode } | null>(null);
  const [customRoleVendor, setCustomRoleVendor] = useState<CatalogVendorCard | null>(null);
  const [busy, setBusy] = useState(false);

  const vendors = useAsync(() => catalogApi.vendors(), []);
  const roles = useAsync(
    () =>
      catalogApi.roles({
        q: query || undefined,
        vendor: vendor || undefined,
        tier: tier || undefined,
        privileged: privilegedOnly || undefined,
        limit: 500,
      }),
    [query, vendor, tier, privilegedOnly],
  );
  const meta = useAsync(() => catalogApi.meta(), []);

  const refresh = () => {
    void roles.reload();
    void vendors.reload();
    void meta.reload();
  };

  const toggleVendor = async (target: { vendor: CatalogVendorCard; mode: VendorMode }) => {
    setBusy(true);
    try {
      const out = await catalogApi.setVendorEnabled(target.vendor.code, target.mode === 'enable');
      const result = out.result as Record<string, number>;
      if (target.mode === 'enable') {
        toast(
          'success',
          `${target.vendor.product} enabled`,
          `${result.roles} roles added · ${result.links_created} entitlement${result.links_created === 1 ? '' : 's'} auto-linked`,
        );
      } else {
        toast(
          'success',
          `${target.vendor.product} disabled`,
          `${result.dormant_links} link${result.dormant_links === 1 ? '' : 's'} dormant — nothing is deleted.`,
        );
      }
      refresh();
    } catch (err) {
      toast('error', 'Vendor toggle failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
      setConfirmVendor(null);
    }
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
          <div className="flex flex-wrap items-center gap-2">
            <div>
              <p className="whitespace-nowrap font-medium text-slate-900 dark:text-slate-100">{row.name}</p>
              <p className="truncate text-xs text-slate-500 dark:text-slate-400" title={`${row.vendor ?? row.vendor_code}${row.product ? ` · ${row.product}` : ''}`}>
                {row.vendor ?? row.vendor_code}
                {row.product ? ` · ${row.product}` : ''}
              </p>
            </div>
            {row.origin === 'custom' ? <Badge tone="violet" testId={`role-origin-custom-${row.id}`}>Custom</Badge> : null}
          </div>
        ),
      },
      {
        key: 'category',
        header: 'Category',
        sortValue: (row) => row.category,
        render: (row) => <Badge tone="slate">{row.category}</Badge>,
      },
      {
        key: 'privileged',
        header: 'Privileged',
        sortValue: (row) => (row.privileged ? 1 : 0),
        render: (row) =>
          row.privileged ? <PrivilegedExplained basis={row.privileged_basis} compact /> : <span className="text-xs text-slate-500">No</span>,
      },
      {
        key: 'tier',
        header: 'Tier',
        sortValue: (row) => row.tier,
        render: (row) => (row.tier === 'none' || row.tier === 'other' ? '—' : <Badge tone="amber" className="whitespace-nowrap">{TIER_LABELS[row.tier] ?? row.tier}</Badge>),
      },
      { key: 'default', header: 'Default', render: (row) => (row.is_default ? <Badge tone="indigo">Default</Badge> : '—') },
      {
        key: 'linked',
        header: 'Linked',
        sortValue: (row) => row.linked_count,
        render: (row) => <span className="font-medium">{row.linked_count}</span>,
      },
    ],
    [],
  );

  if (roles.loading && !roles.data) return <PageSkeleton />;

  const allVendors = vendors.data?.items ?? [];
  const enabledVendors = allVendors.filter((item) => item.enabled);
  const availableVendors = allVendors.filter((item) => !item.enabled);
  const totalPrivileged = enabledVendors.reduce((sum, item) => sum + item.privileged_count, 0);
  const totalRoles = meta.data?.role_count ?? enabledVendors.reduce((sum, item) => sum + item.role_count, 0);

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
          <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="catalog-header-counts">
            Catalog {meta.data.version} · {totalRoles} roles (enabled) · {totalPrivileged} privileged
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
        <Card padded={false}>
          <CatalogAdminPanel onChanged={refresh} />
        </Card>
      ) : (
        <>
          <CatalogRulesCard />

          <section data-testid="catalog-vendors">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Enabled vendors</h3>
            {/* Columns follow the content width, not the viewport: 3 at 1440 (sidebar open), 2 at
                1280, so the longest stats line ("142 roles · 29 privileged · reviewed …") never
                clips in a tile. */}
            <div className="mt-2 grid gap-3 grid-cols-[repeat(auto-fill,minmax(min(340px,100%),1fr))]">
              {enabledVendors.map((item) => {
                const active = vendor === item.code;
                return (
                  <div
                    key={item.code}
                    role="button"
                    tabIndex={0}
                    onClick={() => setVendor(active ? '' : item.code)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        setVendor(active ? '' : item.code);
                      }
                    }}
                    aria-pressed={active}
                    className={`card p-4 text-left transition-shadow hover:shadow-card ${active ? 'ring-2 ring-indigo-500' : ''}`}
                    data-testid={`vendor-card-${item.code}`}
                  >
                    {/* Row 1: name across the full tile, docs icon top-right (the Phase F look). */}
                    <div className="flex items-start justify-between gap-3">
                      <p
                        className="min-w-0 truncate text-sm font-semibold text-slate-900 dark:text-slate-100"
                        title={`${item.vendor} · ${item.product}`}
                        data-testid={`vendor-name-${item.code}`}
                      >
                        {item.vendor} <span className="font-normal text-slate-500 dark:text-slate-400">· {item.product}</span>
                      </p>
                      <a
                        href={item.docs_url}
                        target="_blank"
                        rel="noreferrer"
                        className="shrink-0 rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-indigo-600 dark:hover:bg-slate-800"
                        title="Vendor documentation"
                        aria-label={`${item.vendor} documentation`}
                        onClick={(event) => event.stopPropagation()}
                      >
                        <BookOpen className="h-4 w-4" />
                      </a>
                    </div>
                    {/* Row 2: stats on one line. */}
                    <p
                      className="mt-1 truncate text-xs text-slate-500 dark:text-slate-400"
                      data-testid={`vendor-stats-${item.code}`}
                    >
                      {item.role_count} roles · {item.privileged_count} privileged · reviewed {item.reviewed_at}
                    </p>
                    {/* Row 3: state badge, then the admin actions on the right. */}
                    <div className="mt-2 flex flex-wrap items-center gap-2" onClick={(event) => event.stopPropagation()}>
                      <Badge tone="emerald" testId={`vendor-state-${item.code}`}>Enabled</Badge>
                      {isAdmin ? (
                        <span className="ml-auto flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => setCustomRoleVendor(item)}
                            className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1 text-xs text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-500/10"
                            title={`Add a custom role to ${item.product}`}
                            data-testid={`vendor-add-role-${item.code}`}
                          >
                            <Plus className="h-3.5 w-3.5" /> Add custom role
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmVendor({ vendor: item, mode: 'disable' })}
                            className="whitespace-nowrap rounded-lg px-2 py-1 text-xs text-slate-500 hover:bg-slate-100 hover:text-rose-600 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-rose-400"
                            title={`Disable ${item.product}: its roles become dormant, nothing is deleted`}
                            data-testid={`vendor-disable-${item.code}`}
                          >
                            Disable
                          </button>
                        </span>
                      ) : null}
                    </div>
                    {active ? <p className="mt-1 text-xs text-indigo-600 dark:text-indigo-400">Filtering the list below</p> : null}
                  </div>
                );
              })}
            </div>
            {!isAdmin ? (
              <p className="mt-2 text-xs text-slate-500 dark:text-slate-400" data-testid="vendor-admin-hint">
                Administrators enable vendors.
              </p>
            ) : null}
          </section>

          <Card
            title="Available vendors"
            description="Shipped with the catalog, disabled until an administrator enables them. Enabling imports the native roles."
            padded={false}
          >
            <ul className="divide-y divide-slate-100 dark:divide-slate-800" data-testid="catalog-available-vendors">
              {availableVendors.map((item) => (
                <li key={item.code} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5" data-testid={`vendor-available-${item.code}`}>
                  <div className="flex min-w-0 items-center gap-2">
                    <a
                      href={item.docs_url}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-indigo-600 dark:hover:bg-slate-800"
                      title="Vendor documentation"
                      aria-label={`${item.vendor} documentation`}
                    >
                      <BookOpen className="h-4 w-4" />
                    </a>
                    <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                      {item.vendor} <span className="font-normal text-slate-500 dark:text-slate-400">· {item.product}</span>
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      {item.role_count} roles · {item.privileged_count} privileged
                    </span>
                    {isAdmin ? (
                      <Button
                        variant="secondary"
                        disabled={busy}
                        onClick={() => setConfirmVendor({ vendor: item, mode: 'enable' })}
                        data-testid={`vendor-enable-${item.code}`}
                      >
                        Enable
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          </Card>

          {isAdmin && confirmVendor ? (
            <VendorToggleModal
              vendor={confirmVendor.vendor}
              mode={confirmVendor.mode}
              busy={busy}
              onCancel={() => setConfirmVendor(null)}
              onConfirm={() => void toggleVendor(confirmVendor)}
            />
          ) : null}

          {isAdmin && customRoleVendor ? (
            <CustomRoleModal
              open
              vendorCode={customRoleVendor.code}
              vendorLabel={customRoleVendor.vendor}
              vendorName={`${customRoleVendor.vendor} ${customRoleVendor.product}`.trim()}
              onClose={() => setCustomRoleVendor(null)}
              onSaved={() => {
                setCustomRoleVendor(null);
                refresh();
              }}
            />
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              className="input w-64"
              placeholder="Search roles…"
              aria-label="Search catalog roles"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <Select value={tier} onChange={(event) => setTier(event.target.value)} className="w-40" aria-label="Tier">
              <option value="">All tiers</option>
              <option value="owner">Tier 0 · owner</option>
              <option value="admin">Tier 1 · admin</option>
              <option value="member">Tier 2 · member</option>
              <option value="other">Other</option>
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
              emptyDescription="Adjust the search or filters, or enable a vendor above."
            />
          </Card>
        </>
      )}

      <CatalogRoleDrawer
        roleId={selected}
        onClose={() => setSelected(null)}
        onUnlink={unlink}
        canWrite={isAdmin}
        onChanged={refresh}
      />
    </div>
  );
}

/** Confirmation for enabling (imports roles + auto-links) or disabling (links go dormant). */
function VendorToggleModal({
  vendor,
  mode,
  busy,
  onCancel,
  onConfirm,
}: {
  vendor: CatalogVendorCard;
  mode: VendorMode;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const name = `${vendor.vendor} · ${vendor.product}`;
  return (
    <Modal
      open
      title={mode === 'enable' ? `Enable ${name}?` : `Disable ${vendor.vendor}?`}
      description={
        mode === 'enable'
          ? `Enabling this imports its ${vendor.role_count} native roles into your catalog (${vendor.privileged_count} flagged privileged). They can then link to your entitlements and classify them. You can disable the vendor again at any time.`
          : `Its ${vendor.role_count} roles leave the catalog: lists, suggestions, linking and privileged classification ignore them from now on. Existing links and overrides are kept and return when you enable it again.`
      }
      onClose={onCancel}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={onConfirm} loading={busy} data-testid="vendor-toggle-confirm">
            {mode === 'enable' ? 'Enable & import native roles' : 'Disable'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-slate-600 dark:text-slate-300">
        Only admins can change which vendors are part of the environment. Every change is written to the audit trail.
      </p>
    </Modal>
  );
}
