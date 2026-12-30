import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Building2, Database, Layers, Lock, Mail, MapPin, UserRound, UserRoundCog } from 'lucide-react';
import { identitiesApi, precedenceApi, requestsApi, sourcesApi } from '../api';
import type { RequestListRow } from '../api/types';
import type { Identity, IdentityAttributeSource } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, EmptyState, PageSkeleton, Skeleton, statusTone, Tabs, Toggle, useToast } from '../components/ui';
import { RequestStatusBadge } from '../components/requests/parts';
import type { Column } from '../components/ui';
import { Avatar } from './Identities';
import { ManagerModal } from '../components/identities/ManagerModal';
import { useAuth } from '../auth/AuthContext';
import { formatDateTime } from '../utils/format';

type TabKey = 'accounts' | 'access' | 'timeline';

const LEVEL_TONE: Record<string, 'rose' | 'amber' | 'emerald' | 'slate'> = {
  high: 'rose',
  medium: 'amber',
  low: 'emerald',
  none: 'slate',
};
const SIGNAL_TONE: Record<string, 'rose' | 'amber' | 'slate'> = {
  high: 'rose',
  medium: 'amber',
  low: 'slate',
};

const requestColumns: Column<RequestListRow>[] = [
  {
    key: 'profile',
    header: 'Request',
    render: (row) => (
      <span className="font-medium text-slate-900 dark:text-slate-100">{row.profile_name ?? `Profile #${row.access_profile_id}`}</span>
    ),
  },
  { key: 'status', header: 'Status', render: (row) => <RequestStatusBadge status={row.status} /> },
  {
    key: 'created',
    header: 'Submitted',
    render: (row) => (
      <time className="whitespace-nowrap text-xs text-slate-500" dateTime={row.created_at}>
        {formatDateTime(row.created_at)}
      </time>
    ),
  },
];

