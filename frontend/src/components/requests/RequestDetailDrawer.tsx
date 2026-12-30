import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Clock, KeyRound, Send } from 'lucide-react';
import { identitiesApi, requestsApi } from '../../api';
import type { AccessRequest } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Drawer, Field, Textarea, useToast } from '../ui';
import { ApprovalRows, EntitlementList, PersonLink, RequestStatusBadge, RequestStepBar, deadlineText, formatWhen, roleLabel } from './parts';

function FulfilmentBox({ request }: { request: AccessRequest }) {
  const task = request.fulfilment_task;
  if (request.status === 'rejected' || request.status === 'cancelled') return null;
  if (!task) {
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        Once every approval is in, a grant task is opened for the technician or an administrator.
      </p>
    );
  }
  const checklist = request.fulfilment_checklist;
  const assignee = task.assignee_name ?? (task.assignee_identity_id ? `Identity #${task.assignee_identity_id}` : 'an administrator');
  return (
    <div className="space-y-2" data-testid="fulfilment-box">
      {task.status === 'done' || task.status === 'detected' ? (
        <p className="text-sm text-emerald-700 dark:text-emerald-400" data-testid="fulfilment-granted">
          {task.status === 'detected'
            ? `Verified by the ${task.source_name ?? 'source'} sync on ${formatWhen(task.detected_at)}.`
            : `Granted by ${task.done_by ?? 'the technician'} on ${formatWhen(task.done_at)}.`}
        </p>
      ) : task.status === 'cancelled' ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">The grant task was cancelled by {task.cancelled_by}.</p>
      ) : (
        <p className="text-sm text-slate-700 dark:text-slate-300" data-testid="fulfilment-pending">
          <Link to={`/remediation/${task.id}`} className="font-medium text-indigo-600 hover:underline dark:text-indigo-400">
            {assignee} will grant this
          </Link>{' '}
          — reminder every 2 days until the task is done.
        </p>
      )}
      {checklist.length > 0 ? (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 text-sm dark:divide-slate-800 dark:border-slate-800">
          {checklist.map((item) => (
            <li key={item.id} className="flex items-center justify-between px-3 py-1.5">
              <span className="text-slate-800 dark:text-slate-200">{item.display_name ?? item.name}</span>
              <Badge tone={item.held ? 'emerald' : 'slate'} testId={item.held ? 'checklist-held' : 'checklist-missing'}>
                {item.held ? 'Held' : 'To grant'}
              </Badge>
            </li>
          ))}
        </ul>
      ) : null}
      <Link to={`/remediation/${task.id}`} className="inline-flex items-center gap-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400">
        <KeyRound className="h-3 w-3" /> Open grant task #{task.id}
      </Link>
    </div>
  );
}

