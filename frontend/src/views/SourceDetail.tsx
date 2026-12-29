import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  Cloud,
  Database,
  FileSpreadsheet,
  Fingerprint,
  Globe,
  Link2,
  Network,
  Play,
  RefreshCw,
  RotateCcw,
  Trash2,
  Upload,
} from 'lucide-react';
import { entitlementsApi, sourcesApi, syncsApi } from '../api';
import type {
  Account,
  CorrelationCriterion,
  Source,
  SourceDeltaState,
  SyncRun,
  UncorrelatedAccount,
  WebApiConfig,
} from '../api/types';
import { ldapStateFromConfig, LdapEncryptionBadge } from '../components/ldap/LdapConnection';
import { googleStateFromConfig } from '../components/google/GoogleConnection';
import { scimStateFromConfig } from '../components/scim/ScimConnection';
import { WebApiConfigCard } from '../components/webapi/WebApiConfigCard';
import { IdentitySelect } from '../components/governance/RoutingCard';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  Card,
  DataTable,
  Drawer,
  EmptyState,
  Field,
  Input,
  Modal,
  PageSkeleton,
  Skeleton,
  Stat,
  statusTone,
  Tabs,
  Textarea,
  Toggle,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';
import { formatDateTime } from '../utils/format';

type TabKey = 'overview' | 'accounts' | 'entitlements' | 'correlation' | 'sync' | 'settings';

const TYPE_ICON: Record<string, typeof Database> = {
  delimited_file: FileSpreadsheet,
  ldap: Network,
  entra: Globe,
  web_api: Database,
  scim: Fingerprint,
  google_workspace: Cloud,
};

/** Types that read their accounts from a live service; no file upload applies to them. */
const LIVE_TYPES = new Set(['ldap', 'entra', 'web_api', 'scim', 'google_workspace']);

function configOf(data: Source): Record<string, unknown> {
  return (data.connector_config ?? {}) as Record<string, unknown>;
}

function statOf(run: SyncRun | undefined, key: string): number | null {
  const value = run?.stats?.[key];
  return typeof value === 'number' ? value : null;
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  return formatDateTime(date);
}

function duration(run: SyncRun): string {
  if (!run.started_at || !run.finished_at) return '—';
  const seconds = (new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()) / 1000;
  return `${seconds.toFixed(2)}s`;
}

/** ``delta`` / ``full`` land in the run stats as JSON booleans (true/false). */
function deltaMode(run: SyncRun): string {
  const stats = run.stats as Record<string, unknown> | undefined;
  const delta = stats?.delta;
  const full = stats?.full;
  if (delta === true || delta === 1) return 'delta';
  if (full === true || full === 1) return 'full';
  return '';
}

function DeltaModeBadge({ run }: { run: SyncRun }) {
  const mode = deltaMode(run);
  if (mode === 'delta') return <Badge tone="emerald" testId={`run-mode-${run.id}`}>Delta</Badge>;
  if (mode === 'full') return <Badge tone="slate" testId={`run-mode-${run.id}`}>Full</Badge>;
  return <span className="text-slate-400">—</span>;
}

const DELTA_MECHANISM_LABEL: Record<string, string> = {
  graph_delta: 'Microsoft Graph delta query',
  dirsync: 'Active Directory DirSync control',
  modify_timestamp: 'modifyTimestamp filter',
  modify_timestamp_usn: 'modifyTimestamp + uSNChanged filter',
};

function DeltaStateCard({
  state,
  sourceType,
  onReset,
  resetting,
  canReset,
}: {
  state: SourceDeltaState | null;
  sourceType: string;
  onReset: () => void;
  resetting: boolean;
  canReset: boolean;
}) {
  const mechanism = state?.mechanism ? (DELTA_MECHANISM_LABEL[state.mechanism] ?? state.mechanism) : '—';
  const isLdap = sourceType === 'ldap';
  const label = state?.mechanism
    ? (DELTA_MECHANISM_LABEL[state.mechanism] ?? state.mechanism)
    : isLdap
      ? 'modifyTimestamp filter (or DirSync when advertised)'
      : 'Microsoft Graph delta query';
  return (
    <Card
      title="Delta aggregation"
      description="Only the records the directory reports changed since the last run are fetched on a re-sync."
      data-testid="card-delta-state"
      actions={
        <Button
          variant="secondary"
          icon={<RotateCcw className="h-4 w-4" />}
          onClick={onReset}
          loading={resetting}
          disabled={!canReset}
          data-testid="delta-force-full"
        >
          Force full sync
        </Button>
      }
    >
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Enabled</dt>
          <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-enabled">
            {state?.delta_enabled ? 'On — re-syncs fetch only changes' : 'Off — every run is a full snapshot'}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Mechanism</dt>
          <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-mechanism">{label}</dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">State</dt>
          <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-has-state">
            {state?.has_state ? 'Stored — the next run re-uses it' : 'None yet — the next run is a full snapshot'}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Last captured</dt>
          <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-seen-at">{formatTime(state?.seen_at ?? null)}</dd>
        </div>
        {isLdap ? (
          <div>
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Watermark</dt>
            <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200" data-testid="delta-watermark">
              {state?.watermark ?? '—'}
            </dd>
          </div>
        ) : (
          <div>
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Delta link</dt>
            <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-link">
              {state?.has_delta_link ? 'Stored' : 'Not stored'}
            </dd>
          </div>
        )}
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Mechanism on last run</dt>
          <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="delta-last-mechanism">{mechanism}</dd>
        </div>
      </dl>
    </Card>
  );
}

