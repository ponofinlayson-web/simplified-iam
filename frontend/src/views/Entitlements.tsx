import { useMemo, useState } from 'react';
import { KeyRound, ShieldAlert } from 'lucide-react';
import { entitlementsApi, sourcesApi } from '../api';
import type { Entitlement, Holder } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Card, DataTable, Drawer, PageSkeleton, Select, Toggle, useToast } from '../components/ui';
import type { Column } from '../components/ui';

export function Entitlements() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [query, setQuery] = useState('');
  const [source, setSource] = useState('');
  const [privilegedOnly, setPrivilegedOnly] = useState(false);
  const [selected, setSelected] = useState<Entitlement | null>(null);
  const [holders, setHolders] = useState<Holder[] | null>(null);

  const list = useAsync(
    () => entitlementsApi.list({ q: query || undefined, source_id: source ? Number(source) : undefined, privileged: privilegedOnly || undefined, limit: 200 }),
    [query, source, privilegedOnly],
  );
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const openHolders = async (entitlement: Entitlement) => {
    setSelected(entitlement);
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
        key: 'privileged',
        header: 'Privileged',
        sortValue: (row) => (row.is_privileged ? 1 : 0),
        render: (row) => (
          <div className="flex items-center gap-2">
            <Toggle checked={row.is_privileged} onChange={() => void togglePrivileged(row)} disabled={!isAdmin} label="Privileged" />
            {row.is_privileged ? <Badge tone="rose"><ShieldAlert className="h-3 w-3" /> Privileged</Badge> : null}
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

  return (
    <div className="space-y-5 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Entitlements</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">Groups, roles, permissions and licenses held by accounts. Flag the dangerous ones.</p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input type="search" className="input w-64" placeholder="Search entitlements…" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search entitlements" />
        <Select value={source} onChange={(event) => setSource(event.target.value)} className="w-56">
          <option value="">All sources</option>
          {(sources.data?.items ?? []).map((item) => (
            <option key={item.id} value={item.id}>{item.name}</option>
          ))}
        </Select>
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          <Toggle checked={privilegedOnly} onChange={setPrivilegedOnly} label="Privileged only" />
          <KeyRound className="h-4 w-4" /> Privileged only
        </label>
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        onRowClick={(row) => void openHolders(row)}
        emptyTitle="No entitlements"
        emptyDescription="Entitlements are discovered when accounts carry groups, roles or permissions."
      />

      <Drawer
        open={selected !== null}
        title={selected ? (selected.display_name ?? selected.name) : ''}
        subtitle={selected ? `${selected.entitlement_type} · ${selected.holder_count} holder${selected.holder_count === 1 ? '' : 's'}` : undefined}
        onClose={() => setSelected(null)}
      >
        {selected ? (
          <div className="space-y-4">
            {selected.is_privileged ? <Badge tone="rose">Privileged entitlement</Badge> : null}
            {selected.description ? <p className="text-sm text-slate-600 dark:text-slate-300">{selected.description}</p> : null}
            <Card title={`Holders (${holders?.length ?? '…'})`} padded={false}>
              <DataTable columns={holderColumns} rows={holders ?? []} loading={holders === null} rowKey={(row) => row.id} pageSize={10} emptyTitle="No holders" />
            </Card>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
