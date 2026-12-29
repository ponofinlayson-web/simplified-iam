import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ClipboardCheck,
  Database,
  BookOpen,
  Gauge,
  Hand,
  KeyRound,
  Layers,
  Link2,
  ListChecks,
  ShieldAlert,
  Users,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { dashboardApi } from '../api';
import type { Dashboard as DashboardData, SyncRun } from '../api/types';
import { useAsync } from '../hooks/useAsync';

import {
  Badge,
  Button,
  Card,
  EmptyState,
  PageSkeleton,
  ProgressBar,
  statusTone,
  Stat,
} from '../components/ui';

const TONES = ['#4f46e5', '#10b981', '#f59e0b', '#0ea5e9', '#8b5cf6'];

function shortDate(iso: string): string {
  const date = new Date(`${iso}T00:00:00`);
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function SyncChart({ data }: { data: DashboardData['sync_activity'] }) {
  return (
    <div className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
          <defs>
            <linearGradient id="runsFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#4f46e5" stopOpacity={0.25} />
              <stop offset="95%" stopColor="#4f46e5" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="rgb(148 163 184 / 0.25)" vertical={false} />
          <XAxis dataKey="date" tickFormatter={shortDate} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} interval={4} />
          <YAxis allowDecimals={false} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
          <Tooltip
            labelFormatter={(label) => shortDate(String(label))}
            contentStyle={{ borderRadius: 10, borderColor: 'rgb(148 163 184 / 0.4)', fontSize: 12 }}
          />
          <Area type="monotone" dataKey="runs" name="Runs" stroke="#4f46e5" strokeWidth={2} fill="url(#runsFill)" />
          <Area type="monotone" dataKey="failed" name="Failed" stroke="#f43f5e" strokeWidth={2} fill="transparent" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

function TopEntitlementsChart({ data }: { data: DashboardData['top_entitlements'] }) {
    return (
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} layout="vertical" margin={{ top: 0, right: 16, left: 8, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="rgb(148 163 184 / 0.25)" horizontal={false} />
            <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
            <YAxis type="category" dataKey="name" width={140} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
            <Tooltip contentStyle={{ borderRadius: 10, borderColor: 'rgb(148 163 184 / 0.4)', fontSize: 12 }} />
            <Bar dataKey="holders" name="Holders" radius={[0, 6, 6, 0]}>
              {data.map((entry, index) => (
                <Cell key={entry.id} fill={entry.privileged ? '#f43f5e' : TONES[index % TONES.length]} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    );
}

export function Dashboard() {
  // The endpoint is admin/auditor only (SPEC roles table) and the router sends a reviewer to
  // /reviews before this view mounts. Whatever fails here has to say so: a skeleton that never
  // ends reads as a hang, which is what a refused request looked like before 0.9.1.
  const { data, loading, error, reload } = useAsync(() => dashboardApi.get(), []);
  if (loading && !data) return <PageSkeleton />;
  if (error) {
    return (
      <EmptyState
        icon={<AlertTriangle className="h-5 w-5" />}
        title="The dashboard could not be loaded"
        description={error}
        action={
          <Button variant="secondary" onClick={() => void reload()}>
            Try again
          </Button>
        }
      />
    );
  }
  if (!data) {
    return (
      <EmptyState
        title="Nothing to show yet"
        description="The dashboard payload was empty. Run a sync and reload."
      />
    );
  }
  const health = data.campaign_health;
  const upcoming = data.upcoming_campaigns ?? [];
  const upcomingReviews = data.upcoming_reviews ?? [];
  const topProfiles = data.top_access_profiles ?? [];

  const kpi = (key: string, fallback: number) => data.kpis?.[key]?.value ?? fallback;
  const uncorrelatedCount = Number(
    (data.uncorrelated as { count?: number; total?: number } | undefined)?.count ??
      (data.uncorrelated as { total?: number } | undefined)?.total ??
      0,
  );

  return (
    <div className="space-y-6 animate-fade-in">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <Stat label="Identities" value={kpi('identities', 0)} icon={<Users className="h-5 w-5" />} hint="Correlated people" />
        <Stat label="Sources" value={kpi('sources', 0)} icon={<Database className="h-5 w-5" />} tone="sky" hint={`${Object.keys(data.sources_by_type ?? {}).length} type(s)`} />
        <Stat label="Accounts" value={kpi('accounts', 0)} icon={<Activity className="h-5 w-5" />} tone="violet" hint="Aggregated across sources" />
        <Stat
          label="Entitlements"
          value={kpi('entitlements', 0)}
          icon={<KeyRound className="h-5 w-5" />}
          tone="amber"
          hint={`${kpi('privileged', 0)} privileged${(data.privileged_by_vendor?.length ?? 0) > 0 ? ` · ${data.privileged_by_vendor?.reduce((sum, item) => sum + item.privileged_count, 0) ?? 0} via catalog` : ''}`}
        />
        <Stat label="Uncorrelated" value={uncorrelatedCount || kpi('uncorrelated', 0)} icon={<Link2 className="h-5 w-5" />} tone={uncorrelatedCount > 0 ? 'rose' : 'emerald'} hint="Accounts without an identity" />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Link to="/requests" className="rounded-xl transition hover:opacity-95" data-testid="kpi-open-requests">
          <Stat
            label="Open requests"
            value={kpi('open_requests', 0)}
            icon={<Hand className="h-5 w-5" />}
            tone="indigo"
            hint={data.kpis?.open_requests?.hint ?? 'access requests in flight'}
          />
        </Link>
        <Link to="/requests?status=approved" className="rounded-xl transition hover:opacity-95" data-testid="kpi-awaiting-grant">
          <Stat
            label="Awaiting grant"
            value={kpi('awaiting_fulfilment', 0)}
            icon={<KeyRound className="h-5 w-5" />}
            tone="sky"
            hint={data.kpis?.awaiting_fulfilment?.hint ?? 'approved, grant task open'}
          />
        </Link>
        <Link to="/remediation" className="rounded-xl transition hover:opacity-95" data-testid="kpi-open-remediation">
          <Stat
            label="Open remediation"
            value={kpi('open_remediation', 0)}
            icon={<ListChecks className="h-5 w-5" />}
            tone="amber"
            hint={data.kpis?.open_remediation?.hint ?? 'tasks for technicians'}
          />
        </Link>
        <Link to="/campaigns" className="rounded-xl transition hover:opacity-95" data-testid="kpi-campaigns-due">
          <Stat
            label="Campaigns due"
            value={kpi('campaigns_due', 0)}
            icon={<ClipboardCheck className="h-5 w-5" />}
            tone="violet"
            hint={data.kpis?.campaigns_due?.hint ?? `${health.active} active`}
          />
        </Link>
        <Link to="/violations" className="rounded-xl transition hover:opacity-95" data-testid="kpi-policy-violations">
          <Stat
            label="Policy violations"
            value={kpi('policy_violations', 0)}
            icon={<ShieldAlert className="h-5 w-5" />}
            tone={Number(data.policy_violations?.high ?? 0) > 0 ? 'rose' : 'indigo'}
            hint={data.kpis?.policy_violations?.hint ?? 'open separation-of-duties conflicts'}
          />
        </Link>
        <Link to="/risk" className="rounded-xl transition hover:opacity-95" data-testid="kpi-high-risk">
          <Stat
            label="High-risk identities"
            value={kpi('high_risk', 0)}
            icon={<Gauge className="h-5 w-5" />}
            tone={Number(data.risk?.high ?? 0) > 0 ? 'rose' : 'indigo'}
            hint={data.kpis?.high_risk?.hint ?? 'scored by the risk engine'}
          />
        </Link>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card
          title="Campaign health"
          description="Open certification campaigns"
          className="xl:col-span-2"
        >
          {health.active + health.draft + health.completed === 0 ? (
            <EmptyState
              icon={<ClipboardCheck className="h-5 w-5" />}
              title="No campaigns yet"
              description="Create a certification campaign to have reviewers approve or revoke access."
              action={
                <Link to="/campaigns" className="link text-sm">
                  Open campaigns →
                </Link>
              }
            />
          ) : (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div>
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">Active</p>
                <p className="mt-1 text-2xl font-semibold text-slate-900 dark:text-slate-50">{health.active}</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">{health.draft} draft</p>
              </div>
              <div>
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">Pending items</p>
                <p className="mt-1 text-2xl font-semibold text-slate-900 dark:text-slate-50">{health.items_pending}</p>
                {health.overdue > 0 ? (
                  <Badge tone="rose">{health.overdue} overdue</Badge>
                ) : health.due_soon > 0 ? (
                  <Badge tone="amber">{health.due_soon} due soon</Badge>
                ) : (
                  <p className="text-xs text-slate-500 dark:text-slate-400">Nothing overdue</p>
                )}
              </div>
              <div className="col-span-2">
                <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                  <span className="uppercase tracking-wide">Completion</span>
                  <span>{health.completion_percent}%</span>
                </div>
                <ProgressBar percent={health.completion_percent} className="mt-2" />
              </div>
            </div>
          )}
        </Card>

        <Card title="Top access profiles" description="By holder count">
          {topProfiles.length > 0 ? (
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {topProfiles.slice(0, 5).map((profile) => (
                <li key={profile.id} className="flex items-center justify-between gap-3 py-2">
                  <div className="min-w-0">
                    <Link to="/access-profiles" className="truncate text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400">
                      {profile.name}
                    </Link>
                    <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                      {profile.source} · {profile.entitlements} entitlement{profile.entitlements === 1 ? '' : 's'}
                    </p>
                  </div>
                  <Badge tone="slate">{profile.holders}</Badge>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              icon={<Layers className="h-5 w-5" />}
              title="No access profiles"
              description="Bundle entitlements into a profile, then assign it to identities."
            />
          )}
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-4">
        <Card title="Sync activity" description="Runs over the last 30 days" className="xl:col-span-2">
          {data.sync_activity.some((point) => point.runs > 0) ? (
            <SyncChart data={data.sync_activity} />
          ) : (
            <EmptyState
              icon={<Activity className="h-5 w-5" />}
              title="No sync activity yet"
              description="Upload a file to a source or trigger a sync to see activity here."
            />
          )}
        </Card>
        <Card title="Top entitlements" description="By holder count">
          {data.top_entitlements.length > 0 ? (
            <TopEntitlementsChart data={data.top_entitlements} />
          ) : (
            <EmptyState
              icon={<KeyRound className="h-5 w-5" />}
              title="No entitlement data"
              description="Entitlements appear once a source has aggregated accounts with groups or roles."
            />
          )}
        </Card>
        <Card
          title="Privileged by vendor"
          description="Catalog roles driving the privileged flag"
          actions={
            <Link to="/catalog" className="link text-sm">
              Catalog →
            </Link>
          }
        >
          {(data.privileged_by_vendor?.length ?? 0) > 0 ? (
            <ul className="space-y-2">
              {data.privileged_by_vendor?.map((item) => (
                <li key={item.vendor_code} className="flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-slate-800 dark:text-slate-100">
                      {item.vendor}
                      <span className="font-normal text-slate-500 dark:text-slate-400"> · {item.product}</span>
                    </p>
                    <Link to={`/entitlements?vendor_role=${item.vendor_code}`} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
                      View entitlements
                    </Link>
                  </div>
                  <Badge tone="rose">{item.privileged_count}</Badge>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              icon={<BookOpen className="h-5 w-5" />}
              title="Nothing linked yet"
              description="Sync a source to link its entitlements to catalog roles; privileged ones show up here."
            />
          )}
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card
          title="Latest sync runs"
          className="xl:col-span-2"
          actions={
            <Link to="/syncs" className="link text-sm">
              View all
            </Link>
          }
        >
          {data.latest_runs.length > 0 ? (
            <div className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800">
              <table className="table-base">
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Status</th>
                    <th>Trigger</th>
                    <th>Seen</th>
                    <th>Created</th>
                    <th>Linked</th>
                  </tr>
                </thead>
                <tbody>
                  {data.latest_runs.map((run: SyncRun) => (
                    <tr key={run.id}>
                      <td className="font-mono text-xs text-slate-500">#{run.id}</td>
                      <td>
                        <Badge tone={statusTone(run.status)} dot>
                          {run.status}
                        </Badge>
                      </td>
                      <td className="capitalize">{run.trigger}</td>
                      <td>{run.stats?.accounts_seen ?? 0}</td>
                      <td>{run.stats?.identities_created ?? 0}</td>
                      <td>{run.stats?.accounts_linked ?? 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              icon={<Activity className="h-5 w-5" />}
              title="No sync runs yet"
              description="Create a source and upload a file to kick off the first aggregation."
              action={
                <Link to="/sources/new" className="btn-primary">
                  New source
                </Link>
              }
            />
          )}
        </Card>

        <div className="space-y-6">
          <Card title="Upcoming due" description="Campaigns closest to their due date">
            {upcoming.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {upcoming.map((campaign) => (
                  <li key={campaign.id} className="flex items-center justify-between gap-3 py-2.5">
                    <div className="min-w-0">
                      <Link
                        to={`/campaigns/${campaign.id}`}
                        className="block truncate text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                      >
                        {campaign.name}
                      </Link>
                      <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                        {campaign.pending} pending · {campaign.completion_percent}%
                      </p>
                    </div>
                    <Badge tone={campaign.status === 'active' && campaign.due_at && new Date(campaign.due_at).getTime() < Date.now() ? 'rose' : 'slate'}>
                      {campaign.due_at ? new Date(campaign.due_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : 'No due date'}
                    </Badge>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500 dark:text-slate-400">No open campaigns.</p>
            )}
          </Card>

          <Card title="Upcoming reviews" description="Campaign templates due in the next 14 days">
            {upcomingReviews.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {upcomingReviews.map((review) => (
                  <li key={review.id} className="flex items-center justify-between gap-3 py-2.5">
                    <div className="min-w-0">
                      <Link
                        to="/campaign-templates"
                        className="block truncate text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                      >
                        {review.name}
                      </Link>
                      <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                        {review.reviewer_mode === 'manager' ? 'Manager review' : 'Fixed reviewer'}
                      </p>
                    </div>
                    <Badge tone="slate">
                      {review.next_run_at
                        ? new Date(review.next_run_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
                        : '—'}
                    </Badge>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500 dark:text-slate-400">No upcoming template runs.</p>
            )}
          </Card>

          <Card>
            <div className="flex items-start gap-3">
              <div className="rounded-xl bg-amber-50 p-2.5 text-amber-600 dark:bg-amber-500/10 dark:text-amber-400">
                {uncorrelatedCount > 0 ? <ShieldAlert className="h-5 w-5" /> : <AlertTriangle className="h-5 w-5" />}
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {uncorrelatedCount > 0
                    ? `${uncorrelatedCount} account${uncorrelatedCount === 1 ? '' : 's'} need linking`
                    : 'All accounts correlated'}
                </p>
                <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                  {uncorrelatedCount > 0
                    ? 'These accounts have no identity yet. Review and link them from the worklist.'
                    : 'Every aggregated account is linked to an identity.'}
                </p>
                <Link to="/uncorrelated" className="link mt-3 inline-block text-sm">
                  Open worklist →
                </Link>
              </div>
            </div>
          </Card>

          <Card title="Recent audit">
            {data.recent_audit.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {data.recent_audit.slice(0, 6).map((entry) => (
                  <li key={entry.id} className="flex items-center justify-between gap-3 py-2.5">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-slate-800 dark:text-slate-200">{entry.action}</p>
                      <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                        {entry.actor} · {entry.entity_type}#{entry.entity_id}
                      </p>
                    </div>
                    <span className="shrink-0 text-xs text-slate-400">
                      {entry.created_at ? new Date(entry.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500 dark:text-slate-400">No audit entries yet.</p>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
