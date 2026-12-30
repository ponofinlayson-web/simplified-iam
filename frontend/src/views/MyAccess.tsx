import { useState } from 'react';
import { Hand } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';
import { identitiesApi, requestsApi } from '../api';
import type { RequestListRow } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Link } from 'react-router-dom';
import { Badge, Button, Card, DataTable, Field, PageSkeleton, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import type { IdentityEntitlement } from '../api/types';
import { RequestAccessModal } from '../components/requests/RequestAccessModal';
import { RequestStatusBadge } from '../components/requests/parts';
import { TimezoneSelect } from '../components/TimezoneSelect';
import { SUPPORTED_LANGUAGES } from '../i18n';
import { formatDateTime } from '../utils/format';

export function MyAccess() {
  const { user, updatePrefs } = useAuth();
  const { toast } = useToast();
  const identityId = user?.identity_id;
  const [requesting, setRequesting] = useState(false);
  const entitlements = useAsync(() => (identityId ? identitiesApi.entitlements(identityId) : Promise.resolve([])), [identityId]);
  const requests = useAsync(() => requestsApi.mine({ limit: 50 }), [requesting]);

  const columns: Column<IdentityEntitlement>[] = [
    { key: 'name', header: 'Entitlement', render: (row) => <span className="font-medium">{row.display_name ?? row.name}</span> },
    { key: 'type', header: 'Type', render: (row) => <Badge tone="slate" className="capitalize">{row.entitlement_type.replace('_', ' ')}</Badge> },
    { key: 'privileged', header: 'Privileged', render: (row) => (row.is_privileged ? <Badge tone="rose">Privileged</Badge> : <span className="text-slate-400">—</span>) },
    { key: 'accounts', header: 'Via', render: (row) => row.accounts.map((account) => account.native_id).join(', ') },
  ];

  const requestColumns: Column<RequestListRow>[] = [
    {
      key: 'profile',
      header: 'Request',
      render: (row) => (
        <Link to={`/my-requests/${row.id}`} className="font-medium text-slate-900 hover:underline dark:text-slate-100">
          {row.profile_name ?? `Profile #${row.access_profile_id}`}
        </Link>
      ),
    },
    { key: 'status', header: 'Status', render: (row) => <RequestStatusBadge status={row.status} testId="my-access-request-status" /> },
    {
      key: 'created',
      header: 'Submitted',
      render: (row) => (
        <time className="whitespace-nowrap text-xs text-slate-500" dateTime={row.created_at}>
          {formatDateTime(row.created_at, user?.timezone, user?.language ?? undefined)}
        </time>
      ),
    },
  ];

  if (entitlements.loading && !entitlements.data) return <PageSkeleton />;

  const requestRows = (requests.data?.items ?? []).filter((row) => row.identity_id === identityId);

  return (
    <div className="max-w-4xl space-y-6 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">My access</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Entitlements held by your identity, and the access you have asked for.</p>
        </div>
        <Button icon={<Hand className="h-4 w-4" />} onClick={() => setRequesting(true)} disabled={!identityId} data-testid="my-access-request">
          Request access
        </Button>
      </div>
      <Card title="Preferences" description="Your language and time zone. Timestamps render in this zone wherever they appear.">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Language">
            <select
              value={user?.language ?? 'en'}
              onChange={(event) => void updatePrefs({ language: event.target.value })}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
              data-testid="profile-language-select"
            >
              {SUPPORTED_LANGUAGES.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Time zone" hint="Blank follows the instance default.">
            <TimezoneSelect
              value={user?.timezone ?? ''}
              onChange={(value) => void updatePrefs({ timezone: value || null }).catch(() => toast('error', 'Could not save time zone'))}
              allowClear
              clearLabel="Instance default"
            />
          </Field>
        </div>
      </Card>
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
      <Card title="My access requests" padded={false} description="Requests for your own identity. Approvals waiting for you live under Approvals.">
        <DataTable
          columns={requestColumns}
          rows={requestRows}
          rowKey={(row) => row.id}
          emptyTitle="No access requests"
          emptyDescription="Ask for an access profile and follow its approvals here."
        />
      </Card>
      <RequestAccessModal open={requesting} profile={null} onClose={() => setRequesting(false)} />
    </div>
  );
}
