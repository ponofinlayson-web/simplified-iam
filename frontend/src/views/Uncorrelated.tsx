import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Link2 } from 'lucide-react';
import { accountsApi, identitiesApi, sourcesApi } from '../api';
import type { Identity, Source, UncorrelatedAccount } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Button, DataTable, Modal, PageSkeleton, useToast } from '../components/ui';
import type { Column } from '../components/ui';

interface Row extends UncorrelatedAccount {
  source_name: string;
}

export function Uncorrelated() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [linking, setLinking] = useState<Row | null>(null);
  const [identityId, setIdentityId] = useState('');
  const [saving, setSaving] = useState(false);

  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const sourceItems: Source[] = sources.data?.items ?? [];
  const uncorrelated = useAsync(
    async () => {
      const results = await Promise.all(sourceItems.map((source) => sourcesApi.uncorrelated(source.id)));
      const names = new Map(sourceItems.map((source) => [source.id, source.name]));
      return results.flat().map((row) => ({ ...row, source_name: names.get(row.source_id) ?? `#${row.source_id}` }));
    },
    [sources.data],
  );
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), []);

  const link = async () => {
    if (!linking || !identityId) return;
    setSaving(true);
    try {
      await accountsApi.link(linking.id, Number(identityId));
      toast('success', 'Account linked', `${linking.account_name ?? linking.native_id} is now linked to the identity.`);
      setLinking(null);
      setIdentityId('');
      void uncorrelated.reload();
    } catch (err) {
      toast('error', 'Link failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setSaving(false);
    }
  };

  const columns = useMemo<Column<Row>[]>(
    () => [
      {
        key: 'source',
        header: 'Source',
        sortValue: (row) => row.source_name,
        render: (row) => (
          <Link to={`/sources/${row.source_id}`} className="link">
            {row.source_name}
          </Link>
        ),
      },
      { key: 'native_id', header: 'Native ID', sortValue: (row) => row.native_id, render: (row) => <span className="font-mono text-xs">{row.native_id}</span> },
      { key: 'account', header: 'Account', sortValue: (row) => row.account_name ?? '', render: (row) => row.account_name ?? row.display_name ?? '—' },
      { key: 'email', header: 'Email', sortValue: (row) => row.email ?? '', render: (row) => row.email ?? '—' },
      { key: 'status', header: 'Active', render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>) },
      {
        key: 'actions',
        header: '',
        sortable: false,
        render: (row) => (
          <div className="flex justify-end">
            <Button variant="secondary" className="px-3 py-1.5 text-xs" icon={<Link2 className="h-3.5 w-3.5" />} onClick={() => { setLinking(row); setIdentityId(''); }} disabled={!isAdmin}>
              Link
            </Button>
          </div>
        ),
      },
    ],
    [isAdmin],
  );

  if ((sources.loading && !sources.data) || (uncorrelated.loading && !uncorrelated.data)) return <PageSkeleton />;
  const rows = uncorrelated.data ?? [];

  return (
    <div className="space-y-5 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Uncorrelated accounts</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {rows.length === 0 ? 'Every aggregated account has an identity.' : `${rows.length} account${rows.length === 1 ? '' : 's'} still need linking.`}
        </p>
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        loading={uncorrelated.loading}
        rowKey={(row) => `${row.source_id}-${row.id}`}
        emptyTitle="All accounts correlated"
        emptyDescription="When accounts cannot be matched by correlation rules they appear here."
      />

      <Modal
        open={linking !== null}
        title="Link account to identity"
        description={linking ? `${linking.account_name ?? linking.native_id} · ${linking.source_name}` : undefined}
        onClose={() => setLinking(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setLinking(null)}>Cancel</Button>
            <Button loading={saving} onClick={() => void link()} disabled={!identityId} icon={<Link2 className="h-4 w-4" />}>
              Link identity
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600 dark:text-slate-300">Choose the identity this account belongs to.</p>
          <select className="input" value={identityId} onChange={(event) => setIdentityId(event.target.value)}>
            <option value="">Select an identity…</option>
            {(identities.data?.items ?? []).map((identity: Identity) => (
              <option key={identity.id} value={identity.id}>
                {identity.display_name ?? identity.username} ({identity.email ?? identity.username})
              </option>
            ))}
          </select>
        </div>
      </Modal>
    </div>
  );
}
