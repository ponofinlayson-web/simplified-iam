import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, XCircle } from 'lucide-react';
import { overridesApi } from '../api';
import type { SelfReviewOverride } from '../api/types';
import { errorMessage } from '../hooks/useAsync';
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Modal,
  PageSkeleton,
  Tabs,
  Textarea,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';

export function Approvals() {
  const { toast } = useToast();
  const [overrides, setOverrides] = useState<SelfReviewOverride[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [decisionTarget, setDecisionTarget] = useState<SelfReviewOverride | null>(null);
  const [decisionApprove, setDecisionApprove] = useState(true);
  const [note, setNote] = useState('');
  const [decisionError, setDecisionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await overridesApi.list({ limit: 500 });
      // Pending first, then the most recently decided.
      const rank = (row: SelfReviewOverride) => (row.status === 'pending' ? 0 : 1);
      setOverrides([...result.items].sort((a, b) => rank(a) - rank(b)));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide() {
    if (!decisionTarget) return;
    setBusy(`decide-${decisionTarget.id}`);
    setDecisionError(null);
    try {
      await overridesApi.decide(decisionTarget.id, decisionApprove, note.trim() || undefined);
      toast('success', decisionApprove ? 'Override approved' : 'Override rejected', decisionApprove ? 'The item is unlocked.' : 'The item stays locked.');
      setDecisionTarget(null);
      setNote('');
      await load();
    } catch (err) {
      setDecisionError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const columns: Column<SelfReviewOverride>[] = [
    {
      key: 'subject',
      header: 'About',
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800 dark:text-slate-200">{row.requested_for_name || `Identity #${row.requested_for_identity_id}`}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {row.reference_type === 'campaign_item' ? 'Review item' : 'Approval'} #{row.reference_id}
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
    {
      key: 'reason',
      header: 'Reason',
      render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{row.reason}</span>,
    },
    {
      key: 'requested',
      header: 'Requested',
      render: (row) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {row.requested_by}
          <br />
          <time className="whitespace-nowrap" dateTime={row.created_at} data-testid="override-requested-at">
            {new Date(row.created_at).toLocaleString()}
          </time>
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (row) => <Badge tone={row.status === 'pending' ? 'amber' : row.status === 'approved' ? 'emerald' : 'slate'} testId="override-status">{row.status}</Badge>,
    },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        row.status === 'pending' ? (
          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              icon={<CheckCircle2 className="h-4 w-4" />}
              onClick={() => {
                setDecisionTarget(row);
                setDecisionApprove(true);
                setNote('');
                setDecisionError(null);
              }}
              data-testid="override-approve"
            >
              Approve
            </Button>
            <Button
              variant="danger"
              icon={<XCircle className="h-4 w-4" />}
              onClick={() => {
                setDecisionTarget(row);
                setDecisionApprove(false);
                setNote('');
                setDecisionError(null);
              }}
              data-testid="override-reject"
            >
              Reject
            </Button>
          </div>
        ) : (
          <span className="text-xs text-slate-500 dark:text-slate-400">
            {[row.decided_by, row.decision_note].filter(Boolean).join(' · ') || '—'}
          </span>
        ),
    },
  ];

  if (loading && overrides.length === 0) return <PageSkeleton />;
  const pending = overrides.filter((row) => row.status === 'pending');

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">Approvals</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Self-review overrides requested by people who cannot certify their own access.
        </p>
      </header>

      <Tabs
        tabs={[{ key: 'overrides', label: 'Overrides', count: pending.length }]}
        defaultTab="overrides"
      />

      {error ? (
        <Card className="p-6 text-center">
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
          <Button variant="secondary" className="mt-3" onClick={() => void load()}>
            Retry
          </Button>
        </Card>
      ) : overrides.length === 0 ? (
        <EmptyState icon={<CheckCircle2 className="h-5 w-5" />} title="No override requests" description="When someone requests an override it appears here for an administrator to decide." />
      ) : (
        <DataTable columns={columns} rows={overrides} rowKey={(row) => row.id} emptyTitle="No overrides" />
      )}

      <Modal
        open={Boolean(decisionTarget)}
        onClose={() => setDecisionTarget(null)}
        title={decisionApprove ? 'Approve override' : 'Reject override'}
        description={
          decisionTarget
            ? `${decisionTarget.requested_for_name || `Identity #${decisionTarget.requested_for_identity_id}`} · ${decisionTarget.reason}`
            : undefined
        }
        footer={
          <>
            {decisionError ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{decisionError}</span> : null}
            <Button variant="ghost" onClick={() => setDecisionTarget(null)}>
              Cancel
            </Button>
            <Button
              variant={decisionApprove ? 'primary' : 'danger'}
              onClick={() => void decide()}
              loading={Boolean(decisionTarget) && busy === `decide-${decisionTarget?.id}`}
              data-testid="override-decide-submit"
            >
              {decisionApprove ? 'Approve' : 'Reject'}
            </Button>
          </>
        }
      >
        <Field label="Note (optional)" hint="Recorded with the decision and shown to the requester.">
          <Textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder={decisionApprove ? 'Why is this access acceptable?' : 'Why is the request refused? Rejection keeps the item locked.'} rows={3} autoFocus />
        </Field>
      </Modal>
    </div>
  );
}