/**
 * Why accounts stay uncorrelated on this source, in the backend's own terms: identities are
 * created only by an authoritative source's sync (and only when it has an identity profile);
 * an account links when one of the source's ordered rules matches an identity (first match wins,
 * existing links are never rewritten), by the authoritative fallback (email, account name, native
 * id — only when the rules linked nothing in that sync) or when an administrator links it by hand.
 */
function UncorrelatedExplanation({
  source,
  canEdit,
  onEditRules,
}: {
  source: Source;
  canEdit: boolean;
  onEditRules: () => void;
}) {
  const rules = source.correlation_config ?? [];
  const pairs = rules.map((rule) => (
    <span key={`${rule.account_attr}-${rule.identity_attr}`} className="whitespace-nowrap font-mono text-slate-700 dark:text-slate-300">
      {rule.account_attr} → {rule.identity_attr}
    </span>
  ));
  const linkClass = 'font-medium underline underline-offset-2';
  return (
    <div
      className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200"
      data-testid="uncorrelated-explanation"
    >
      <p>
        {source.is_authoritative
          ? source.identity_profile_id == null
            ? 'This source is authoritative but has no identity profile, so a sync creates no identity; it only links its accounts to identities that already exist.'
            : 'This source is authoritative with an identity profile: a sync creates an identity for each new record and links the account to it.'
          : 'This source is not authoritative: a sync only links its accounts to identities that already exist and never creates one.'}
      </p>
      <p className="mt-1">
        {rules.length === 0
          ? 'It has no correlation rules, so a sync has nothing to match an account on.'
          : (
              <>
                A sync tries its {rules.length === 1 ? 'rule' : `${rules.length} rules`} ({intersperse(pairs)})
                {rules.length === 1 ? ' and links the account on a match' : ' in that order and links the account on the first match'};
                an existing link is never rewritten.
              </>
            )}
        {source.is_authoritative && (
          <>
            {' '}
            When the rules link no account at all in a sync, the remaining accounts are linked
            by email, then account name, then native id instead.
          </>
        )}
      </p>
      <p className="mt-1">
        {canEdit ? (
          <button type="button" className={linkClass} onClick={onEditRules}>
            Edit the rules
          </button>
        ) : (
          'Ask an administrator to edit the rules'
        )}
        {' or '}
        <Link to="/uncorrelated" className={linkClass}>
          link the accounts by hand
        </Link>
        , then sync again.
      </p>
    </div>
  );
}

/** ``a, b, c`` → ``a, b then c`` (the order is what matters for correlation rules). */
function intersperse(items: ReactNode[]): ReactNode[] {
  return items.flatMap((item, index) => (index === 0 ? [item] : [index === items.length - 1 ? ' then ' : ', ', item]));
}

