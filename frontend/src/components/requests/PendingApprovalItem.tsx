import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Repeat, XCircle } from 'lucide-react';
import { identitiesApi, requestsApi, routingApi } from '../../api';
import type { Identity, PendingApprovalCard, ReassignTarget, RoutingSettings } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Button, Field, Input, Modal, Select, Textarea, useToast } from '../ui';
import { EntitlementList, RequestStatusBadge, formatWhen, roleLabel } from './parts';

const REASSIGN_TARGETS: { value: ReassignTarget; label: string }[] = [
  { value: 'manager', label: 'Manager' },
  { value: 'source_owner', label: 'Source owner' },
  { value: 'technician', label: 'Technician' },
  { value: 'other', label: 'Other (pick a person)' },
];

export function PendingApprovalItem({
  card,
  onDecided,
}: {
  card: PendingApprovalCard;
  onDecided: (requestId: number) => void;
}) {
  const { toast } = useToast();
  const [decision, setDecision] = useState<'approved' | 'rejected' | null>(null);
  const [comment, setComment] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reassignOpen, setReassignOpen] = useState(false);

  useEffect(() => {
    if (!decision) return;
    setComment('');
    setError(null);
  }, [decision]);

  async function decide() {
    if (!decision) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await requestsApi.decide(card.request_id, {
        approval_id: card.approval_id,
        decision,
        comment: comment.trim() || null,
      });
      toast(
        'success',
        decision === 'approved' ? 'Approved' : 'Rejected',
        decision === 'approved'
          ? updated.status === 'approved'
            ? 'Every approval is in — the grant task is open.'
            : 'Waiting for the other approvers.'
          : `Request #${card.request_id} is rejected.`,
      );
      setDecision(null);
      onDecided(card.request_id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="card p-5" data-testid="approval-card" data-request-id={card.request_id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-400">{roleLabel(card.role)}</p>
          <p className="mt-1 font-medium text-slate-900 dark:text-slate-100">
            {card.profile_name ?? `Profile #${card.profile_id}`}{' '}
            <span className="text-xs font-normal text-slate-500">· {card.source_name ?? `Source #${card.source_id}`}</span>
          </p>
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
            for <span className="font-medium text-slate-800 dark:text-slate-200">{card.identity_name ?? `Identity #${card.identity_id}`}</span>
            {card.identity_email ? <span className="text-xs text-slate-500"> · {card.identity_email}</span> : null}
            <span className="block text-xs text-slate-500">
              requested by {card.requested_by ?? 'somebody'}
              {card.on_behalf ? ' on their behalf' : ''} · {formatWhen(card.created_at)}
            </span>
          </p>
        </div>
        <RequestStatusBadge status={card.request_status} />
      </div>

      <div className="mt-3">
        <EntitlementList entitlements={card.entitlements} />
      </div>

      {card.justification ? (
        <p className="mt-3 whitespace-pre-wrap rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700 dark:bg-slate-800/60 dark:text-slate-300" data-testid="approval-justification">
          {card.justification}
        </p>
      ) : null}

      {card.policy_flags && card.policy_flags.length > 0 ? (
        <div className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:bg-rose-500/10 dark:text-rose-300" data-testid="approval-policy-banner">
          {card.policy_flags.map((flag) => (
            <p key={flag.policy_id}>
              Conflicts with policy “{flag.policy_name}” ({flag.enforcement}) — the decision stays allowed.
            </p>
          ))}
        </div>
      ) : null}

      {card.locked ? (
        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-500/10 dark:text-amber-300" data-testid="approval-locked-banner">
          {card.lock_reason === 'self-approval: needs an override'
            ? 'The approver here is the person this access is for, or asked for it — an administrator must approve an override before they can decide.'
            : `This approval is locked${card.lock_reason ? ` — ${card.lock_reason}` : ': the requester or recipient is the approver here'}. An administrator decides it under Overrides.`}
        </p>
      ) : (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
          <Link to={`/my-requests/${card.request_id}`} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
            View request #{card.request_id}
          </Link>
          <div className="flex gap-2">
            <Button variant="ghost" icon={<Repeat className="h-4 w-4" />} onClick={() => setReassignOpen(true)} data-testid={`reassign-open-${card.approval_id}`}>
              Reassign
            </Button>
            <Button variant="secondary" icon={<CheckCircle2 className="h-4 w-4" />} onClick={() => setDecision('approved')} data-testid={`approve-${card.approval_id}`}>
              Approve
            </Button>
            <Button variant="danger" icon={<XCircle className="h-4 w-4" />} onClick={() => setDecision('rejected')} data-testid={`reject-${card.approval_id}`}>
              Reject
            </Button>
          </div>
        </div>
      )}

      <Modal
        open={decision !== null}
        onClose={() => setDecision(null)}
        title={decision === 'approved' ? 'Approve request' : 'Reject request'}
        description={`${card.profile_name ?? `Profile #${card.profile_id}`} for ${card.identity_name ?? `Identity #${card.identity_id}`}`}
        footer={
          <>
            {error ? <span role="alert" className="mr-auto text-sm text-rose-600 dark:text-rose-400">{error}</span> : null}
            <Button variant="ghost" onClick={() => setDecision(null)}>
              Back
            </Button>
            <Button variant={decision === 'approved' ? 'primary' : 'danger'} loading={busy} onClick={() => void decide()} data-testid="approval-decide-submit">
              {decision === 'approved' ? 'Approve' : 'Reject'}
            </Button>
          </>
        }
      >
        <Field label={decision === 'rejected' ? 'Reason (required)' : 'Note (optional)'} hint={decision === 'rejected' ? 'Shown to the requester.' : 'Recorded with the decision.'}>
          <Textarea value={comment} onChange={(event) => setComment(event.target.value)} rows={3} placeholder={decision === 'rejected' ? 'Why is this access refused?' : 'Anything to add?'} autoFocus data-testid="approval-decide-comment" />
        </Field>
      </Modal>

      <ReassignModal
        open={reassignOpen}
        card={card}
        onClose={() => setReassignOpen(false)}
        onDone={() => {
          setReassignOpen(false);
          onDecided(card.request_id);
        }}
      />
    </li>
  );
}

function ReassignModal({
  open,
  card,
  onClose,
  onDone,
}: {
  open: boolean;
  card: PendingApprovalCard;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [target, setTarget] = useState<ReassignTarget>('manager');
  const [otherId, setOtherId] = useState<number | null>(null);
  const [query, setQuery] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [settings, setSettings] = useState<RoutingSettings | null>(null);
  const [identities, setIdentities] = useState<Identity[]>([]);

  useEffect(() => {
    if (!open) return;
    setTarget('manager');
    setOtherId(null);
    setQuery('');
    setReason('');
    setError(null);
    routingApi
      .get()
      .then(setSettings)
      .catch(() => setSettings(null));
    identitiesApi
      .list({ limit: 200 })
      .then((result) => setIdentities(result.items))
      .catch(() => setIdentities([]));
  }, [open]);

  const needle = query.trim().toLowerCase();
  const matches = (needle
    ? identities.filter((identity) =>
        [identity.username, identity.display_name, identity.email].filter(Boolean).some((value) => value!.toLowerCase().includes(needle)),
      )
    : identities.slice(0, 8)
  )
    .filter((identity) => identity.id !== card.identity_id)
    .slice(0, 8);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await requestsApi.reassign(card.request_id, {
        approval_id: card.approval_id,
        target_role: target,
        target_identity_id: target === 'other' ? otherId : null,
        reason: reason.trim(),
      });
      toast('success', 'Approval reassigned', `Request #${card.request_id} now waits for the new approver.`);
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const technicianId = settings?.default_technician_identity_id ?? null;
  const disabled = busy || !reason.trim() || (target === 'other' && otherId === null);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Reassign approval"
      description={`Request #${card.request_id} · ${roleLabel(card.role)}. The previous assignee is kept in the history.`}
      footer={
        <>
          {error ? <span role="alert" className="mr-auto text-sm text-rose-600 dark:text-rose-400">{error}</span> : null}
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={busy} disabled={disabled} onClick={() => void submit()} data-testid="reassign-submit">
            Reassign
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Assign to" hint={target === 'technician' && technicianId === null ? 'No default technician is configured; pick Other.' : undefined}>
          <Select value={target} onChange={(event) => setTarget(event.target.value as ReassignTarget)} data-testid="reassign-target">
            {REASSIGN_TARGETS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </Field>
        {target === 'other' ? (
          <Field label="Person">
            <Input value={otherId ? identities.find((identity) => identity.id === otherId)?.display_name ?? '' : query} onChange={(event) => { setQuery(event.target.value); setOtherId(null); }} placeholder="Search by name, username or email…" data-testid="reassign-other-input" />
            {!otherId ? (
              <ul className="mt-2 max-h-40 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800">
                {matches.length === 0 ? (
                  <li className="px-3 py-2 text-xs text-slate-500">No matching people (the recipient cannot approve).</li>
                ) : (
                  matches.map((identity) => (
                    <li key={identity.id}>
                      <button type="button" onClick={() => setOtherId(identity.id)} className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800">
                        <span>{identity.display_name || identity.username}</span>
                        <span className="ml-2 text-xs text-slate-400">{identity.email}</span>
                      </button>
                    </li>
                  ))
                )}
              </ul>
            ) : null}
          </Field>
        ) : null}
        <Field label="Reason (required)" hint="Shown on the approval row with the previous assignee.">
          <Textarea value={reason} onChange={(event) => setReason(event.target.value)} rows={2} placeholder="Why is this approval moving?" data-testid="reassign-reason" />
        </Field>
      </div>
    </Modal>
  );
}

