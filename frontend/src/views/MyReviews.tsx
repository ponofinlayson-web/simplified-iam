import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, XCircle } from 'lucide-react';
import { reviewsApi } from '../api';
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

export function MyReviews() {
  const { toast } = useToast();
  const [entries, setEntries] = useState<ReviewQueueEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<CampaignItem | null>(null);
  const [comment, setComment] = useState('');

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
      toast('error', 'Could not record decision', errorMessage(err));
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
                            data-testid="item-privileged-badge"
                            title={entry.item.catalog ? `${entry.item.catalog.role_name} — ${entry.item.catalog.description ?? ''}` : 'Set manually'}
                          >
                            Privileged{entry.item.catalog ? ` · ${entry.item.catalog.role_name}` : ''}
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
    </div>
  );
}