export function SourceDetail() {
  const { id } = useParams();
  const sourceId = Number(id);
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [tab, setTab] = useState<TabKey>('overview');
  const [run, setRun] = useState<SyncRun | null>(null);
  const [uploading, setUploading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [criteriaDraft, setCriteriaDraft] = useState<CorrelationCriterion[] | null>(null);
  const [resettingDelta, setResettingDelta] = useState(false);

  const source = useAsync(() => sourcesApi.get(sourceId), [sourceId]);
  const runs = useAsync(() => syncsApi.list({ source_id: sourceId, limit: 50 }), [sourceId]);
  const accounts = useAsync(() => sourcesApi.accounts(sourceId, { limit: 200 }), [sourceId]);
  const uncorrelated = useAsync(() => sourcesApi.uncorrelated(sourceId), [sourceId]);
  const correlation = useAsync(() => sourcesApi.correlationPreview(sourceId), [sourceId]);
  const entitlements = useAsync(() => entitlementsApi.list({ source_id: sourceId, limit: 200 }), [sourceId]);
  const isDeltaType = source.data?.source_type === 'ldap' || source.data?.source_type === 'entra';
  const deltaState = useAsync<SourceDeltaState>(() => sourcesApi.delta(sourceId), [sourceId], {
    enabled: isDeltaType,
  });

  const reloadAll = useCallback(() => {
    void source.reload();
    void runs.reload();
    void accounts.reload();
    void uncorrelated.reload();
    void correlation.reload();
    void entitlements.reload();
    void deltaState.reload();
  }, [source, runs, accounts, uncorrelated, correlation, entitlements, deltaState]);

  const onResetDelta = async () => {
    setResettingDelta(true);
    try {
      await sourcesApi.resetDelta(sourceId);
      toast('success', 'Delta state cleared', 'The next sync will run a full snapshot.');
      void deltaState.reload();
    } catch (err) {
      toast('error', 'Reset failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setResettingDelta(false);
    }
  };

  const onUpload = async (selected: File) => {
    setUploading(true);
    try {
      const result = await sourcesApi.upload(sourceId, selected);
      if (result.status === 'failed') {
        toast('error', 'Sync failed', result.error ?? 'The run did not complete.');
      } else {
        toast('success', 'Upload accepted', `Sync run #${result.run_id} finished with status ${result.status}.`);
      }
      reloadAll();
      setTab('sync');
    } catch (err) {
      toast('error', 'Upload failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setUploading(false);
    }
  };

  const onSync = async () => {
    setSyncing(true);
    try {
      const result = await sourcesApi.sync(sourceId);
      if (result.status === 'failed') {
        toast('error', 'Sync failed', result.error ?? 'The run did not complete.');
      } else {
        toast('success', 'Sync complete', `Run #${result.run_id} · ${result.stats?.accounts_seen ?? 0} accounts seen.`);
      }
      reloadAll();
    } catch (err) {
      toast('error', 'Sync failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setSyncing(false);
    }
  };

  const onDelete = async () => {
    try {
      await sourcesApi.remove(sourceId);
      toast('success', 'Source deleted');
      navigate('/sources');
    } catch (err) {
      toast('error', 'Delete failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  const onSaveCriteria = async () => {
    if (!criteriaDraft) return;
    try {
      await sourcesApi.update(sourceId, { correlation_config: criteriaDraft });
      toast('success', 'Correlation rules saved');
      setCriteriaDraft(null);
      reloadAll();
    } catch (err) {
      toast('error', 'Save failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  const accountColumns = useMemo<Column<Account>[]>(
    () => [
      { key: 'native_id', header: 'Native ID', sortValue: (row) => row.native_id, render: (row) => <span className="font-mono text-xs">{row.native_id}</span> },
      { key: 'name', header: 'Account', sortValue: (row) => row.account_name ?? '', render: (row) => row.account_name ?? row.display_name ?? '—' },
      { key: 'email', header: 'Email', sortValue: (row) => row.email ?? '', render: (row) => row.email ?? '—' },
      {
        key: 'identity',
        header: 'Identity',
        render: (row) =>
          row.identity_id ? (
            <Link to={`/identities/${row.identity_id}`} className="link text-xs">
              Linked · #{row.identity_id}
            </Link>
          ) : (
            <Badge tone="amber" dot>
              Uncorrelated
            </Badge>
          ),
      },
      { key: 'status', header: 'Active', render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>) },
      {
        key: 'entitlements',
        header: 'Entitlements',
        render: (row) => (
          <div className="flex flex-wrap gap-1">
            {row.entitlements.slice(0, 3).map((name) => (
              <Badge key={name} tone="slate">
                {name}
              </Badge>
            ))}
            {row.entitlements.length > 3 ? <Badge tone="slate">+{row.entitlements.length - 3}</Badge> : null}
          </div>
        ),
      },
    ],
    [],
  );

  const uncorrelatedColumns = useMemo<Column<UncorrelatedAccount>[]>(
    () => [
      { key: 'native_id', header: 'Native ID', render: (row) => <span className="font-mono text-xs">{row.native_id}</span> },
      { key: 'name', header: 'Account', render: (row) => row.account_name ?? row.display_name ?? '—' },
      { key: 'email', header: 'Email', render: (row) => row.email ?? '—' },
      { key: 'last_seen', header: 'Last seen', render: (row) => formatTime(row.last_seen_at) },
    ],
    [],
  );

  if (source.loading && !source.data) return <PageSkeleton />;
  if (!source.data) {
    return (
      <EmptyState
        icon={<Database className="h-5 w-5" />}
        title="Source not found"
        description="It may have been deleted."
        action={
          <Button variant="secondary" onClick={() => navigate('/sources')}>
            Back to sources
          </Button>
        }
      />
    );
  }

  const data: Source = source.data;
  const Icon = TYPE_ICON[data.source_type] ?? Database;
  const latest = runs.data?.items[0];
  const runItems = runs.data?.items ?? [];
  const uncorrelatedItems = uncorrelated.data ?? [];
  const isLdap = data.source_type === 'ldap';
  const isScim = data.source_type === 'scim';
  const isGoogle = data.source_type === 'google_workspace';
  const isLive = LIVE_TYPES.has(data.source_type);
  const ldapConfig = isLdap ? ldapStateFromConfig(data.connector_config as Record<string, unknown>) : null;
  const scimConfig = isScim ? scimStateFromConfig(configOf(data)) : null;
  const googleConfig = isGoogle ? googleStateFromConfig(configOf(data)) : null;

  return (
    <div className="space-y-6 animate-fade-in">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
            <Icon className="h-6 w-6" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">{data.name}</h2>
              <Badge tone="slate" className="capitalize">
                {data.source_type.replace('_', ' ')}
              </Badge>
              {ldapConfig ? <LdapEncryptionBadge encryption={ldapConfig.encryption} /> : null}
              {data.is_authoritative ? <Badge tone="indigo">Authoritative</Badge> : null}
              {!data.is_active ? <Badge tone="amber">Inactive</Badge> : null}
            </div>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {data.description ?? 'No description'} ·{' '}
              {data.sync_interval_minutes ? `Syncs every ${data.sync_interval_minutes} min` : 'Manual sync'} · Guard {data.delete_guard_percent}%
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {!isLive ? (
            <label className="btn-secondary cursor-pointer">
              <Upload className="h-4 w-4" />
              {uploading ? 'Uploading…' : 'Upload file'}
              <input type="file" accept=".csv,.tsv,.txt,.xlsx" className="sr-only" onChange={(event) => { const f = event.target.files?.[0]; if (f) void onUpload(f); event.target.value = ''; }} disabled={!isAdmin} />
            </label>
          ) : null}
          <Button icon={<Play className="h-4 w-4" />} loading={syncing} onClick={() => void onSync()} disabled={!isAdmin}>
            Sync now
          </Button>
        </div>
      </div>

      <Tabs<TabKey>
        defaultTab="overview"
        onChange={setTab}
        tabs={[
          { key: 'overview', label: 'Overview' },
          { key: 'accounts', label: 'Accounts', count: data.account_count },
          { key: 'entitlements', label: 'Entitlements', count: data.entitlement_count },
          { key: 'correlation', label: 'Correlation', count: uncorrelatedItems.length },
          { key: 'sync', label: 'Sync', count: runItems.length },
          { key: 'settings', label: 'Settings' },
        ]}
      />

      {tab === 'overview' ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Stat label="Accounts" value={data.account_count} icon={<Database className="h-5 w-5" />} />
          <Stat label="Entitlements" value={data.entitlement_count} icon={<Link2 className="h-5 w-5" />} tone="amber" />
          {isScim ? (
            <Stat
              label="Inactive users"
              value={statOf(latest, 'inactive_users') ?? '—'}
              hint="active=false, aggregated with the inactive flag"
              icon={<Fingerprint className="h-5 w-5" />}
              tone="amber"
              testId="stat-scim-inactive"
            />
          ) : isGoogle ? (
            <Stat
              label="Suspended"
              value={statOf(latest, 'suspended') ?? '—'}
              hint={(() => {
                const superAdmins = statOf(latest, 'super_admins');
                return superAdmins != null ? `${superAdmins} super admin(s) after the last sync` : 'From the last sync';
              })()}
              icon={<Cloud className="h-5 w-5" />}
              tone="amber"
              testId="stat-google-suspended"
            />
          ) : (
            <Stat
              label="Last sync"
              value={latest?.status ? latest.status : 'Never'}
              hint={formatTime(data.last_sync_at)}
              icon={<RefreshCw className="h-5 w-5" />}
              tone={latest?.status === 'failed' ? 'rose' : 'emerald'}
            />
          )}
          <Stat label="Delete guard" value={`${data.delete_guard_percent}%`} hint="Missing accounts abort the run" icon={<FileSpreadsheet className="h-5 w-5" />} tone="sky" />
        </div>
      ) : null}

      {tab === 'overview' && (isScim || isGoogle) ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Stat
            label="Last sync"
            value={latest?.status ? latest.status : 'Never'}
            hint={formatTime(data.last_sync_at)}
            icon={<RefreshCw className="h-5 w-5" />}
            tone={latest?.status === 'failed' ? 'rose' : 'emerald'}
          />
          {isScim ? (
            <>
              <Stat label="Groups" value={statOf(latest, 'groups') ?? '—'} hint="Read from GET /Groups" icon={<Link2 className="h-5 w-5" />} tone="sky" testId="stat-scim-groups" />
              <Stat
                label="Membership"
                value={scimConfig?.membershipMode === 'group_members' ? 'Group members' : "User's groups"}
                hint={scimConfig?.membershipMode === 'group_members' ? 'Resolved from each group’s members' : 'Read from each user resource'}
                icon={<Fingerprint className="h-5 w-5" />}
                testId="stat-scim-membership"
              />
              <Stat
                label="Pages"
                value={latest?.stats?.pages_fetched ?? '—'}
                hint={`${scimConfig?.pageSize ?? 100} per request (server may cap)`}
                icon={<Database className="h-5 w-5" />}
                testId="stat-scim-pages"
              />
            </>
          ) : (
            <>
              <Stat label="Groups" value={statOf(latest, 'groups') ?? '—'} hint="Directory groups" icon={<Link2 className="h-5 w-5" />} tone="sky" testId="stat-google-groups" />
              <Stat label="Admin roles" value={statOf(latest, 'roles') ?? '—'} hint={googleConfig?.fetchRoles ? 'Role assignments read' : 'Role sync is off'} icon={<Link2 className="h-5 w-5" />} tone="sky" testId="stat-google-roles" />
              <Stat
                label="Privileged"
                value={statOf(latest, 'privileged_accounts') ?? '—'}
                hint={`${statOf(latest, 'super_admins') ?? 0} super · ${statOf(latest, 'delegated_admins') ?? 0} delegated admin(s)`}
                icon={<Cloud className="h-5 w-5" />}
                tone="rose"
                testId="stat-google-privileged"
              />
            </>
          )}
        </div>
      ) : null}

      {tab === 'overview' ? (
        ldapConfig ? (
          <Card title="Directory connection" description="How this source connects to the directory">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">URL</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{(data.connector_config as Record<string, unknown>).url as string}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Bind DN (service account)</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{ldapConfig.bindDn}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Base DN</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{ldapConfig.baseDn}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Filter</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{ldapConfig.filter}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Account attribute</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{ldapConfig.accountAttr}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Entitlements</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  <span className="font-mono text-xs">{ldapConfig.entitlementsAttr}</span>
                  {ldapConfig.groupBaseDn ? <span className="text-slate-500"> + group search</span> : null}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Encryption</dt>
                <dd className="mt-0.5">
                  <LdapEncryptionBadge encryption={ldapConfig.encryption} />
                  {ldapConfig.tlsVerify ? null : <span className="ml-2 text-xs text-amber-600 dark:text-amber-400">certificate verification disabled</span>}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Bind password</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{data.has_secret ? '•••••••• (stored, write-only)' : 'not set'}</dd>
              </div>
            </dl>
          </Card>
        ) : data.source_type === 'entra' ? (
          <Card title="Entra tenant" description="How this source connects to Microsoft Graph">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Tenant ID</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">
                  {(data.connector_config as Record<string, unknown>).tenant_id as string}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Application (client) ID</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">
                  {(data.connector_config as Record<string, unknown>).client_id as string}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Graph base URL</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">
                  {((data.connector_config as Record<string, unknown>).graph_base as string) ?? 'https://graph.microsoft.com/v1.0'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Authority</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">
                  {((data.connector_config as Record<string, unknown>).authority as string) ??
                    `https://login.microsoftonline.com/${(data.connector_config as Record<string, unknown>).tenant_id as string}/v2.0`}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Page size</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {((data.connector_config as Record<string, unknown>).page_size as number) ?? 100}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Sync</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  users
                  {(data.connector_config as Record<string, unknown>).include_groups !== false ? ' + groups' : ''}
                  {(data.connector_config as Record<string, unknown>).include_app_roles !== false ? ' + app roles' : ''}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Group types</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {((data.connector_config as Record<string, unknown>).group_types as string[] | undefined)?.length
                    ? ((data.connector_config as Record<string, unknown>).group_types as string[]).join(', ')
                    : 'all'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Client secret</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{data.has_secret ? '•••••••• (stored, write-only)' : 'not set'}</dd>
              </div>
            </dl>
          </Card>
        ) : isScim && scimConfig ? (
          <Card title="SCIM 2.0 service" description="How this source reads users and groups from the identity provider" data-testid="card-scim">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <div className="sm:col-span-2">
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Base URL</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{configOf(data).base_url as string}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Authentication</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200 capitalize">{scimConfig.authType.replace(/_/g, ' ')}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Secret</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{data.has_secret ? '•••••••• (stored, write-only)' : 'not set'}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Membership mode</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {scimConfig.membershipMode === 'group_members' ? 'Group members (GET /Groups)' : "User's groups attribute"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Groups</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{statOf(latest, 'groups') ?? '—'} after the last sync</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Entitlement prefix</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{scimConfig.entitlementPrefix}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Inactive users</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{scimConfig.includeInactive ? 'Included, flagged inactive' : 'Skipped'}</dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">User filter</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{scimConfig.userFilter || 'none'}</dd>
              </div>
            </dl>
          </Card>
        ) : isGoogle && googleConfig ? (
          <Card title="Google Workspace" description="How this source reads the Directory API through a service account" data-testid="card-google">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Subject (impersonated admin)</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{googleConfig.subjectEmail}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Domain</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{googleConfig.domain || 'all domains'}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Service account key</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">{data.has_secret ? '•••••••• (stored, write-only)' : 'not set'}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Customer ID</dt>
                <dd className="mt-0.5 font-mono text-xs text-slate-800 dark:text-slate-200">{googleConfig.customerId}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Suspended users</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {googleConfig.includeSuspended ? `${statOf(latest, 'suspended') ?? 0} included (flagged inactive)` : 'excluded'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Super admins</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200" data-testid="google-super-admins">
                  {statOf(latest, 'super_admins') ?? '—'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Admin roles</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {googleConfig.fetchRoles ? `${statOf(latest, 'roles') ?? 0} role(s) after the last sync` : 'role sync is off'}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">Privileged accounts</dt>
                <dd className="mt-0.5 text-slate-800 dark:text-slate-200">
                  {statOf(latest, 'privileged_accounts') ?? '—'}
                </dd>
              </div>
            </dl>
          </Card>
        ) : data.source_type === 'web_api' ? (
          <WebApiConfigCard config={data.connector_config as unknown as WebApiConfig} hasSecret={data.has_secret} />
        ) : (
          <Card title="Configuration" description="How this source is parsed and mapped">
            <pre className="overflow-x-auto rounded-lg bg-slate-50 p-4 text-xs leading-relaxed text-slate-700 dark:bg-slate-950 dark:text-slate-300">
              {JSON.stringify(data.connector_config, null, 2)}
            </pre>
          </Card>
        )
      ) : null}

      {tab === 'overview' && isDeltaType ? (
        <DeltaStateCard
          state={deltaState.data ?? null}
          sourceType={data.source_type}
          onReset={() => void onResetDelta()}
          resetting={resettingDelta}
          canReset={isAdmin}
        />
      ) : null}

      {tab === 'accounts' ? (
        <DataTable
          columns={accountColumns}
          rows={accounts.data ?? []}
          loading={accounts.loading}
          rowKey={(row) => row.id}
          emptyTitle="No accounts yet"
          emptyDescription={isLive ? 'Run a sync to aggregate accounts from the service.' : 'Upload a file to aggregate accounts from this source.'}
        />
      ) : null}

      {tab === 'entitlements' ? (
        <DataTable
          columns={[
            { key: 'name', header: 'Name', sortValue: (row) => row.name, render: (row) => <span className="font-medium">{row.display_name ?? row.name}</span> },
            { key: 'type', header: 'Type', sortValue: (row) => row.entitlement_type, render: (row) => <Badge tone="slate" className="capitalize">{row.entitlement_type.replace('_', ' ')}</Badge> },
            { key: 'privileged', header: 'Privileged', render: (row) => (row.is_privileged ? <Badge tone="rose">Privileged</Badge> : <span className="text-slate-400">—</span>) },
            { key: 'holders', header: 'Holders', sortValue: (row) => row.holder_count, render: (row) => <span className="font-medium">{row.holder_count}</span> },
          ]}
          rows={entitlements.data?.items ?? []}
          loading={entitlements.loading}
          rowKey={(row) => row.id}
          emptyTitle="No entitlements"
          emptyDescription="Entitlements appear once accounts carry groups or roles."
        />
      ) : null}

      {tab === 'correlation' ? (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <Card
            title="Correlation rules"
            description="Ordered, first match wins"
            actions={
              <Button variant="secondary" className="px-3 py-1.5 text-xs" onClick={() => setCriteriaDraft(data.correlation_config)} disabled={!isAdmin}>
                Edit
              </Button>
            }
          >
            {correlation.loading ? (
              <Skeleton className="h-32" />
            ) : (
              <>
                <div className="mb-4 grid grid-cols-3 gap-3">
                  <div className="rounded-lg bg-slate-50 p-3 text-center dark:bg-slate-800">
                    <p className="text-2xl font-semibold text-slate-900 dark:text-slate-50">{correlation.data?.total ?? 0}</p>
                    <p className="text-xs text-slate-500 dark:text-slate-400">Accounts</p>
                  </div>
                  <div className="rounded-lg bg-emerald-50 p-3 text-center dark:bg-emerald-500/10">
                    <p className="text-2xl font-semibold text-emerald-700 dark:text-emerald-300">{correlation.data?.matched ?? 0}</p>
                    <p className="text-xs text-emerald-700/70 dark:text-emerald-300/70">Matched</p>
                  </div>
                  <div className="rounded-lg bg-amber-50 p-3 text-center dark:bg-amber-500/10">
                    <p className="text-2xl font-semibold text-amber-700 dark:text-amber-300">{correlation.data?.unmatched ?? 0}</p>
                    <p className="text-xs text-amber-700/70 dark:text-amber-300/70">Unmatched</p>
                  </div>
                </div>
                <ol className="space-y-2">
                  {(data.correlation_config ?? []).map((criterion, index) => (
                    <li key={index} className="flex items-center gap-3 rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-800">
                      <span className="flex h-6 w-6 items-center justify-center rounded-full bg-indigo-50 text-xs font-semibold text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300">
                        {index + 1}
                      </span>
                      <span className="font-mono text-xs">{criterion.account_attr}</span>
                      <span className="text-slate-400">→</span>
                      <span className="font-mono text-xs">{criterion.identity_attr}</span>
                      {criterion.ignore_case ? <Badge tone="slate">Aa</Badge> : <Badge tone="slate">exact</Badge>}
                    </li>
                  ))}
                  {(data.correlation_config ?? []).length === 0 ? (
                    <li className="text-sm text-slate-500 dark:text-slate-400">No rules configured.</li>
                  ) : null}
                </ol>
              </>
            )}
          </Card>
          <Card title="Uncorrelated accounts" description="Accounts on this source without an identity">
            {uncorrelatedItems.length > 0 ? (
              <UncorrelatedExplanation
                source={data}
                canEdit={isAdmin}
                onEditRules={() => setCriteriaDraft(data.correlation_config)}
              />
            ) : null}
            <DataTable
              columns={uncorrelatedColumns}
              rows={uncorrelatedItems}
              loading={uncorrelated.loading}
              rowKey={(row) => row.id}
              pageSize={10}
              maxHeight="max-h-96"
              emptyTitle="All accounts correlated"
              emptyDescription="Every account on this source links to an identity."
            />
          </Card>
        </div>
      ) : null}

      {tab === 'sync' ? (
        <Card
          title="Sync runs"
          description="Newest first"
          padded={false}
        >
          <DataTable
            columns={[
              { key: 'id', header: 'Run', render: (row) => <span className="font-mono text-xs">#{row.id}</span> },
              { key: 'status', header: 'Status', sortValue: (row) => row.status, render: (row) => <Badge tone={statusTone(row.status)} dot>{row.status}</Badge> },
              { key: 'trigger', header: 'Trigger', sortValue: (row) => row.trigger, render: (row) => <span className="capitalize">{row.trigger}</span> },
              { key: 'mode', header: 'Mode', sortValue: (row) => deltaMode(row), render: (row) => <DeltaModeBadge run={row} /> },
              { key: 'started', header: 'Started', sortValue: (row) => row.started_at ?? '', render: (row) => formatTime(row.started_at) },
              { key: 'duration', header: 'Duration', render: (row) => duration(row) },
              { key: 'seen', header: 'Seen', render: (row) => row.stats?.accounts_seen ?? 0 },
              { key: 'linked', header: 'Linked', render: (row) => row.stats?.accounts_linked ?? 0 },
              { key: 'error', header: 'Error', render: (row) => row.error ? <span className="text-rose-600 dark:text-rose-400">{row.error}</span> : <span className="text-slate-400">—</span> },
            ]}
            rows={runItems}
            loading={runs.loading}
            rowKey={(row) => row.id}
            onRowClick={(row) => setRun(row)}
            emptyTitle="No sync runs"
            emptyDescription={isLive ? 'Press Sync now to read the service.' : 'Upload a file or press Sync now to start the first run.'}
          />
        </Card>
      ) : null}

      {tab === 'settings' ? (
        <SourceSettings source={data} onSaved={() => { void source.reload(); toast('success', 'Source updated'); }} onDelete={() => setConfirmDelete(true)} />
      ) : null}

      <Drawer
        open={run !== null}
        title={run ? `Sync run #${run.id}` : ''}
        subtitle={run ? `${run.status} · ${run.trigger} · ${formatTime(run.started_at)}` : undefined}
        onClose={() => setRun(null)}
      >
        {run ? (
          <div className="space-y-5">
            {run.error ? (
              <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300">
                {run.error}
              </div>
            ) : null}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {Object.entries(run.stats ?? {}).map(([key, value]) => (
                <div key={key} className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800">
                  <p className="text-[11px] uppercase tracking-wider text-slate-500 dark:text-slate-400">{key.replace(/_/g, ' ')}</p>
                  <p className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-50">{value}</p>
                </div>
              ))}
            </div>
            <div>
              <p className="label">Logs</p>
              <div className="max-h-64 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-200">
                {run.logs.length > 0 ? run.logs.map((line, index) => <div key={index}>{line}</div>) : <span className="text-slate-500">No log lines recorded.</span>}
              </div>
            </div>
          </div>
        ) : null}
      </Drawer>

      <Modal
        open={criteriaDraft !== null}
        title="Edit correlation rules"
        description="Rules are evaluated in order. The first match links the account."
        onClose={() => setCriteriaDraft(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setCriteriaDraft(null)}>Cancel</Button>
            <Button onClick={() => void onSaveCriteria()}>Save rules</Button>
          </>
        }
      >
        {criteriaDraft ? (
          <div className="space-y-3">
            {criteriaDraft.map((criterion, index) => (
              <div key={index} className="flex flex-wrap items-end gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                <Field label="Account attr" className="flex-1">
                  <Input value={criterion.account_attr} onChange={(event) => setCriteriaDraft((draft) => draft?.map((item, i) => i === index ? { ...item, account_attr: event.target.value } : item) ?? draft)} />
                </Field>
                <Field label="Identity attr" className="flex-1">
                  <Input value={criterion.identity_attr} onChange={(event) => setCriteriaDraft((draft) => draft?.map((item, i) => i === index ? { ...item, identity_attr: event.target.value } : item) ?? draft)} />
                </Field>
                <label className="mb-2 flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                  <Toggle checked={criterion.ignore_case} onChange={(checked) => setCriteriaDraft((draft) => draft?.map((item, i) => i === index ? { ...item, ignore_case: checked } : item) ?? draft)} label="Ignore case" />
                  Ignore case
                </label>
                <Button variant="ghost" className="mb-2" onClick={() => setCriteriaDraft((draft) => draft?.filter((_, i) => i !== index) ?? draft)}>Remove</Button>
              </div>
            ))}
            <Button variant="secondary" onClick={() => setCriteriaDraft((draft) => [...(draft ?? []), { account_attr: 'email', identity_attr: 'email', ignore_case: true }])}>
              Add rule
            </Button>
          </div>
        ) : null}
      </Modal>

      <Modal
        open={confirmDelete}
        title="Delete this source?"
        description="Accounts, entitlements and sync history for this source will be removed. Identities created from it remain."
        onClose={() => setConfirmDelete(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="danger" icon={<Trash2 className="h-4 w-4" />} onClick={() => void onDelete()}>Delete source</Button>
          </>
        }
      >
        <p className="text-sm text-slate-600 dark:text-slate-300">
          You are about to delete <span className="font-semibold">{data.name}</span>. This cannot be undone.
        </p>
      </Modal>
    </div>
  );
}

function SourceSettings({
  source,
  onSaved,
  onDelete,
}: {
  source: Source;
  onSaved: () => void;
  onDelete: () => void;
}) {
  const { user } = useAuth();
  const [name, setName] = useState(source.name);
  const [description, setDescription] = useState(source.description ?? '');
  const [interval, setInterval] = useState(source.sync_interval_minutes?.toString() ?? '');
  const [guard, setGuard] = useState(source.delete_guard_percent);
  const [active, setActive] = useState(source.is_active);
  const [authoritative, setAuthoritative] = useState(source.is_authoritative);
  const [ownerId, setOwnerId] = useState<number | null>(source.owner_identity_id);
  const [technicianId, setTechnicianId] = useState<number | null>(source.technician_identity_id ?? null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isAdmin = user?.role === 'admin';

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await sourcesApi.update(source.id, {
        name,
        description: description || null,
        sync_interval_minutes: interval ? Number(interval) : null,
        delete_guard_percent: guard,
        is_active: active,
        is_authoritative: authoritative,
        owner_identity_id: ownerId,
        technician_identity_id: technicianId,
      });
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the source');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Source settings" description="Changes are audited.">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Name">
          <Input value={name} onChange={(event) => setName(event.target.value)} disabled={!isAdmin} />
        </Field>
        <Field label="Sync interval (minutes)" hint="Empty = manual only">
          <Input type="number" min={5} value={interval} onChange={(event) => setInterval(event.target.value)} disabled={!isAdmin} />
        </Field>
        <Field label="Owner" hint="Accountable for this source; fallback for reviews about it">
          <IdentitySelect value={ownerId} onChange={setOwnerId} disabled={!isAdmin} testId="source-owner" />
        </Field>
        <Field label="Technician" hint="Carries out revokes for this source; empty = default technician">
          <IdentitySelect value={technicianId} onChange={setTechnicianId} disabled={!isAdmin} testId="source-technician" />
        </Field>
        <Field label="Description" className="sm:col-span-2">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} disabled={!isAdmin} />
        </Field>
        <Field label="Delete guard (%)" hint="Abort the run when more accounts than this disappear">
          <Input type="number" min={0} max={100} value={guard} onChange={(event) => setGuard(Number(event.target.value))} disabled={!isAdmin} />
        </Field>
        <div className="space-y-3 sm:pt-6">
          <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
            <Toggle checked={active} onChange={setActive} label="Active" disabled={!isAdmin} />
            Source active
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
            <Toggle checked={authoritative} onChange={setAuthoritative} label="Authoritative" disabled={!isAdmin} />
            Authoritative (creates identities)
          </label>
        </div>
      </div>
      <div className="mt-6 flex items-center justify-between border-t border-slate-200 pt-4 dark:border-slate-800">
        <Button variant="danger" onClick={onDelete} disabled={!isAdmin} icon={<Trash2 className="h-4 w-4" />}>
          Delete source
        </Button>
        <div className="flex items-center gap-3">
          {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
          <Button loading={saving} onClick={() => void save()} disabled={!isAdmin} data-testid="source-settings-save">
            Save changes
          </Button>
        </div>
      </div>
    </Card>
  );
}
