import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { identitiesApi } from '../../api';
import { useAuth } from '../../auth/AuthContext';
import { CatalogRoleChip } from '../CatalogBadges';
import { Badge } from '../ui';
import type { BadgeTone } from '../ui';
import type { AccessRequest, RequestApproval, RequestEntitlement, RequestStatus } from '../../api/types';

export const REQUEST_STATUS_TONE: Record<RequestStatus, BadgeTone> = {
  pending: 'sky',
  pending_override: 'amber',
  approved: 'indigo',
  rejected: 'rose',
  cancelled: 'slate',
  fulfilled: 'emerald',
  scheduled: 'violet',
  expired: 'slate',
};

export const REQUEST_STATUS_LABEL: Record<RequestStatus, string> = {
  pending: 'Pending',
  pending_override: 'Waiting for override',
  approved: 'Approved',
  rejected: 'Rejected',
  cancelled: 'Cancelled',
  fulfilled: 'Fulfilled',
  scheduled: 'Scheduled',
  expired: 'Expired',
};

export function RequestStatusBadge({ status, testId }: { status: RequestStatus; testId?: string }) {
  return (
    <Badge tone={REQUEST_STATUS_TONE[status]} dot testId={testId}>
      {REQUEST_STATUS_LABEL[status]}
    </Badge>
  );
}

export const ROLE_LABEL: Record<string, string> = {
  manager: 'Manager',
  source_owner: 'Source owner',
  technician: 'Technician',
  administrator: 'Administrator',
  other: 'Other',
};

export function roleLabel(role: string): string {
  return ROLE_LABEL[role] ?? role.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
}

/** The storage reason ``self-approval: needs an override`` reads as a sentence in the UI. */
export function lockedNote(row: RequestApproval): string {
  const who = row.assignee_name ? `${row.assignee_name} is` : 'This person is';
  return row.skip_reason === 'self-approval: needs an override'
    ? `${who} the person this access is for, or asked for it — an administrator must approve an override before they can decide.`
    : (row.skip_reason ?? 'An administrator must approve an override before this can be decided.');
}

/** Display names resolved for identity ids on approval rows, so each id is fetched once. */
function useIdentityName(id: number | null | undefined): string | null {
  const { user } = useAuth();
  const reviewer = user?.role === 'reviewer';
  const [resolved, setResolved] = useState<{ id: number; name: string | null } | null>(null);
  useEffect(() => {
    if (id === null || id === undefined) return;
    let alive = true;
    identitiesApi
      .displayName(id, { reviewer })
      .then((name) => {
        if (alive) setResolved({ id, name });
      })
      .catch(() => {
        if (alive) setResolved({ id, name: null });
      });
    return () => {
      alive = false;
    };
  }, [id, reviewer]);
  // Never show the previous row's name while the next id is still loading.
  return resolved && resolved.id === id ? resolved.name : null;
}

/** "Alice Manager" for an identity id, falling back to "identity #12" while it loads or when unreadable. */
function IdentityName({ id }: { id: number | null | undefined }) {
  const name = useIdentityName(id);
  return <>{name ?? `identity #${id}`}</>;
}

/** "Alice Manager" for the login an approval row names as the actor; the login itself is the fallback. */
function LoginName({ login }: { login: string | null | undefined }) {
  const { user } = useAuth();
  // Only an administrator can map a login to its identity (`/api/users`); others see logins.
  const admin = user?.role === 'admin';
  const [resolved, setResolved] = useState<{ login: string | null | undefined; name: string | null } | null>(null);
  useEffect(() => {
    if (!login || !admin) return;
    let alive = true;
    identitiesApi
      .displayNameForLogin(login)
      .then((name) => {
        if (alive) setResolved({ login, name });
      })
      .catch(() => {
        if (alive) setResolved({ login, name: null });
      });
    return () => {
      alive = false;
    };
  }, [login, admin]);
  // Never show the previous row's name while the next login is still loading.
  return <>{admin && resolved && resolved.login === login ? resolved.name ?? login : login}</>;
}