export function IdentityDetail() {
  const { id } = useParams();
  const identityId = Number(id);
  const navigate = useNavigate();
  const { toast } = useToast();
  const { user } = useAuth();
  const [tab, setTab] = useState<TabKey>('accounts');
  const [managerOpen, setManagerOpen] = useState(false);

  const identity = useAsync(() => identitiesApi.get(identityId), [identityId]);
  const accounts = useAsync(() => identitiesApi.accounts(identityId), [identityId]);
  const entitlements = useAsync(() => identitiesApi.entitlements(identityId), [identityId]);
  const profiles = useAsync(() => identitiesApi.accessProfiles(identityId), [identityId]);
  const accessRequests = useAsync(
    () => requestsApi.list({ identity_id: identityId, limit: 50 }),
    [identityId],
    { enabled: user?.role === 'admin' || user?.role === 'auditor' },
  );
  const timeline = useAsync(() => identitiesApi.timeline(identityId), [identityId]);
  const risk = useAsync(() => identitiesApi.risk(identityId), [identityId]);
  const violations = useAsync(() => identitiesApi.violations(identityId), [identityId]);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const provenance = useAsync(() => precedenceApi.attributeSource(identityId), [identityId]);
  const managers = useAsync(
    () => (identity.data?.manager_identity_id ? identitiesApi.get(identity.data.manager_identity_id) : Promise.resolve(null)),
    [identity.data?.manager_identity_id],
    { enabled: Boolean(identity.data?.manager_identity_id) },
  );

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

  const toggleServiceAccount = async (isService: boolean) => {
    try {
      await identitiesApi.update(identityId, { account_type: isService ? 'service' : 'person' });
      toast('success', isService ? 'Marked as service account' : 'Marked as person');
      await identity.reload();
      await risk.reload();
    } catch (err) {
      toast('error', 'Could not update account type', err instanceof Error ? err.message : 'Try again.');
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
                <span className="flex items-center gap-1.5" data-testid="identity-manager-line">
                  <UserRound className="h-3.5 w-3.5 text-slate-400" />
                  {managers.data ? (
                    <Link to={`/identities/${managers.data.id}`} className="font-medium text-indigo-600 hover:underline dark:text-indigo-400">
                      {managers.data.display_name ?? managers.data.username}
                    </Link>
                  ) : (
                    <span className="text-slate-400">No manager</span>
                  )}
                  {data.manager_locked ? (
                    <Badge tone="amber" className="ml-1" testId="identity-manager-locked">
                      <Lock className="mr-1 h-3 w-3" /> locked
                    </Badge>
                  ) : null}
                </span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" onClick={() => navigate('/identities')}>Back</Button>
            <Button
              variant="secondary"
              icon={<UserRoundCog className="h-4 w-4" />}
              onClick={() => setManagerOpen(true)}
              disabled={!(user?.role === 'admin')}
              data-testid="identity-set-manager"
            >
              Manager
            </Button>
            <Button variant="danger" onClick={() => void deleteIdentity()}>Delete</Button>
          </div>
        </div>
      </Card>

      {risk.data && (risk.data.signals.length > 0 || (risk.data.identity as { risk_score?: number }).risk_score) ? (
        <Card
          title="Risk"
          description="Signals computed from dormant, privileged, service and leaver access."
          actions={
            user?.role === 'admin' ? (
              <label className="flex items-center gap-2 text-sm">
                <Toggle
                  checked={identity.data?.account_type === 'service'}
                  onChange={toggleServiceAccount}
                  label="Service account"
                  disabled={false}
                />
                Service account
              </label>
            ) : undefined
          }
          data-testid="identity-risk-card"
        >
          <div className="flex items-center gap-4">
            <div className="text-3xl font-semibold text-slate-900 dark:text-slate-50">
              {(risk.data.identity as { risk_score?: number }).risk_score ?? 0}
            </div>
            <div>
              <Badge tone={LEVEL_TONE[(risk.data.identity as { risk_level?: string }).risk_level ?? 'none'] ?? 'slate'}>
                {(risk.data.identity as { risk_level?: string }).risk_level ?? 'none'}
              </Badge>
              <p className="mt-1 text-xs text-slate-500">sum of active signal weights, capped at 100</p>
            </div>
          </div>
          <ul className="mt-4 space-y-2">
            {risk.data.signals.map((signal) => (
              <li key={signal.signal} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-700 dark:text-slate-300">{signal.label ?? signal.signal}</span>
                  <span className="flex items-center gap-2">
                    <Badge tone={SIGNAL_TONE[signal.severity] ?? 'slate'}>{signal.severity}</Badge>
                    <span className="font-mono text-sm">{signal.score}</span>
                  </span>
                </div>
                {signal.description ? <p className="mt-1 text-xs text-slate-500">{signal.description}</p> : null}
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      {violations.data && violations.data.total > 0 ? (
        <Card title="Policy violations" description="Open or acknowledged separation-of-duties conflicts." data-testid="identity-violations-card">
          <ul className="space-y-2">
            {violations.data.items.map((row) => (
              <li key={row.id} className="flex items-center justify-between text-sm">
                <Link to="/violations" className="link">{row.policy_name}</Link>
                <Badge tone={row.status === 'open' ? 'rose' : 'amber'}>{row.status}</Badge>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      <ProvenanceCard provenance={provenance.data} identity={data} manager={managers.data} loading={provenance.loading} />

      <ManagerModal
        identity={data}
        open={managerOpen}
        onClose={() => setManagerOpen(false)}
        onSaved={() => {
          void identity.reload();
          void provenance.reload();
          void managers.reload();
        }}
      />

      <Tabs<TabKey>
        defaultTab="accounts"
        onChange={setTab}
        tabs={[
          { key: 'accounts', label: 'Accounts', count: accounts.data?.length },
          { key: 'access', label: 'Access', count: (entitlements.data?.length ?? 0) + (profiles.data?.length ?? 0) },
          { key: 'timeline', label: 'Timeline', count: timeline.data?.total },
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
          {user?.role === 'admin' || user?.role === 'auditor' ? (
            <Card title="Access requests" description="Requests for this identity" padded={false}>
              {accessRequests.loading ? (
                <div className="p-5"><Skeleton className="h-32" /></div>
              ) : (accessRequests.data?.items ?? []).length === 0 ? (
                <EmptyState icon={<Layers className="h-5 w-5" />} title="No access requests" description="Requests for this identity will appear here." />
              ) : (
                <DataTable
                  columns={requestColumns}
                  rows={accessRequests.data?.items ?? []}
                  rowKey={(row) => row.id}
                  onRowClick={(row) => navigate(`/requests/${row.id}`)}
                />
              )}
            </Card>
          ) : null}
        </div>
      ) : null}

      {tab === 'timeline' ? (
        <Card title="Timeline" description="Lifecycle events and audit entries for this identity" padded={false} data-testid="identity-timeline">
          {timeline.loading ? (
            <div className="p-5"><Skeleton className="h-40" /></div>
          ) : (timeline.data?.items ?? []).length === 0 ? (
            <EmptyState title="No activity yet" description="Lifecycle events and audit entries for this identity will appear here." />
          ) : (
            <ol className="divide-y divide-slate-100 dark:divide-slate-800">
              {(timeline.data?.items ?? []).map((entry) => (
                <li key={`${entry.kind}-${entry.id}`} className="flex items-start gap-3 px-5 py-3">
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${entry.kind === 'lifecycle_event' ? 'bg-indigo-500' : 'bg-slate-400'}`} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                        {entry.kind === 'lifecycle_event' ? (
                          <span className="capitalize">{entry.event_type?.replace('_', ' ')}</span>
                        ) : (
                          entry.action
                        )}
                      </p>
                      {entry.kind === 'lifecycle_event' ? (
                        <Badge tone="indigo">event</Badge>
                      ) : (
                        <Badge tone="slate">audit</Badge>
                      )}
                      {entry.privileged ? <Badge tone="rose">Privileged</Badge> : null}
                    </div>
                    {entry.kind === 'lifecycle_event' ? (
                      <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                        {entry.source_name ? `Source: ${entry.source_name}` : 'Lifecycle change'}
                        {entry.occurred_at ? ` · ${formatDateTime(entry.occurred_at)}` : ''}
                      </p>
                    ) : (
                      <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                        by {entry.actor}
                        {entry.occurred_at ? ` · ${formatDateTime(entry.occurred_at)}` : ''}
                      </p>
                    )}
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

/**
 * Where this identity's attributes come from: the winning authoritative source (by rank),
 * which fields it supplies, and which fields an administrator set by hand (locked).
 */
function ProvenanceCard({
  provenance,
  identity,
  manager,
  loading,
}: {
  provenance: IdentityAttributeSource | null;
  identity: Identity;
  manager: Identity | null;
  loading: boolean;
}) {
  return (
    <Card title="Provenance" description="Which source supplies this identity's attributes (strict top-wins)" padded={false} data-testid="provenance-card">
      {loading && !provenance ? (
        <div className="p-5"><Skeleton className="h-16" /></div>
      ) : provenance && provenance.source_id !== null ? (
        <dl className="grid grid-cols-1 gap-x-6 gap-y-3 px-5 py-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <div className="min-w-0">
            <dt className="text-xs uppercase tracking-wider text-slate-400">Attribute source</dt>
            <dd className="mt-1 flex items-center gap-1.5 font-medium text-slate-900 dark:text-slate-100" data-testid="provenance-source">
              <Database className="h-3.5 w-3.5 text-indigo-500" />
              <Link to={`/sources/${provenance.source_id}`} className="truncate hover:text-indigo-600 hover:underline dark:hover:text-indigo-400">
                {provenance.source_name ?? `Source #${provenance.source_id}`}
              </Link>
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Rank</dt>
            <dd className="mt-1 text-slate-700 dark:text-slate-300">
              {provenance.rank !== null ? `#${provenance.rank} in precedence` : '—'}
              <span className="ml-2">
                <Badge tone={provenance.authoritative ? 'emerald' : 'slate'}>
                  {provenance.authoritative ? 'Authoritative' : 'Not authoritative'}
                </Badge>
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Fields supplied</dt>
            <dd className="mt-1 flex flex-wrap gap-1" data-testid="provenance-fields">
              {(provenance.fields.length ? provenance.fields : ['(none)']).map((field) => (
                <Badge key={field} tone="slate" className="font-mono text-[11px]">{field}</Badge>
              ))}
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Set by hand</dt>
            <dd className="mt-1 flex flex-wrap gap-1" data-testid="provenance-manual">
              {provenance.manual_fields.length === 0 ? (
                <span className="text-slate-400">Nothing — fully authoritative</span>
              ) : (
                provenance.manual_fields.map((field) => (
                  <Badge key={field} tone="amber" className="font-mono text-[11px]">
                    <Lock className="mr-1 h-3 w-3" />{field}
                  </Badge>
                ))
              )}
            </dd>
          </div>
          <div className="sm:col-span-2 lg:col-span-4">
            <dt className="text-xs uppercase tracking-wider text-slate-400">Manager</dt>
            <dd className="mt-1 text-slate-700 dark:text-slate-300" data-testid="provenance-manager">
              {manager ? (
                <>
                  <Link to={`/identities/${manager.id}`} className="font-medium text-indigo-600 hover:underline dark:text-indigo-400">
                    {manager.display_name ?? manager.username}
                  </Link>
                  <span className="text-slate-400"> · </span>
                  {identity.manager_locked ? (
                    <span className="text-amber-700 dark:text-amber-300">set by hand (locked); sync will not replace it</span>
                  ) : (
                    <span className="text-slate-500 dark:text-slate-400">from {provenance.source_name ?? 'the authoritative source'}</span>
                  )}
                </>
              ) : (
                <span className="text-slate-400">No manager</span>
              )}
            </dd>
          </div>
        </dl>
      ) : (
        <div className="px-5 py-4 text-sm text-slate-500 dark:text-slate-400" data-testid="provenance-manual-only">
          <p>
            No authoritative source supplies this identity.{' '}
            {provenance?.manual_fields.length ? (
              <>
                Fields set by hand:{' '}
                {provenance.manual_fields.map((field) => (
                  <Badge key={field} tone="amber" className="mr-1 font-mono text-[11px]">
                    <Lock className="mr-1 h-3 w-3" />{field}
                  </Badge>
                ))}
              </>
            ) : (
              'It was created manually and is not claimed by any authoritative source.'
            )}
          </p>
        </div>
      )}
    </Card>
  );
}
