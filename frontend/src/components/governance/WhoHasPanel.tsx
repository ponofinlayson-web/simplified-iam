import { useAsync } from '../../hooks/useAsync';
import { entitlementsApi } from '../../api';
import type { WhoHasEntry } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { Badge, Card, DataTable } from '../ui';
import type { Column } from '../ui';
import { useTranslation } from 'react-i18next';

/** Read-only "who has this access?" panel (admin/auditor only) — the Phase P query surfaced. */
export function WhoHasPanel({
  selector,
  kind,
}: {
  selector: { entitlement_id?: number; access_profile_id?: number; business_role_id?: number };
  kind: 'entitlement' | 'access profile' | 'business role';
}) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const allowed = user?.role === 'admin' || user?.role === 'auditor';
  const rows = useAsync<WhoHasEntry[]>(
    () => (allowed ? entitlementsApi.whoHasBy(selector) : Promise.resolve([])),
    [allowed, selector.entitlement_id, selector.access_profile_id, selector.business_role_id],
  );

  if (!allowed) return null;

  const viaLabel: Record<WhoHasEntry['via'], string> = {
    direct: t('phaseP.whoHasViaDirect'),
    profile: t('phaseP.whoHasViaProfile'),
    role: t('phaseP.whoHasViaRole'),
  };

  const columns: Column<WhoHasEntry>[] = [
    {
      key: 'identity',
      header: 'Identity',
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800 dark:text-slate-200">{row.display_name || row.username}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">{row.email ?? row.username}</p>
        </div>
      ),
    },
    {
      key: 'via',
      header: 'Via',
      render: (row) => (
        <Badge tone={row.via === 'direct' ? 'indigo' : row.via === 'profile' ? 'violet' : 'sky'}>
          {viaLabel[row.via]}
        </Badge>
      ),
    },
    {
      key: 'channel',
      header: 'Channel',
      render: (row) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {row.account_name ?? row.profile_name ?? '—'}
        </span>
      ),
    },
  ];

  return (
    <Card
      title={t('phaseP.whoHasTitle')}
      description={t('phaseP.whoHasHint', { kind })}
      padded={false}
      className="mt-4"
    >
      <div className="p-5" data-testid="who-has-panel">
        <DataTable
          columns={columns}
          rows={rows.data ?? []}
          rowKey={(row) => `${row.identity_id}-${row.via}-${row.account_id ?? row.profile_id ?? row.request_id ?? 0}`}
          loading={rows.loading}
          pageSize={10}
          emptyTitle={t('phaseP.whoHasEmpty')}
        />
      </div>
    </Card>
  );
}
