import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Building2, Layers, Mail, MapPin, UserRound } from 'lucide-react';
import { identitiesApi, sourcesApi } from '../api';
import type { Identity } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, EmptyState, PageSkeleton, Skeleton, statusTone, Tabs, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { Avatar } from './Identities';

type TabKey = 'accounts' | 'access' | 'timeline';

export function IdentityDetail() {
  const { id } = useParams();
  const identityId = Number(id);
  const navigate = useNavigate();
  const { toast } = useToast();
  const [tab, setTab] = useState<TabKey>('accounts');

  const identity = useAsync(() => identitiesApi.get(identityId), [identityId]);
  const accounts = useAsync(() => identitiesApi.accounts(identityId), [identityId]);
  const entitlements = useAsync(() => identitiesApi.entitlements(identityId), [identityId]);
  const profiles = useAsync(() => identitiesApi.accessProfiles(identityId), [identityId]);
  const timeline = useAsync(() => identitiesApi.timeline(identityId), [identityId]);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const deleteIdentity = async () => {
    if (!window.confirm('Delete this identity? Its accounts become uncorrelated.')) return;
    try {
      await identitiesApi.remove(identityId);
      toast('success', 'Identity deleted');
      navigate('/identities');
    } catch (err) {
      toast('error', 'Delete failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  if (identity.loading && !identity.data) return <PageSkeleton />;
  if (!identity.data) {
    return (
      <EmptyState
        title="Identity not found"
        action={
          <Button variant="secondary" onClick={() => navigate('/identities')}>
            Back to identities
          </Button>
        }
      />
    );
  }

  const data: Identity = identity.data;
  const sourceNames = new Map((sources.data?.items ?? []).map((item) => [item.id, item.name]));

  const accountColumns: Column<Awaited<ReturnType<typeof identitiesApi.accounts>>[number]>[] = [
    {
      key: 'source',
      header: 'Source',
      render: (row) => (
        <Link to={`/sources/${row.source_id}`} className="link">
          {sourceNames.get(row.source_id) ?? `Source #${row.source_id}`}
        </Link>
      ),
    },
    { key: 'native_id', header: 'Native ID', render: (row) => <span className="font-mono text-xs">{row.native_id}</span> },
    { key: 'account', header: 'Account', render: (row) => row.account_name ?? row.display_name ?? '—' },
    { key: 'email', header: 'Email', render: (row) => row.email ?? '—' },
    { key: 'active', header: 'Status', render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>) },
  ];

  const entitlementColumns: Column<Awaited<ReturnType<typeof identitiesApi.entitlements>>[number]>[] = [
    {
      key: 'name',
      header: 'Entitlement',
      render: (row) => (
        <div className="flex items-center gap-2">
          <span className="font-medium">{row.display_name ?? row.name}</span>
          {row.is_privileged ? <Badge tone="rose">Privileged</Badge> : null}
        </div>
      ),
    },
    { key: 'type', header: 'Type', render: (row) => <Badge tone="slate" className="capitalize">{row.entitlement_type.replace('_', ' ')}</Badge> },
    { key: 'source', header: 'Source', render: (row) => <Link to={`/sources/${row.source_id}`} className="link">{sourceNames.get(row.source_id) ?? `#${row.source_id}`}</Link> },
    { key: 'accounts', header: 'Via accounts', render: (row) => row.accounts.map((account) => account.native_id).join(', ') },
  ];

  return (
    <div className="space-y-6 animate-fade-in">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <Avatar identity={data} size="lg" />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">{data.display_name ?? data.username}</h2>
                <Badge tone={statusTone(data.lifecycle_state)} dot>
                  {data.lifecycle_state}
                </Badge>
                {!data.is_active ? <Badge tone="slate">Inactive</Badge> : null}
              </div>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                <span className="font-mono text-xs">@{data.username}</span>
              </p>
              <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-sm text-slate-600 dark:text-slate-300">
                {data.email ? <span className="flex items-center gap-1.5"><Mail className="h-3.5 w-3.5 text-slate-400" /> {data.email}</span> : null}
                {data.department ? <span className="flex items-center gap-1.5"><Building2 className="h-3.5 w-3.5 text-slate-400" /> {data.department}</span> : null}
                {data.title ? <span className="flex items-center gap-1.5"><UserRound className="h-3.5 w-3.5 text-slate-400" /> {data.title}</span> : null}
                {data.location ? <span className="flex items-center gap-1.5"><MapPin className="h-3.5 w-3.5 text-slate-400" /> {data.location}</span> : null}
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" onClick={() => navigate('/identities')}>Back</Button>
            <Button variant="danger" onClick={() => void deleteIdentity()}>Delete</Button>
          </div>
        </div>
      </Card>

      <Tabs<TabKey>
        defaultTab="accounts"
        onChange={setTab}
        tabs={[
          { key: 'accounts', label: 'Accounts', count: accounts.data?.length },
          { key: 'access', label: 'Access', count: (entitlements.data?.length ?? 0) + (profiles.data?.length ?? 0) },
          { key: 'timeline', label: 'Audit timeline', count: timeline.data?.length },
        ]}
      />

      {tab === 'accounts' ? (
        <Card title="Accounts by source" padded={false}>
          <DataTable
            columns={accountColumns}
            rows={accounts.data ?? []}
            loading={accounts.loading}
            rowKey={(row) => row.id}
            emptyTitle="No accounts linked"
            emptyDescription="This identity is not linked to any aggregated account yet."
          />
        </Card>
      ) : null}

      {tab === 'access' ? (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <Card title="Entitlements" description="Via linked accounts" padded={false}>
            {entitlements.loading ? (
              <div className="p-5"><Skeleton className="h-40" /></div>
            ) : (
              <DataTable
                columns={entitlementColumns}
                rows={entitlements.data ?? []}
                rowKey={(row) => row.id}
                emptyTitle="No entitlements"
                emptyDescription="Accounts linked to this identity do not hold any entitlements."
              />
            )}
          </Card>
          <Card title="Access profiles" description="Bundles assigned to this identity" padded={false}>
            {profiles.loading ? (
              <div className="p-5"><Skeleton className="h-40" /></div>
            ) : (profiles.data ?? []).length === 0 ? (
              <EmptyState icon={<Layers className="h-5 w-5" />} title="No access profiles" description="Access profiles assigned to this identity will appear here." />
            ) : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {(profiles.data ?? []).map((profile) => (
                  <li key={profile.id} className="flex items-center justify-between px-5 py-3">
                    <div>
                      <p className="text-sm font-medium text-slate-900 dark:text-slate-100">{profile.name}</p>
                      {profile.description ? <p className="text-xs text-slate-500 dark:text-slate-400">{profile.description}</p> : null}
                    </div>
                    <Badge tone={profile.is_active ? 'emerald' : 'slate'}>{profile.is_active ? 'Active' : 'Inactive'}</Badge>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      ) : null}

      {tab === 'timeline' ? (
        <Card title="Audit timeline" description="Audit entries for this identity" padded={false}>
          {timeline.loading ? (
            <div className="p-5"><Skeleton className="h-40" /></div>
          ) : (timeline.data ?? []).length === 0 ? (
            <EmptyState title="No audit entries" description="Changes to this identity will be recorded here." />
          ) : (
            <ol className="divide-y divide-slate-100 dark:divide-slate-800">
              {(timeline.data ?? []).map((entry) => (
                <li key={entry.id} className="flex items-start gap-3 px-5 py-3">
                  <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-indigo-500" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                      {entry.action} <span className="font-normal text-slate-500 dark:text-slate-400">by {entry.actor}</span>
                    </p>
                    <p className="text-xs text-slate-500 dark:text-slate-400">{entry.created_at ? new Date(entry.created_at).toLocaleString() : ''}</p>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </Card>
      ) : null}
    </div>
  );
}