/** Submitted → Approvals → Approved → Granted, with the current step highlighted. */
export function RequestStepBar({ request }: { request: AccessRequest }) {
  const terminal = request.status === 'rejected' || request.status === 'cancelled';
  const approved = Boolean(request.approved_at);
  const granted = request.status === 'fulfilled';
  const current = granted ? 3 : approved ? 2 : terminal ? 1 : 1;
  const second = request.status === 'rejected' ? 'Rejected' : request.status === 'cancelled' ? 'Cancelled' : 'Approvals';
  const steps = ['Submitted', second, 'Approved', 'Granted'];
  return (
    <ol className="flex flex-wrap items-center gap-2" data-testid="request-step-bar">
      {steps.map((label, index) => {
        const reached = index <= current && (index > 1 ? approved || granted : true);
        const active = index === current && !terminal;
        return (
          <li key={label} className="flex items-center gap-2">
            {index > 0 ? (
              <span className={`h-px w-6 ${index <= current && !terminal ? 'bg-indigo-400' : 'bg-slate-200 dark:bg-slate-700'}`} />
            ) : null}
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                active
                  ? 'bg-indigo-600 text-white'
                  : terminal && index === 1
                    ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/30'
                    : reached
                      ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                      : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
              }`}
            >
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export function EntitlementList({ entitlements }: { entitlements: RequestEntitlement[] }) {
  if (entitlements.length === 0) return <p className="text-sm text-slate-500 dark:text-slate-400">No entitlements.</p>;
  return (
    <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
      {entitlements.map((item) => (
        <li key={item.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm" data-testid="request-entitlement">
          <div className="min-w-0">
            <p className="truncate font-medium text-slate-800 dark:text-slate-200">{item.display_name ?? item.name}</p>
            {item.display_name && item.display_name !== item.name ? (
              <p className="truncate text-xs text-slate-500 dark:text-slate-400">{item.name}</p>
            ) : null}
          </div>
          <span className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
            <Badge tone="slate" className="capitalize">{item.entitlement_type.replace('_', ' ')}</Badge>
            {item.is_privileged && !item.catalog ? <Badge tone="rose">Privileged</Badge> : null}
            {item.catalog ? <CatalogRoleChip catalog={item.catalog} /> : null}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function PersonLink({ id, name, email }: { id: number | null; name: string | null; email: string | null }) {
  const label = name || (id ? `Identity #${id}` : 'Somebody');
  const content = (
    <>
      <span className="font-medium text-slate-800 dark:text-slate-200">{label}</span>
      {email ? <span className="block truncate text-xs text-slate-500 dark:text-slate-400">{email}</span> : null}
    </>
  );
  return id ? (
    <Link to={`/identities/${id}`} className="block min-w-0 hover:underline">
      {content}
    </Link>
  ) : (
    <span className="block min-w-0">{content}</span>
  );
}

export function ApprovalStatusBadge({ status }: { status: RequestApproval['status'] }) {
  const tone: BadgeTone =
    status === 'approved' ? 'emerald' : status === 'rejected' ? 'rose' : status === 'locked' ? 'amber' : status === 'skipped' ? 'slate' : 'sky';
  const label = status === 'locked' ? 'Locked' : status.charAt(0).toUpperCase() + status.slice(1);
  return (
    <Badge tone={tone} testId={`approval-status-${status}`}>
      {label}
    </Badge>
  );
}

export function ApprovalRows({
  approvals,
  footer,
}: {
  approvals: RequestApproval[];
  footer?: (row: RequestApproval) => ReactNode;
}) {
  return (
    <ul
      className="divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800"
      data-testid="request-approvals"
    >
      {approvals.map((row) => (
        <li key={row.id} className="px-3 py-2.5 text-sm" data-testid="request-approval-row" data-status={row.status}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <Badge tone="indigo">{roleLabel(row.role)}</Badge>
              <span className="min-w-0">
                {row.assignee_identity_id === null ? (
                  <span className="text-slate-700 dark:text-slate-300">Any administrator</span>
                ) : row.assignee_name ? (
                  <Link
                    to={`/identities/${row.assignee_identity_id}`}
                    className="font-medium text-slate-800 hover:underline dark:text-slate-200"
                  >
                    {row.assignee_name}
                  </Link>
                ) : (
                  <span className="text-slate-500">Unassigned</span>
                )}
              </span>
            </div>
            <span className="flex flex-wrap items-center gap-1.5">
              {row.reassigned ? (
                <Badge
                  tone="violet"
                  title={`Reassigned by ${row.reassigned_by ?? 'somebody'}${row.reassignment_reason ? `: ${row.reassignment_reason}` : ''}`}
                  testId="approval-reassigned"
                >
                  Reassigned
                </Badge>
              ) : null}
              {row.delegated_from_identity_id ? (
                <Badge
                  tone="violet"
                  title={`Acting as a delegate for ${row.delegated_from_name ?? `identity #${row.delegated_from_identity_id}`}`}
                  testId="approval-delegated"
                >
                  For {row.delegated_from_name ?? `#${row.delegated_from_identity_id}`}
                </Badge>
              ) : null}
              {row.override_id ? (
                <Badge tone="amber" title="Decided after an approved self-approval override" testId="approval-override-chip">
                  Override
                </Badge>
              ) : null}
              <ApprovalStatusBadge status={row.status} />
            </span>
          </div>
          {row.status === 'locked' ? (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="approval-locked-note">
              {lockedNote(row)}
            </p>
          ) : row.skip_reason ? (
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{row.skip_reason}</p>
          ) : null}
          {row.comment ? <p className="mt-1 text-xs italic text-slate-600 dark:text-slate-400">“{row.comment}”</p> : null}
          {row.decided_at ? (
            <p className="mt-1 text-xs text-slate-400">
              {row.status === 'approved' ? 'Approved' : row.status === 'rejected' ? 'Rejected' : 'Decided'} by{' '}
              <LoginName login={row.decided_by} /> on {new Date(row.decided_at).toLocaleString()}
            </p>
          ) : null}
          {row.reassigned && row.reassigned_at ? (
            <p className="mt-1 text-xs text-slate-400" data-testid="approval-reassigned-note">
              Reassigned by <LoginName login={row.reassigned_by} /> from <IdentityName id={row.reassigned_from_identity_id} /> on{' '}
              {new Date(row.reassigned_at).toLocaleString()}
              {row.reassignment_reason ? <> — “{row.reassignment_reason}”</> : null}
            </p>
          ) : null}
          {footer ? <div className="mt-2">{footer(row)}</div> : null}
        </li>
      ))}
    </ul>
  );
}

export function formatWhen(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : '—';
}

/** The access-window sentence for a card/drawer ("Starts …", "Expires …", "Expiring in N days"). */
export function deadlineText(request: {
  status: RequestStatus;
  starts_at: string | null;
  expires_at: string | null;
}): string | null {
  if (request.starts_at && !request.expires_at) {
    const start = new Date(request.starts_at).toLocaleString();
    return request.status === 'scheduled' || request.status === 'pending' || request.status === 'pending_override'
      ? `Starts ${start}`
      : `Started ${start}`;
  }
  if (request.expires_at) {
    if (request.status === 'expired') return `Expired ${new Date(request.expires_at).toLocaleString()}`;
    const days = Math.ceil((new Date(request.expires_at).getTime() - Date.now()) / 86_400_000);
    if (days > 0) {
      const label = days === 1 ? '1 day' : `${days} days`;
      return `Expires ${new Date(request.expires_at).toLocaleString()} · in ${label}`;
    }
    return `Expires ${new Date(request.expires_at).toLocaleString()}`;
  }
  return null;
}
