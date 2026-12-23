import { useAuth } from '../auth/AuthContext';
import { identitiesApi } from '../api';
import { useAsync } from '../hooks/useAsync';
import { Badge, Card, DataTable, PageSkeleton } from '../components/ui';
import type { Column } from '../components/ui';
import type { IdentityEntitlement } from '../api/types';

export function MyAccess() {
  const { user } = useAuth();
  const identityId = user?.identity_id;
  const entitlements = useAsync(() => (identityId ? identitiesApi.entitlements(identityId) : Promise.resolve([])), [identityId]);

  const columns: Column<IdentityEntitlement>[] = [
    { key: 'name', header: 'Entitlement', render: (row) => <span className="font-medium">{row.display_name ?? row.name}</span> },
    { key: 'type', header: 'Type', render: (row) => <Badge tone="slate" className="capitalize">{row.entitlement_type.replace('_', ' ')}</Badge> },
    { key: 'privileged', header: 'Privileged', render: (row) => (row.is_privileged ? <Badge tone="rose">Privileged</Badge> : <span className="text-slate-400">—</span>) },
    { key: 'accounts', header: 'Via', render: (row) => row.accounts.map((account) => account.native_id).join(', ') },
  ];

  if (entitlements.loading && !entitlements.data) return <PageSkeleton />;

  return (
    <div className="max-w-4xl space-y-6 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">My access</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">Entitlements held by your identity.</p>
      </div>
      <Card title="Entitlements" padded={false}>
        <DataTable
          columns={columns}
          rows={entitlements.data ?? []}
          loading={entitlements.loading}
          rowKey={(row) => row.id}
          emptyTitle={identityId ? 'No entitlements' : 'Your user is not linked to an identity'}
          emptyDescription={identityId ? 'None of your accounts hold entitlements.' : 'Ask an administrator to link your user account to an identity.'}
        />
      </Card>
    </div>
  );
}