export function RequestDetailDrawer({
  requestId,
  onClose,
  onChanged,
}: {
  requestId: number | null;
  onClose: () => void;
  onChanged?: () => void;
}) {
  const { user } = useAuth();
  const { toast } = useToast();
  const [request, setRequest] = useState<AccessRequest | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelNote, setCancelNote] = useState('');
  const [requesterName, setRequesterName] = useState<string | null>(null);

  useEffect(() => {
    if (requestId === null) return;
    setLoading(true);
    setError(null);
    requestsApi
      .get(requestId)
      .then(setRequest)
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, [requestId]);

  // The API names the requester by login; the drawer leads with the identity's display
  // name (like the "For" box) and keeps the login as secondary text.
  const requesterIdentityId = request?.requested_by_identity_id ?? null;
  const reviewer = user?.role === 'reviewer';
  useEffect(() => {
    if (requesterIdentityId === null) {
      setRequesterName(null);
      return;
    }
    let alive = true;
    identitiesApi
      .displayName(requesterIdentityId, { reviewer })
      .then((name) => {
        if (alive) setRequesterName(name);
      })
      .catch(() => {
        if (alive) setRequesterName(null);
      });
    return () => {
      alive = false;
    };
  }, [requesterIdentityId, reviewer]);

  async function addComment() {
    if (!request || !comment.trim()) return;
    setBusy('comment');
    try {
      setRequest(await requestsApi.comment(request.id, comment.trim()));
      setComment('');
      onChanged?.();
    } catch (err) {
      toast('error', 'Could not add comment', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function cancel() {
    if (!request) return;
    setBusy('cancel');
    try {
      setRequest(await requestsApi.cancel(request.id, cancelNote.trim() || null));
      setCancelOpen(false);
      setCancelNote('');
      toast('success', 'Request cancelled', 'The approvers have been notified.');
      onChanged?.();
    } catch (err) {
      toast('error', 'Could not cancel', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const isAdmin = user?.role === 'admin';
  const isRequester = request ? request.requested_by_user_id === user?.id : false;
  const isRecipient = request ? request.identity_id === user?.identity_id : false;
  const canCancel = Boolean(request) && (isAdmin || isRequester || isRecipient) && ['pending', 'pending_override', 'approved'].includes(request!.status);
  const open = requestId !== null;

  return (
    <Drawer open={open} onClose={onClose} title={request ? `Request #${request.id}` : 'Access request'} subtitle={request?.access_profile?.name} width="max-w-3xl">
      {error ? (
        <p className="text-sm text-rose-600 dark:text-rose-400" role="alert">{error}</p>
      ) : loading && !request ? (
        <div className="space-y-3">
          <div className="h-6 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
          <div className="h-24 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
          <div className="h-40 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
        </div>
      ) : request ? (
        <div className="space-y-6" data-testid="request-detail">
          <div className="flex flex-wrap items-center gap-2">
            <RequestStatusBadge status={request.status} testId="request-detail-status" />
            <Badge tone="slate">#{request.id}</Badge>
            <span className="text-xs text-slate-500 dark:text-slate-400">Submitted {formatWhen(request.created_at)}</span>
            {canCancel ? (
              <Button variant="secondary" className="ml-auto" onClick={() => setCancelOpen(true)} data-testid="request-cancel-open">
                Cancel request
              </Button>
            ) : null}
          </div>
          <RequestStepBar request={request} />
          {deadlineText(request) ? (
            <p className="text-sm text-slate-600 dark:text-slate-400" data-testid="request-deadline">
              <Clock className="mr-1 inline h-3.5 w-3.5" />
              {deadlineText(request)}
            </p>
          ) : null}

          <section className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-400">For</p>
              <PersonLink id={request.identity?.id ?? null} name={request.identity?.display_name ?? null} email={request.identity?.email ?? null} />
            </div>
            <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Requested by</p>
              <p className="text-sm text-slate-800 dark:text-slate-200" data-testid="request-requested-by">
                {requesterName ?? request.requested_by ?? `User #${request.requested_by_user_id}`}
              </p>
              {requesterName && request.requested_by ? (
                <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="request-requested-by-login">
                  {request.requested_by}
                </p>
              ) : null}
              {request.on_behalf ? (
                <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="request-on-behalf">
                  on behalf of {request.identity?.display_name ?? request.identity?.username ?? `identity #${request.identity_id}`}
                </p>
              ) : null}
              {request.requested_by_identity_id ? (
                <Link to={`/identities/${request.requested_by_identity_id}`} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
                  View identity
                </Link>
              ) : null}
            </div>
          </section>

          {request.justification ? (
            <section>
              <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Justification</h3>
              <p className="mt-1 whitespace-pre-wrap rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700 dark:bg-slate-800/60 dark:text-slate-300" data-testid="request-justification-text">
                {request.justification}
              </p>
            </section>
          ) : null}

          <section>
            <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">
              {request.access_profile?.name}{' '}
              <span className="text-xs font-normal text-slate-500">
                · {request.source_name ?? `Source #${request.source_id}`}
              </span>
            </h3>
            <div className="mt-2">
              <EntitlementList entitlements={request.access_profile?.entitlements ?? []} />
            </div>
          </section>

          <section>
            <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Approvals</h3>
            <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">
              Every role of the route decides in parallel.{' '}
              {request.approvals.filter((row) => row.status === 'pending' || row.status === 'locked').length} still open.
            </p>
            <ApprovalRows approvals={request.approvals} />
          </section>

          {request.overrides.length > 0 ? (
            <section>
              <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Self-approval overrides</h3>
              <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                {request.overrides.map((override) => {
                  const row = request.approvals.find((approval) => approval.id === override.reference_id);
                  const who = override.requested_for_name ?? 'This person';
                  const tone = override.status === 'pending' ? 'amber' : override.status === 'approved' ? 'emerald' : 'rose';
                  return (
                    <li key={override.id} className="px-3 py-2.5 text-sm" data-testid="request-override-row" data-status={override.status}>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="min-w-0 text-slate-700 dark:text-slate-300">
                          <span className="font-medium text-slate-800 dark:text-slate-200">{who}</span>
                          {row ? <> as {roleLabel(row.role).toLowerCase()}</> : null} may not approve their own access.
                          {override.status === 'pending' ? ' An administrator must approve this override first.' : null}
                        </p>
                        <Badge tone={tone} testId={`request-override-${override.status}`}>
                          {override.status === 'pending' ? 'Waiting' : override.status === 'approved' ? 'Approved' : override.status === 'rejected' ? 'Rejected' : override.status}
                        </Badge>
                      </div>
                      {override.reason && override.reason !== who ? (
                        <p className="mt-1 whitespace-pre-wrap text-xs text-slate-600 dark:text-slate-400" data-testid="request-override-reason">
                          “{override.reason}”
                        </p>
                      ) : null}
                      {override.decided_by ? (
                        <p className="mt-1 text-xs text-slate-400" data-testid="request-override-decision">
                          {override.status === 'approved' ? 'Approved' : 'Rejected'} by {override.decided_by}
                          {override.decided_at ? ` on ${formatWhen(override.decided_at)}` : ''}
                          {override.decision_note ? ` — “${override.decision_note}”` : ''}
                        </p>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </section>
          ) : null}

          <section>
            <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Fulfilment</h3>
            <div className="mt-2">
              <FulfilmentBox request={request} />
            </div>
          </section>

          <section>
            <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Comments</h3>
            {request.comments.length === 0 ? (
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">No comments yet.</p>
            ) : (
              <ul className="mt-2 space-y-2" data-testid="request-comments">
                {request.comments.map((row) => (
                  <li key={row.id} className="rounded-lg bg-slate-50 px-3 py-2 text-sm dark:bg-slate-800/60">
                    <p className="whitespace-pre-wrap text-slate-700 dark:text-slate-300">{row.body}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      {row.author} · {formatWhen(row.created_at)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            <div className="mt-3 flex items-start gap-2">
              <Field className="flex-1" label="Add a comment">
                <Textarea
                  value={comment}
                  onChange={(event) => setComment(event.target.value)}
                  rows={2}
                  placeholder="Ask a question or add context for the approvers…"
                  data-testid="request-comment-input"
                />
              </Field>
              <Button className="mt-6" icon={<Send className="h-4 w-4" />} loading={busy === 'comment'} disabled={!comment.trim()} onClick={() => void addComment()} data-testid="request-comment-send">
                Send
              </Button>
            </div>
          </section>
        </div>
      ) : null}

      {cancelOpen ? (
        <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/40 p-4 backdrop-blur-sm">
          <div role="dialog" aria-modal="true" aria-label="Cancel request" className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-5 shadow-pop dark:border-slate-800 dark:bg-slate-900">
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">Cancel request #{request?.id}?</h3>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Open approvals and overrides are closed. This cannot be undone.</p>
            <Field className="mt-3" label="Note (optional)">
              <Textarea value={cancelNote} onChange={(event) => setCancelNote(event.target.value)} rows={2} placeholder="Why is the request withdrawn?" autoFocus />
            </Field>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setCancelOpen(false)}>
                Keep request
              </Button>
              <Button variant="danger" loading={busy === 'cancel'} onClick={() => void cancel()} data-testid="request-cancel-confirm">
                Cancel request
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </Drawer>
  );
}
