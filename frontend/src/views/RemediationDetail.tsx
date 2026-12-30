import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Copy, ShieldCheck, UserCog, XCircle } from 'lucide-react';
import { remediationApi, routingApi } from '../api';
import { ROLE_LABEL, identityLabel } from '../components/governance/RoutingCard';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { formatDateTime } from '../utils/format';
import {
  Badge,
  Button,
  Card,
  Field,
  Modal,
  PageSkeleton,
  Select,
  Textarea,
  statusLabel,
  statusTone,
  useToast,
} from '../components/ui';

/** Roles the router tried before the one that resolved, in order. */
function fallbackRoles(route: { roles_tried?: unknown }): string[] {
  const tried = Array.isArray(route.roles_tried) ? (route.roles_tried as string[]) : [];
  return tried.slice(0, -1);
}

export function RemediationDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { toast } = useToast();
  const { user } = useAuth();
  const taskId = Number(id);
  const { data: task, loading, error, reload } = useAsync(() => remediationApi.get(taskId), [taskId], { enabled: Number.isFinite(taskId) });
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [doneOpen, setDoneOpen] = useState(false);
  const [doneNote, setDoneNote] = useState('');
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelNote, setCancelNote] = useState('');
  const [reassignOpen, setReassignOpen] = useState(false);
  const [role, setRole] = useState('technician');
  const [otherIdentityId, setOtherIdentityId] = useState('');
  const [reassignReason, setReassignReason] = useState('');
  const identities = useAsync(() => routingApi.identities(), [], { enabled: reassignOpen });
  const [checked, setChecked] = useState<Record<number, boolean>>({});

  const isAdmin = user?.role === 'admin';
  const isAssignee = Boolean(user?.identity_id && task?.assignee_identity_id === user.identity_id);
  const canAct = isAdmin || isAssignee;
  const isGrant = task?.kind === 'grant';
  const grantItems = isGrant ? (task.entitlements ?? []) : [];
  const grantDone = grantItems.length > 0 && grantItems.every((item) => checked[Number(item.id)]);

  async function run(key: string, call: () => Promise<unknown>, message: string) {
    setBusy(key);
    setActionError(null);
    try {
      await call();
      toast('success', 'Done', message);
      await reload();
      return true;
    } catch (err) {
      setActionError(errorMessage(err));
      return false;
    } finally {
      setBusy(null);
    }
  }

  const markDone = async () => {
    if (!task) return;
    const ok = await run(
      'done',
      () => remediationApi.done(task.id, doneNote.trim()),
      isGrant ? 'The access is marked as granted.' : 'The task is marked as done.',
    );
    if (ok) {
      setDoneOpen(false);
      setDoneNote('');
    }
  };

  const cancelTask = async () => {
    if (!task) return;
    const ok = await run('cancel', () => remediationApi.cancel(task.id, cancelNote.trim()), 'The task is cancelled.');
    if (ok) {
      setCancelOpen(false);
      setCancelNote('');
    }
  };

  const reassign = async () => {
    if (!task) return;
    const payload =
      role === 'other'
        ? { target_role: 'other' as const, target_identity_id: Number(otherIdentityId), reason: reassignReason.trim() }
        : { target_role: role as 'manager' | 'source_owner' | 'technician', reason: reassignReason.trim() };
    const ok = await run('reassign', () => remediationApi.reassign(task.id, payload), 'The task is reassigned.');
    if (ok) {
      setReassignOpen(false);
      setReassignReason('');
    }
  };

  if (loading && !task) return <PageSkeleton />;
  if (error || !task) {
    return (
      <Card className="p-6 text-center">
        <p className="text-sm text-rose-600 dark:text-rose-400">{error ?? 'Task not found'}</p>
        <Button variant="secondary" className="mt-3" onClick={() => navigate('/remediation')}>
          Back to remediation
        </Button>
      </Card>
    );
  }

  const copy = async (value: string, label: string) => {
    await navigator.clipboard?.writeText(value);
    toast('success', 'Copied', `${label} copied to the clipboard.`);
  };

  return (
    <div className="space-y-5 animate-fade-in">
      <Button variant="ghost" icon={<ArrowLeft className="h-4 w-4" />} onClick={() => navigate(-1)}>
        Back
      </Button>

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">
            {isGrant ? 'Grant task' : 'Remediation task'} #{task.id}
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {task.identity_name || task.identity_username} · {task.entitlement_name}
          </p>
          {isGrant && task.access_request_id ? (
            <Link
              to={`/my-requests/${task.access_request_id}`}
              className="text-xs text-indigo-600 hover:underline dark:text-indigo-400"
              data-testid="task-request-link"
            >
              Access request #{task.access_request_id} →
            </Link>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={statusTone(task.status)} dot>
            {statusLabel(task.status)}
          </Badge>
          {task.verification !== 'pending' ? (
            <Badge tone={task.verification === 'still_present' ? 'amber' : 'emerald'}>{statusLabel(task.verification)}</Badge>
          ) : null}
        </div>
      </div>

      {actionError ? (
        <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300">
          {actionError}
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title={isGrant ? 'What to grant' : 'What to remove'}>
            <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">Identity</dt>
                <dd className="mt-1 font-medium text-slate-800 dark:text-slate-200">{task.identity_name || task.identity_username}</dd>
                {task.identity_email ? <dd className="text-xs text-slate-500 dark:text-slate-400">{task.identity_email}</dd> : null}
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">Entitlement</dt>
                <dd className="mt-1 font-medium text-slate-800 dark:text-slate-200">{task.entitlement_name}</dd>
                <dd className="text-xs text-slate-500 dark:text-slate-400">
                  {task.entitlement_type}
                  {task.source_name ? ` · ${task.source_name}` : ''}
                </dd>
              </div>
            </dl>
            {isGrant ? (
              <div className="mt-4" data-testid="grant-checklist">
                <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Checklist</p>
                <ul className="mt-2 space-y-1.5">
                  {grantItems.map((item) => {
                    const key = Number(item.id);
                    return (
                      <li key={key} className="flex items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                          checked={Boolean(checked[key])}
                          disabled={!canAct || task.status !== 'open'}
                          onChange={(event) => setChecked((previous) => ({ ...previous, [key]: event.target.checked }))}
                          data-testid="grant-check"
                        />
                        <span className="text-slate-800 dark:text-slate-200">{String(item.display_name ?? item.name)}</span>
                        {item.is_privileged ? <Badge tone="rose">Privileged</Badge> : null}
                        <span className="text-xs text-slate-400">{String(item.entitlement_type ?? '')}</span>
                      </li>
                    );
                  })}
                </ul>
                <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                  Tick every entitlement once it is in place on the account, then mark the task granted.
                </p>
              </div>
            ) : null}

            <div className="mt-4" data-testid="task-accounts">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Accounts</p>
              {task.accounts.length === 0 ? (
                <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">No account detail was captured for this task.</p>
              ) : (
                <ul className="mt-2 space-y-2">
                  {task.accounts.map((account) => {
                    // The name a technician recognises beats the connector's row id.
                    const label =
                      account.account_name ||
                      account.display_name ||
                      (account.attributes.display_name as string | undefined) ||
                      account.native_id;
                    const detail = [
                      label !== account.native_id ? `native ID ${account.native_id}` : null,
                      account.source_name ? `on ${account.source_name}` : null,
                    ].filter((part): part is string => part !== null);
                    return (
                      <li key={account.id} className="rounded-md border border-slate-200 px-3 py-2 text-sm dark:border-slate-800">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-slate-800 dark:text-slate-200" data-testid="task-account-label">
                            {label}
                          </span>
                          {account.email && account.email !== label ? (
                            <span className="text-xs text-slate-500 dark:text-slate-400">{account.email}</span>
                          ) : null}
                          <button
                            type="button"
                            onClick={() => void copy(account.native_id, 'Native ID')}
                            className="ml-auto text-xs text-indigo-600 hover:underline dark:text-indigo-400"
                          >
                            <Copy className="inline h-3 w-3" /> Copy native ID
                          </button>
                        </div>
                        {detail.length > 0 ? (
                          <p className="mt-0.5 font-mono text-xs text-slate-500 dark:text-slate-400">{detail.join(' · ')}</p>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </Card>

          <Card title="Why">
            <dl className="space-y-2 text-sm">
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">
                  {isGrant ? "Requester's justification" : "Reviewer's reason"}
                </dt>
                <dd className="mt-1 text-slate-700 dark:text-slate-300">{task.decided_comment || '—'}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">{isGrant ? 'Approved' : 'Decided by'}</dt>
                <dd className="mt-1 text-slate-700 dark:text-slate-300">
                  {task.decided_by || '—'}
                  {task.decided_at ? ` · ${formatDateTime(task.decided_at)}` : ''}
                </dd>
              </div>
              {task.campaign_id ? (
                <div>
                  <dt className="text-xs uppercase tracking-wider text-slate-400">Campaign</dt>
                  <dd className="mt-1">
                    <Link to={`/campaigns/${task.campaign_id}`} className="text-indigo-600 hover:underline dark:text-indigo-400">
                      {task.campaign_name || `Campaign #${task.campaign_id}`}
                    </Link>
                  </dd>
                </div>
              ) : null}
            </dl>
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Assignment">
            <dl className="space-y-2 text-sm">
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">Assignee</dt>
                <dd className="mt-1 font-medium text-slate-800 dark:text-slate-200">{task.assignee_name || 'Unassigned'}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wider text-slate-400">Route used</dt>
                <dd className="mt-1 text-slate-700 dark:text-slate-300">
                  {task.route_used?.role ? (
                    <>
                      {ROLE_LABEL[task.route_used.role as string] ?? task.route_used.role}
                      {fallbackRoles(task.route_used).length ? (
                        <span className="text-xs text-slate-400">
                          {' '}
                          (after {fallbackRoles(task.route_used)
                            .map((role) => ROLE_LABEL[role] ?? role)
                            .join(', ')}{' '}
                          had no assignee)
                        </span>
                      ) : null}
                    </>
                  ) : (
                    '—'
                  )}
                </dd>
              </div>
              {task.detected_at ? (
                <div>
                  <dt className="text-xs uppercase tracking-wider text-slate-400">Verified by sync</dt>
                  <dd className="mt-1 text-slate-700 dark:text-slate-300">{formatDateTime(task.detected_at)}</dd>
                </div>
              ) : null}
              {task.done_by ? (
                <div>
                  <dt className="text-xs uppercase tracking-wider text-slate-400">Marked done</dt>
                  <dd className="mt-1 text-slate-700 dark:text-slate-300">
                    {task.done_by}
                    {task.done_at ? ` · ${formatDateTime(task.done_at)}` : ''}
                  </dd>
                </div>
              ) : null}
              {task.cancelled_by ? (
                <div>
                  <dt className="text-xs uppercase tracking-wider text-slate-400">Cancelled</dt>
                  <dd className="mt-1 text-slate-700 dark:text-slate-300">
                    {task.cancelled_by}
                    {task.cancel_note ? ` — ${task.cancel_note}` : ''}
                  </dd>
                </div>
              ) : null}
            </dl>
          </Card>

          {task.status === 'open' ? (
            <Card title="Actions">
              {/* flex rather than space-y: inline buttons in a block each sit on their own line
                  box, and the strut's descent adds an uneven gap below every button. */}
              <div className="flex flex-col items-start gap-2">
                {canAct ? (
                  <Button
                    icon={<ShieldCheck className="h-4 w-4" />}
                    onClick={() => {
                      setDoneNote('');
                      setDoneOpen(true);
                    }}
                    disabled={isGrant && !grantDone}
                    data-testid="task-mark-done"
                  >
                    {isGrant ? 'Mark access granted' : 'Mark access removed'}
                  </Button>
                ) : null}
                <Button variant="secondary" icon={<UserCog className="h-4 w-4" />} onClick={() => setReassignOpen(true)} data-testid="task-reassign">
                  Reassign
                </Button>
                {isAdmin ? (
                  <Button variant="danger" icon={<XCircle className="h-4 w-4" />} onClick={() => setCancelOpen(true)} data-testid="task-cancel">
                    Cancel task
                  </Button>
                ) : null}
              </div>
            </Card>
          ) : null}
        </div>
      </div>

      <Modal
        open={doneOpen}
        onClose={() => setDoneOpen(false)}
        title={isGrant ? 'Mark access granted' : 'Mark access removed'}
        description={
          isGrant
            ? 'Confirm that every entitlement of the approved request is now in place on the account.'
            : 'Confirm that the entitlement no longer exists on the account.'
        }
        footer={
          <>
            <Button variant="ghost" onClick={() => setDoneOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => void markDone()} loading={busy === 'done'} disabled={!doneNote.trim()} data-testid="task-done-submit">
              {isGrant ? 'Mark granted' : 'Mark done'}
            </Button>
          </>
        }
      >
        <Field label="Note (required)" hint={isGrant ? 'What you granted, and where.' : 'What you removed, and where.'}>
          <Textarea value={doneNote} onChange={(event) => setDoneNote(event.target.value)} rows={3} autoFocus />
        </Field>
      </Modal>

      <Modal
        open={cancelOpen}
        onClose={() => setCancelOpen(false)}
        title="Cancel task"
        description="Use this when the removal is not needed (for example a duplicate)."
        footer={
          <>
            <Button variant="ghost" onClick={() => setCancelOpen(false)}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void cancelTask()} loading={busy === 'cancel'} disabled={!cancelNote.trim()} data-testid="task-cancel-submit">
              Cancel task
            </Button>
          </>
        }
      >
        <Field label="Note (required)">
          <Textarea value={cancelNote} onChange={(event) => setCancelNote(event.target.value)} rows={3} autoFocus />
        </Field>
      </Modal>

      <Modal
        open={reassignOpen}
        onClose={() => setReassignOpen(false)}
        title="Reassign task"
        description="The same roles and reason as review reassignment."
        footer={
          <>
            <Button variant="ghost" onClick={() => setReassignOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => void reassign()} loading={busy === 'reassign'} disabled={!reassignReason.trim() || (role === 'other' && !otherIdentityId)} data-testid="task-reassign-submit">
              Reassign
            </Button>
          </>
        }
      >
        <Field label="Reassign to">
          <Select value={role} onChange={(event) => setRole(event.target.value)} data-testid="task-reassign-role">
            {Object.entries(ROLE_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        {role === 'other' ? (
          <Field label="Identity ID" hint="The numeric id of the person who should receive the task.">
            <Select value={otherIdentityId} onChange={(event) => setOtherIdentityId(event.target.value)} data-testid="task-reassign-other">
              <option value="">Select…</option>
              {(identities.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {identityLabel(row)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        <Field label="Reason (required)">
          <Textarea value={reassignReason} onChange={(event) => setReassignReason(event.target.value)} rows={3} autoFocus />
        </Field>
      </Modal>
    </div>
  );
}
