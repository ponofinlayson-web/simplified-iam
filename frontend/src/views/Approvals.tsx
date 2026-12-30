import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Download, Lock, XCircle } from 'lucide-react';
import { overridesApi, requestsApi } from '../api';
import type { PendingApprovalCard, PendingApprovals, RequestList, SelfReviewOverride } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, EmptyState, Field, Modal, PageSkeleton, Tabs, Textarea, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { PendingApprovalItem } from '../components/requests/PendingApprovalItem';
import { RequestStatusBadge, roleLabel } from '../components/requests/parts';
import { formatDateTime } from '../utils/format';

type TabKey = 'mine' | 'all' | 'overrides' | 'locked';

export function Approvals() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [tab, setTab] = useState<TabKey>('mine');
  const [mine, setMine] = useState<PendingApprovals | null>(null);
  const [all, setAll] = useState<PendingApprovals | null>(null);
  const [locked, setLocked] = useState<RequestList | null>(null);
  const [overrides, setOverrides] = useState<SelfReviewOverride[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [decisionTarget, setDecisionTarget] = useState<SelfReviewOverride | null>(null);
  const [decisionApprove, setDecisionApprove] = useState(true);
  const [note, setNote] = useState('');
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [mineResult, overrideRows] = await Promise.all([
        requestsApi.pendingApprovals({ limit: 200 }),
        isAdmin ? overridesApi.list({ status: 'pending', limit: 500 }) : Promise.resolve({ items: [], total: 0 }),
      ]);
      setMine(mineResult);
      setOverrides(overrideRows.items);
      if (isAdmin) {
        const [allResult, lockedResult] = await Promise.all([
          requestsApi.pendingApprovals({ limit: 500 }),
          requestsApi.list({ needs_override: true, limit: 500 }),
        ]);
        setAll(allResult);
        setLocked(lockedResult);
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide() {
    if (!decisionTarget) return;
    setBusy(`decide-${decisionTarget.id}`);
    setDecisionError(null);
    try {
      await overridesApi.decide(decisionTarget.id, decisionApprove, note.trim() || undefined);
      toast('success', decisionApprove ? 'Override approved' : 'Override rejected', decisionApprove ? 'The approval is unlocked.' : 'The request stays locked.');
      setDecisionTarget(null);
      setNote('');
      await load();
    } catch (err) {
      setDecisionError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const overrideColumns: Column<SelfReviewOverride>[] = [
    {
      key: 'subject',
      header: 'About',
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800 dark:text-slate-200">{row.requested_for_name || `Identity #${row.requested_for_identity_id}`}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {row.access_request_id ? (
              <Link to={`/my-requests/${row.access_request_id}`} className="text-indigo-600 hover:underline dark:text-indigo-400">
                Access request #{row.access_request_id}
              </Link>
            ) : row.reference_type === 'campaign_item' ? (
              `Review item #${row.reference_id}`
            ) : (
              `Approval #${row.reference_id}`
            )}
            {row.campaign_id ? (
              <>
                {' · '}
                <Link to={`/campaigns/${row.campaign_id}`} className="text-indigo-600 hover:underline dark:text-indigo-400">
                  Campaign #{row.campaign_id}
                </Link>
              </>
            ) : null}
          </p>
        </div>
      ),
    },
    { key: 'reason', header: 'Reason', render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{row.reason}</span> },
    {
      key: 'requested',
      header: 'Requested',
      render: (row) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {row.requested_by}
          <br />
          <time className="whitespace-nowrap" dateTime={row.created_at} data-testid="override-requested-at">
            {formatDateTime(row.created_at)}
          </time>
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (row) => (
        <Badge tone={row.status === 'pending' ? 'amber' : row.status === 'approved' ? 'emerald' : 'rose'} testId="override-status">
          {row.status}
        </Badge>
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        row.status === 'pending' ? (
          <div className="flex justify-end gap-2">
            <Button variant="secondary" icon={<CheckCircle2 className="h-4 w-4" />} onClick={() => { setDecisionTarget(row); setDecisionApprove(true); setNote(''); setDecisionError(null); }} data-testid="override-approve">
              Approve
            </Button>
            <Button variant="danger" icon={<XCircle className="h-4 w-4" />} onClick={() => { setDecisionTarget(row); setDecisionApprove(false); setNote(''); setDecisionError(null); }} data-testid="override-reject">
              Reject
            </Button>
          </div>
        ) : (
          <span className="text-xs text-slate-500 dark:text-slate-400">{[row.decided_by, row.decision_note].filter(Boolean).join(' · ') || '—'}</span>
        ),
    },
  ];

  if (loading && mine === null) return <PageSkeleton />;

  const mineOpen = (mine?.items ?? []).filter((card) => card.status === 'pending');
  const mineLocked = (mine?.items ?? []).filter((card) => card.status === 'locked');
  const lockedRequests = locked?.items ?? [];

  return (
    <div className="space-y-6 animate-fade-in">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">Approvals</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Access requests waiting for you, and the self-approval overrides an administrator must decide.</p>
      </header>

      <Tabs<TabKey>
        tabs={[
          { key: 'mine', label: 'My approvals', count: mineOpen.length + mineLocked.length },
          ...(isAdmin
            ? ([
                { key: 'all', label: 'All pending', count: all?.total ?? 0 },
                { key: 'overrides', label: 'Overrides', count: overrides.filter((row) => row.status === 'pending').length },
                { key: 'locked', label: 'Locked', count: lockedRequests.length },
              ] as { key: TabKey; label: string; count: number }[])
            : []),
        ]}
        defaultTab="mine"
        onChange={setTab}
      />

      {error ? (
        <Card className="p-6 text-center">
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
          <Button variant="secondary" className="mt-3" onClick={() => void load()}>
            Retry
          </Button>
        </Card>
      ) : null}

      {tab === 'mine' ? (
        mineOpen.length === 0 && mineLocked.length === 0 ? (
          <EmptyState icon={<CheckCircle2 className="h-5 w-5" />} title="Nothing to approve" description="When a request routes to you it appears here with the profile, justification and comments." />
        ) : (
          <div className="space-y-4">
            {mineLocked.length > 0 ? (
              <div className="space-y-3">
                <h2 className="text-sm font-medium text-slate-700 dark:text-slate-300">Waiting for an override</h2>
                {mineLocked.map((card) => (
                  <LockedCard key={card.approval_id} card={card} />
                ))}
              </div>
            ) : null}
            <ul className="space-y-4" data-testid="approval-cards">
              {mineOpen.map((card) => (
                <PendingApprovalItem key={card.approval_id} card={card} onDecided={() => void load()} />
              ))}
            </ul>
          </div>
        )
      ) : null}

      {tab === 'all' && isAdmin ? (
        <div className="space-y-4">
          <div className="flex justify-end">
            <a href={requestsApi.exportCsvUrl({})} className="inline-flex items-center gap-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400">
              <Download className="h-3.5 w-3.5" /> Export requests CSV
            </a>
          </div>
          {(all?.items ?? []).length === 0 ? (
            <EmptyState icon={<CheckCircle2 className="h-5 w-5" />} title="No pending approvals" description="Every approval is decided." />
          ) : (
            <ul className="space-y-4">
              {(all?.items ?? []).map((card) => (
                <PendingApprovalItem key={card.approval_id} card={card} onDecided={() => void load()} />
              ))}
            </ul>
          )}
        </div>
      ) : null}

      {tab === 'overrides' && isAdmin ? (
        overrides.length === 0 ? (
          <EmptyState icon={<CheckCircle2 className="h-5 w-5" />} title="No override requests" description="When someone requests an override it appears here for an administrator to decide." />
        ) : (
          <DataTable columns={overrideColumns} rows={overrides} rowKey={(row) => row.id} emptyTitle="No overrides" />
        )
      ) : null}

      {tab === 'locked' && isAdmin ? (
        lockedRequests.length === 0 ? (
          <EmptyState icon={<Lock className="h-5 w-5" />} title="No locked requests" description="Requests whose requester or recipient is also an approver wait here for an override." />
        ) : (
          <ul className="space-y-3">
            {lockedRequests.map((row) => (
              <li key={row.id} className="card flex flex-wrap items-center justify-between gap-3 p-4" data-testid="locked-request">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">{row.profile_name ?? `Profile #${row.access_profile_id}`}</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    #{row.id} · for {row.identity_name ?? row.identity_username ?? `Identity #${row.identity_id}`} · requested by {row.requested_by}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <RequestStatusBadge status={row.status} />
                  <Button variant="secondary" onClick={() => setTab('overrides')} data-testid="locked-open-overrides">
                    Open overrides
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )
      ) : null}

      <Modal
        open={Boolean(decisionTarget)}
        onClose={() => setDecisionTarget(null)}
        title={decisionApprove ? 'Approve override' : 'Reject override'}
        description={decisionTarget ? `${decisionTarget.requested_for_name || `Identity #${decisionTarget.requested_for_identity_id}`} · ${decisionTarget.reason}` : undefined}
        footer={
          <>
            {decisionError ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{decisionError}</span> : null}
            <Button variant="ghost" onClick={() => setDecisionTarget(null)}>
              Cancel
            </Button>
            <Button variant={decisionApprove ? 'primary' : 'danger'} onClick={() => void decide()} loading={Boolean(decisionTarget) && busy === `decide-${decisionTarget?.id}`} data-testid="override-decide-submit">
              {decisionApprove ? 'Approve' : 'Reject'}
            </Button>
          </>
        }
      >
        <Field label="Note (optional)" hint="Recorded with the decision and shown to the requester.">
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder={decisionApprove ? 'Why is this access acceptable?' : 'Why is the request refused? Rejection keeps the approval locked.'} rows={3} autoFocus />
        </Field>
      </Modal>
    </div>
  );
}

function LockedCard({ card }: { card: PendingApprovalCard }) {
  return (
    <div className="card flex flex-wrap items-center justify-between gap-3 border-l-4 border-l-amber-400 p-4" data-testid="locked-card">
      <div className="min-w-0">
        <p className="font-medium text-slate-900 dark:text-slate-100">
          {card.profile_name ?? `Profile #${card.profile_id}`} <span className="text-xs font-normal text-slate-500">· {roleLabel(card.role)}</span>
        </p>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          for {card.identity_name ?? `Identity #${card.identity_id}`} · requested by {card.requested_by}
        </p>
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">You are an approver on this request and also its requester or recipient. An administrator decides it under Overrides.</p>
      </div>
      <Link to={`/my-requests/${card.request_id}`} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
        View request #{card.request_id}
      </Link>
    </div>
  );
}
