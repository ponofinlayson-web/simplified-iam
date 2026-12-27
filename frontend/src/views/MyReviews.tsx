import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Lock, UserCog, XCircle } from 'lucide-react';
import { ApiError } from '../api/client';
import { overridesApi, reviewsApi } from '../api';
import type { CampaignItem, ReviewQueueEntry } from '../api/types';
import { errorMessage } from '../hooks/useAsync';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Modal,
  PageSkeleton,
  Textarea,
  useToast,
} from '../components/ui';
import { StatusBadge, formatDue } from '../components/campaigns/CampaignBits';
import { ReassignModal } from '../components/campaigns/ReassignModal';
import { useAuth } from '../auth/AuthContext';

const SELF_REVIEW_CODE = 'self_review_requires_override';

export function MyReviews() {
  const { toast } = useToast();
  const { user } = useAuth();
  const [entries, setEntries] = useState<ReviewQueueEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<CampaignItem | null>(null);
  const [comment, setComment] = useState('');
  const [overrideTarget, setOverrideTarget] = useState<CampaignItem | null>(null);
  const [overrideReason, setOverrideReason] = useState('');
  const [overrideError, setOverrideError] = useState<string | null>(null);
  const [reassignTarget, setReassignTarget] = useState<CampaignItem | null>(null);
  const [lockedBanner, setLockedBanner] = useState<CampaignItem | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const queue = await reviewsApi.queue({ limit: 500 });
      setEntries(queue.items);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(item: CampaignItem, decision: 'approved' | 'revoked', reason?: string) {
    setBusy(`${decision}-${item.id}`);
    try {
      await reviewsApi.decide(item.campaign_id, item.id, decision, reason);
      setRevokeTarget(null);
      setComment('');
      toast('success', decision === 'approved' ? 'Access approved' : 'Access revoked');
      await load();
    } catch (err) {
      if (err instanceof ApiError && err.code === SELF_REVIEW_CODE) {
        setRevokeTarget(null);
        setLockedBanner(item);
        return;
      }
      toast('error', 'Could not record decision', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function requestOverride() {
    if (!overrideTarget) return;
    setBusy(`override-${overrideTarget.id}`);
    setOverrideError(null);
    try {
      await overridesApi.request({ reference_type: 'campaign_item', reference_id: overrideTarget.id, reason: overrideReason.trim() });
      toast('success', 'Override requested', 'An administrator other than you must approve it.');
      setOverrideTarget(null);
      setOverrideReason('');
    } catch (err) {
      setOverrideError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (loading && entries.length === 0) return <PageSkeleton />;
  const grouped = entries.reduce<Record<number, ReviewQueueEntry[]>>((acc, entry) => {
    (acc[entry.campaign_id] ??= []).push(entry);
    return acc;
  }, {});

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
          My reviews
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Access assigned to you for certification. Approve what is still needed, revoke what is not.
        </p>
      </header>

      {lockedBanner ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200"
          data-testid="locked-banner"
        >
          <Lock className="h-4 w-4 shrink-0" />
          <div className="min-w-0 flex-1">
            <p className="font-medium">This item is about you — request an override or reassign it</p>
            <p className="text-xs text-amber-800/90 dark:text-amber-300/90">
              {lockedBanner.identity_name || lockedBanner.identity_username} · {lockedBanner.entitlement_name}. You cannot certify your own access unless an administrator approves an override.
            </p>
          </div>
          <Button
            variant="secondary"
            onClick={() => {
              setOverrideReason('');
              setOverrideError(null);
              setOverrideTarget(lockedBanner);
            }}
            data-testid="locked-request-override"
          >
            Request override
          </Button>
          <Button
            variant="secondary"
            icon={<UserCog className="h-4 w-4" />}
            onClick={() => {
              setReassignTarget(lockedBanner);
              setLockedBanner(null);
            }}
            data-testid="locked-reassign"
          >
            Reassign
          </Button>
          <Button variant="ghost" onClick={() => setLockedBanner(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      {error ? (
        <Card className="p-6 text-center">
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
          <Button variant="secondary" className="mt-3" onClick={() => void load()}>
            Retry
          </Button>
        </Card>
      ) : entries.length === 0 ? (
        <EmptyState
          icon={<CheckCircle2 className="h-5 w-5" />}
          title="All caught up"
          description="No pending certifications are assigned to you."
        />
      ) : (
        <div className="space-y-6">
          {Object.values(grouped).map((group) => (
            <Card key={group[0].campaign_id} className="overflow-hidden">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
                <div>
                  <Link
                    to={`/campaigns/${group[0].campaign_id}`}
                    className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                  >
                    {group[0].campaign_name}
                  </Link>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Due {formatDue(group[0].campaign_due_at)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusBadge status={group[0].campaign_status} />
                  <Badge>{group.length} pending</Badge>
                </div>
              </header>
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {group.map((entry) => (
                  <li key={entry.item.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                        {entry.item.identity_name || entry.item.identity_username}
                        <span className="ml-2 text-xs font-normal text-slate-500">
                          {entry.item.entitlement_name}
                        </span>
                        {entry.item.is_privileged ? (
                          <Badge
                            tone="rose"
                            className="ml-2"
                            testId="item-privileged-badge"
                            title={entry.item.catalog ? `${entry.item.catalog.role_name} — ${entry.item.catalog.description ?? ''}` : 'Set manually'}
                          >
                            Privileged{entry.item.catalog ? ` · ${entry.item.catalog.role_name}` : ''}
                          </Badge>
                        ) : null}
                        {entry.item.self_review_locked ? (
                          <Badge tone="amber" className="ml-2" testId="item-locked-badge">
                            <Lock className="mr-1 h-3 w-3" /> Locked — about you
                          </Badge>
                        ) : null}
                        {entry.item.reassigned_from_identity_id ? (
                          <Badge
                            tone="indigo"
                            className="ml-2"
                            testId="item-reassigned-badge"
                            title={`Reassigned from identity #${entry.item.reassigned_from_identity_id}${entry.item.reassignment_reason ? ` — ${entry.item.reassignment_reason}` : ''}${entry.item.reassigned_by ? ` by ${entry.item.reassigned_by}` : ''}`}
                          >
                            Reassigned
                          </Badge>
                        ) : null}
                      </p>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        {[entry.item.source_name, entry.item.entitlement_type, entry.item.catalog ? `${entry.item.catalog.vendor ?? entry.item.catalog.vendor_code} · ${entry.item.catalog.role_name}` : null]
                          .filter(Boolean)
                          .join(' · ')}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        variant="ghost"
                        icon={<UserCog className="h-4 w-4" />}
                        onClick={() => setReassignTarget(entry.item)}
                        title="Reassign this item to someone else"
                        data-testid="item-reassign"
                      >
                        Reassign
                      </Button>
                      {entry.item.self_review_locked &&
                      entry.item.identity_id === user?.identity_id ? (
                        // The viewer's own access: no decision buttons (the API refuses them),
                        // the override request is the one action.
                        <Button
                          variant="secondary"
                          icon={<Lock className="h-4 w-4" />}
                          onClick={() => {
                            setOverrideReason('');
                            setOverrideError(null);
                            setOverrideTarget(entry.item);
                          }}
                          data-testid="item-request-override"
                        >
                          Request override
                        </Button>
                      ) : (
                        <>
                          <Button
                            variant="secondary"
                            icon={<CheckCircle2 className="h-4 w-4" />}
                            loading={busy === `approved-${entry.item.id}`}
                            onClick={() => void decide(entry.item, 'approved')}
                          >
                            Approve
                          </Button>
                          <Button
                            variant="danger"
                            icon={<XCircle className="h-4 w-4" />}
                            onClick={() => {
                              setRevokeTarget(entry.item);
                              setComment('');
                            }}
                          >
                            Revoke
                          </Button>
                        </>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={Boolean(revokeTarget)}
        onClose={() => setRevokeTarget(null)}
        title="Revoke access"
        description={
          revokeTarget
            ? `${revokeTarget.identity_name || revokeTarget.identity_username} · ${revokeTarget.entitlement_name}`
            : undefined
        }
        footer={
          <>
            <Button variant="ghost" onClick={() => setRevokeTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={Boolean(revokeTarget) && busy === `revoked-${revokeTarget?.id}`}
              onClick={() => revokeTarget && void decide(revokeTarget, 'revoked', comment)}
            >
              Revoke access
            </Button>
          </>
        }
      >
        <Field
          label="Reason (required)"
          hint="Required for revocation. Included in the campaign report."
        >
          <Textarea
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            placeholder="Why should this access be removed?"
            autoFocus
          />
        </Field>
      </Modal>

      <Modal
        open={Boolean(overrideTarget)}
        onClose={() => setOverrideTarget(null)}
        title="Request an override"
        description="An administrator other than you decides. Until then the item stays locked."
        footer={
          <>
            {overrideError ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{overrideError}</span> : null}
            <Button variant="ghost" onClick={() => setOverrideTarget(null)}>
              Cancel
            </Button>
            <Button onClick={() => void requestOverride()} loading={Boolean(overrideTarget) && busy === `override-${overrideTarget?.id}`} disabled={!overrideReason.trim()} data-testid="override-submit">
              Request override
            </Button>
          </>
        }
      >
        <Field label="Reason (required)" hint="Included in the audit log and shown to the administrator who decides.">
          <Textarea
            value={overrideReason}
            onChange={(event) => setOverrideReason(event.target.value)}
            placeholder="Why should an administrator certify this access for you?"
            rows={3}
            autoFocus
          />
        </Field>
      </Modal>

      <ReassignModal
        campaignId={reassignTarget?.campaign_id ?? null}
        campaignName={reassignTarget ? (entries.find((entry) => entry.item.id === reassignTarget.id)?.campaign_name ?? `Campaign #${reassignTarget.campaign_id}`) : ''}
        items={reassignTarget ? [reassignTarget] : []}
        onClose={() => setReassignTarget(null)}
        onDone={() => {
          setReassignTarget(null);
          void load();
        }}
      />
    </div>
  );
}
