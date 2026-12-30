import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertTriangle, Lock } from 'lucide-react';
import { accessProfilesApi, identitiesApi, requestsApi, routingApi, sodApi } from '../../api';
import { ApiError } from '../../api/client';
import type { AccessProfile, Identity, PolicyConflict, RequestRouting, RoutingSettings } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { errorMessage, useAsync } from '../../hooks/useAsync';
import { Badge, Button, Field, Input, Modal, Textarea, useToast } from '../ui';
import { EntitlementList, roleLabel } from './parts';

export function RequestAccessModal({
  open,
  profile: initialProfile,
  onClose,
  onSubmitted,
}: {
  open: boolean;
  /** Pre-selected profile (the "Request" button on a row or in the drawer). */
  profile: AccessProfile | null;
  onClose: () => void;
  onSubmitted?: (requestId: number) => void;
}) {
  const { user } = useAuth();
  const { toast } = useToast();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [profileId, setProfileId] = useState<number | null>(null);
  const [forSomeoneElse, setForSomeoneElse] = useState(false);
  const [recipientQuery, setRecipientQuery] = useState('');
  const [recipient, setRecipient] = useState<Identity | null>(null);
  const [justification, setJustification] = useState('');
  const [note, setNote] = useState('');
  const [startsAt, setStartsAt] = useState('');
  const [expiresAt, setExpiresAt] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const profiles = useAsync(() => accessProfilesApi.list(), [open], { enabled: open });
  const settings = useAsync(() => routingApi.get(), [open], { enabled: open });
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), [open], { enabled: open && forSomeoneElse });

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setProfileId(initialProfile?.id ?? null);
    setForSomeoneElse(false);
    setRecipientQuery('');
    setRecipient(null);
    setJustification('');
    setNote('');
    setStartsAt('');
    setExpiresAt('');
    setError(null);
  }, [open, initialProfile]);

  const requestable = useMemo(() => (profiles.data ?? []).filter((row) => row.requestable !== false && row.is_active), [profiles.data]);
  const selected = requestable.find((row) => row.id === profileId) ?? null;
  const needle = query.trim().toLowerCase();
  const matches = (needle ? requestable.filter((row) => `${row.name} ${row.description ?? ''}`.toLowerCase().includes(needle)) : requestable)
    .slice(0, 8);

  const allowOnBehalf = (settings.data as RoutingSettings | null)?.allow_on_behalf ?? false;
  const requireJustification = (settings.data as RoutingSettings | null)?.require_justification ?? false;
  const privileged = Boolean(selected?.entitlements.some((item) => item.is_privileged) || (selected?.privileged_via_catalog?.length ?? 0) > 0);

  const recipientId = forSomeoneElse ? recipient?.id ?? null : user?.identity_id ?? null;
  const routing = useAsync(
    () => (profileId && recipientId ? requestsApi.routing(profileId, recipientId) : Promise.resolve(null)),
    [profileId, recipientId],
    { enabled: open && Boolean(profileId) && Boolean(recipientId) },
  );
  const route = routing.data as RequestRouting | null;

  // Phase I: a live conflict preview under the profile picker.
  const policyCheck = useAsync(
    () =>
      profileId && recipientId
        ? sodApi.check({ identity_id: recipientId, access_profile_id: profileId })
        : Promise.resolve(null),
    [profileId, recipientId],
    { enabled: open && Boolean(profileId) && Boolean(recipientId) },
  );
  const conflicts = (policyCheck.data as { warnings?: PolicyConflict[]; violations?: PolicyConflict[] } | null) ?? null;

  useEffect(() => {
    if (forSomeoneElse && !allowOnBehalf) setForSomeoneElse(false);
  }, [allowOnBehalf, forSomeoneElse]);

  const recipientNeedle = recipientQuery.trim().toLowerCase();
  const recipientMatches = (recipientNeedle
    ? (identities.data?.items ?? []).filter((identity) =>
        [identity.username, identity.display_name, identity.email].filter(Boolean).some((value) => value!.toLowerCase().includes(recipientNeedle)),
      )
    : (identities.data?.items ?? []).slice(0, 8)
  ).slice(0, 8);

  const justificationRequired = requireJustification || privileged;
  const windowInvalid = Boolean(startsAt && expiresAt && expiresAt <= startsAt);
  const canSubmit = Boolean(selected && recipientId && (!justificationRequired || justification.trim()) && !windowInvalid);

  async function submit() {
    if (!selected) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await requestsApi.create({
        access_profile_id: selected.id,
        identity_id: forSomeoneElse ? recipient?.id ?? null : null,
        justification: justification.trim() || null,
        comment: note.trim() || null,
        starts_at: startsAt ? new Date(startsAt).toISOString() : null,
        expires_at: expiresAt ? new Date(expiresAt).toISOString() : null,
      });
      toast(
        'success',
        'Access request submitted',
        created.status === 'pending_override'
          ? 'An administrator must approve a self-approval override.'
          : `${created.approvals.filter((row) => row.status === 'pending').length} approval${created.approvals.filter((row) => row.status === 'pending').length === 1 ? '' : 's'} pending.`,
      );
      onSubmitted?.(created.id);
      navigate(`/my-requests/${created.id}`);
    } catch (err) {
      if (err instanceof ApiError && err.body && typeof err.body === 'object' && 'violations' in err.body) {
        const names = (err.body as { violations: PolicyConflict[] }).violations
          .map((item) => item.policy_name)
          .join(', ');
        setError(`Blocked by separation-of-duties policy: ${names}`);
      } else {
        setError(errorMessage(err));
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal
      open={open}
      title="Request access"
      description="Pick an access profile. The approval route is resolved for the recipient before you submit."
      onClose={onClose}
      size="lg"
      footer={
        <>
          {error ? (
            <span role="alert" className="mr-auto text-sm text-rose-600 dark:text-rose-400" data-testid="request-error">
              {error}
            </span>
          ) : null}
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={submitting} disabled={!canSubmit} onClick={() => void submit()} data-testid="request-submit">
            Submit request
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <Field label="Access profile" hint="Only active, requestable profiles are listed.">
          <Input
            value={selected ? selected.name : query}
            onChange={(event) => {
              setQuery(event.target.value);
              setProfileId(null);
            }}
            placeholder="Search access profiles…"
            autoFocus
            data-testid="request-profile-input"
          />
          {!selected ? (
            <ul className="mt-2 max-h-56 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800" data-testid="request-profile-list">
              {matches.length === 0 ? (
                <li className="px-3 py-2 text-xs text-slate-500">No requestable profiles match.</li>
              ) : (
                matches.map((row) => (
                  <li key={row.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setProfileId(row.id);
                        setQuery('');
                      }}
                      className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
                      data-testid="request-profile-option"
                    >
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-slate-800 dark:text-slate-200">{row.name}</span>
                        <span className="block truncate text-xs text-slate-500">
                          {row.description ?? `Source #${row.source_id}`} · {row.entitlements.length} entitlement{row.entitlements.length === 1 ? '' : 's'}
                        </span>
                      </span>
                      <span className="flex shrink-0 items-center gap-1">
                        {row.entitlements.some((item) => item.is_privileged) ? <Badge tone="rose">Privileged</Badge> : null}
                        {row.requestable === false ? <Badge tone="slate">Not requestable</Badge> : null}
                      </span>
                    </button>
                  </li>
                ))
              )}
            </ul>
          ) : null}
        </Field>

        {selected ? (
          <div className="space-y-4 rounded-lg border border-slate-200 p-3 dark:border-slate-800" data-testid="request-selected-profile">
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-medium text-slate-900 dark:text-slate-100">{selected.name}</p>
              <Badge tone="slate">{selected.source_name ?? `Source #${selected.source_id}`}</Badge>
              <Badge tone="slate">{selected.entitlements.length} entitlement{selected.entitlements.length === 1 ? '' : 's'}</Badge>
              {privileged ? (
                <Badge
                  tone="rose"
                  title={(selected.privileged_via_catalog ?? []).map((role) => `${role.role_name} (${role.vendor ?? role.vendor_code})`).join(', ') || undefined}
                >
                  Privileged{(selected.privileged_via_catalog?.length ?? 0) > 0 ? ' · catalog' : ''}
                </Badge>
              ) : null}
              <button type="button" className="ml-auto text-xs text-indigo-600 hover:underline dark:text-indigo-400" onClick={() => setProfileId(null)}>
                Change
              </button>
            </div>
            <EntitlementList
              entitlements={selected.entitlements.map((item) => ({
                id: item.id,
                name: item.name,
                display_name: item.name,
                is_privileged: item.is_privileged,
                entitlement_type: item.entitlement_type,
              }))}
            />
            {conflicts && (conflicts.violations?.length || conflicts.warnings?.length) ? (
              <div className="space-y-1 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-300" data-testid="request-policy-conflicts">
                {(conflicts.violations ?? []).map((item) => (
                  <p key={item.policy_id} className="flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>Conflicts with policy “{item.policy_name}” ({item.enforcement}) — approvers will see this.</span>
                  </p>
                ))}
                {(conflicts.warnings ?? []).map((item) => (
                  <p key={item.policy_id} className="flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>Conflicts with policy “{item.policy_name}” (warn) — approvers will see this.</span>
                  </p>
                ))}
              </div>
            ) : null}
            <div className="text-sm">
              <p className="label mb-1">Who approves</p>
              {routing.loading ? (
                <p className="text-xs text-slate-500">Resolving the route…</p>
              ) : route ? (
                <div className="space-y-2" data-testid="request-routing-preview">
                  <p className="text-slate-700 dark:text-slate-300" data-testid="request-routing-sentence">
                    {route.sentence}
                  </p>
                  {route.steps.length > 0 ? (
                    <ul className="space-y-1" data-testid="request-routing-steps">
                      {route.steps.map((step, index) => (
                        <li key={`${step.role}-${index}`} className="flex flex-wrap items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
                          <span className="font-medium text-slate-700 dark:text-slate-300">{roleLabel(step.role)}</span>
                          <span>{step.assignee_name ?? (step.assignee_identity_id ? `Identity #${step.assignee_identity_id}` : 'Any administrator')}</span>
                          {step.delegated_from_identity_id ? (
                            <Badge tone="violet" testId="request-routing-delegated" title={`Acting for ${step.delegated_from_name ?? `identity #${step.delegated_from_identity_id}`}`}>
                              for {step.delegated_from_name ?? `#${step.delegated_from_identity_id}`}
                            </Badge>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {route.steps.some((step) => step.locked) ? (
                    <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-300" data-testid="request-routing-locked">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>You are an approver here — an administrator must approve a self-approval override.</span>
                    </p>
                  ) : null}
                  {route.skipped.length > 0 ? (
                    <ul className="text-xs text-slate-500 dark:text-slate-400">
                      {route.skipped.map((skipped) => (
                        <li key={skipped.role}>
                          {roleLabel(skipped.role)} skipped: {skipped.reason}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {route.admin_fallback ? (
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      <Lock className="mr-1 inline h-3 w-3" />
                      An administrator steps in where no assignee could be resolved.
                    </p>
                  ) : null}
                </div>
              ) : routing.error ? (
                <p className="text-xs text-rose-600 dark:text-rose-400">{routing.error}</p>
              ) : (
                <p className="text-xs text-slate-500">Pick a recipient to resolve the route.</p>
              )}
            </div>
          </div>
        ) : null}

        <div className="space-y-3">
          <p className="label mb-1">For</p>
          {allowOnBehalf ? (
            <div className="flex gap-2" role="group" aria-label="For">
              <button
                type="button"
                onClick={() => setForSomeoneElse(false)}
                className={`rounded-lg px-3 py-1.5 text-sm font-medium ring-1 ring-inset ${!forSomeoneElse ? 'bg-indigo-600 text-white ring-indigo-600' : 'bg-white text-slate-700 ring-slate-200 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-300 dark:ring-slate-700'}`}
                data-testid="request-for-me"
              >
                Me
              </button>
              <button
                type="button"
                onClick={() => setForSomeoneElse(true)}
                className={`rounded-lg px-3 py-1.5 text-sm font-medium ring-1 ring-inset ${forSomeoneElse ? 'bg-indigo-600 text-white ring-indigo-600' : 'bg-white text-slate-700 ring-slate-200 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-300 dark:ring-slate-700'}`}
                data-testid="request-for-someone"
              >
                Someone else
              </button>
            </div>
          ) : (
            <p className="text-sm text-slate-500 dark:text-slate-400" data-testid="request-for-me">
              Requesting for yourself. An administrator can enable “on behalf of” requests in the routing settings.
            </p>
          )}
          {forSomeoneElse && allowOnBehalf ? (
            <Field label="Recipient">
              <Input
                value={recipient ? recipient.display_name || recipient.username : recipientQuery}
                onChange={(event) => {
                  setRecipientQuery(event.target.value);
                  setRecipient(null);
                }}
                placeholder="Search by name, username or email…"
                data-testid="request-recipient-input"
              />
              {!recipient ? (
                <ul className="mt-2 max-h-48 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  {recipientMatches.length === 0 ? (
                    <li className="px-3 py-2 text-xs text-slate-500">No matching identities.</li>
                  ) : (
                    recipientMatches.map((identity) => (
                      <li key={identity.id}>
                        <button
                          type="button"
                          onClick={() => setRecipient(identity)}
                          className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
                        >
                          <span className="truncate">{identity.display_name || identity.username}</span>
                          <span className="ml-2 truncate text-xs text-slate-400">{identity.email}</span>
                        </button>
                      </li>
                    ))
                  )}
                </ul>
              ) : null}
            </Field>
          ) : null}
        </div>

        <Field
          label={`Justification${justificationRequired ? ' (required)' : ''}`}
          hint={privileged ? 'This profile holds a privileged entitlement.' : requireJustification ? 'Required by the routing settings.' : undefined}
        >
          <Textarea
            value={justification}
            onChange={(event) => setJustification(event.target.value)}
            placeholder="Why is this access needed?"
            rows={2}
            data-testid="request-justification"
          />
        </Field>
        <Field label="Note (optional)" hint="Visible to the approvers with the request.">
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="Anything the approvers should know" rows={2} data-testid="request-note" />
        </Field>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field
            label="Start (optional)"
            hint="When the access should become active. Leave blank to grant as soon as approved. Times are UTC."
          >
            <Input
              type="datetime-local"
              value={startsAt}
              onChange={(event) => setStartsAt(event.target.value)}
              data-testid="request-starts-at"
            />
          </Field>
          <Field
            label="Expiry (optional)"
            hint="When the access should be revoked automatically. Times are UTC."
          >
            <Input
              type="datetime-local"
              value={expiresAt}
              onChange={(event) => setExpiresAt(event.target.value)}
              aria-invalid={windowInvalid}
              data-testid="request-expires-at"
            />
          </Field>
        </div>
        {windowInvalid ? (
          <p role="alert" className="text-xs text-rose-600 dark:text-rose-400" data-testid="request-window-error">
            Expiry must be after the start time.
          </p>
        ) : null}
      </div>
    </Modal>
  );
}
