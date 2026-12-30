import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ShieldCheck, UserCog } from 'lucide-react';
import { remediationApi } from '../api';
import type { RemediationTask } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, Field, Modal, PageSkeleton, Select, Textarea, statusLabel, statusTone, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { formatDate } from '../utils/format';

const ROLE_LABEL: Record<string, string> = {
  manager: 'Manager',
  source_owner: 'Source owner',
  technician: 'Technician',
  other: 'Another person',
};

export function MyTasksPage() {
  const { toast } = useToast();
  const { data, loading, error, reload } = useAsync(() => remediationApi.my(), []);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [doneTarget, setDoneTarget] = useState<number | null>(null);
  const [doneNote, setDoneNote] = useState('');
  const [reassignTarget, setReassignTarget] = useState<number | null>(null);
  const [role, setRole] = useState('technician');
  const [reassignReason, setReassignReason] = useState('');

  const tasks = data?.tasks ?? [];
  const reviews = data?.reviews ?? [];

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
    if (doneTarget === null) return;
    const ok = await run('done', () => remediationApi.done(doneTarget, doneNote.trim()), 'The task is marked as done.');
    if (ok) {
      setDoneTarget(null);
      setDoneNote('');
    }
  };

  const reassign = async () => {
    if (reassignTarget === null) return;
    const target = role as 'manager' | 'source_owner' | 'technician' | 'other';
    const ok = await run(
      'reassign',
      () => remediationApi.reassign(reassignTarget, { target_role: target, reason: reassignReason.trim() }),
      'The task is reassigned.',
    );
    if (ok) {
      setReassignTarget(null);
      setReassignReason('');
    }
  };

  const columns: Column<RemediationTask>[] = [
    {
      key: 'id',
      header: 'Task',
      render: (row) => (
        <Link to={`/remediation/${row.id}`} className="font-mono text-xs text-indigo-600 hover:underline dark:text-indigo-400">
          #{row.id}
        </Link>
      ),
    },
    {
      key: 'remove',
      header: 'Remove',
      render: (row) => <span className="text-sm text-slate-800 dark:text-slate-200">{row.entitlement_name}</span>,
    },
    {
      key: 'identity',
      header: 'Identity',
      render: (row) => (
        <span className="text-sm text-slate-800 dark:text-slate-200">{row.identity_name || row.identity_username}</span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (row) => (
        <Badge tone={statusTone(row.status)} dot>
          {statusLabel(row.status)}
        </Badge>
      ),
    },
    {
      key: 'opened',
      header: 'Opened',
      render: (row) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">{formatDate(row.created_at)}</span>
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        row.status === 'open' ? (
          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              icon={<ShieldCheck className="h-4 w-4" />}
              onClick={() => {
                setDoneTarget(row.id);
                setDoneNote('');
                setActionError(null);
              }}
              data-testid={`my-task-done-${row.id}`}
            >
              Mark removed
            </Button>
            <Button
              variant="ghost"
              icon={<UserCog className="h-4 w-4" />}
              onClick={() => {
                setReassignTarget(row.id);
                setReassignReason('');
                setActionError(null);
              }}
              data-testid={`my-task-reassign-${row.id}`}
            >
              Reassign
            </Button>
          </div>
        ) : null,
    },
  ];

  if (loading && !data) return <PageSkeleton />;
  if (error) {
    return (
      <Card className="p-6 text-center">
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      </Card>
    );
  }
  if (!data) return null;

  return (
    <div className="space-y-5 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">My tasks</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Remediation assigned to you, and review items reassigned to you.
        </p>
      </div>

      {data.identity_id === null ? (
        <Card className="border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-slate-900" data-testid="my-tasks-unlinked">
          <p className="text-sm text-amber-900 dark:text-amber-200">
            Your login is not linked to an identity, so no task or review can be assigned to you.
          </p>
        </Card>
      ) : null}

      {actionError ? (
        <p
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300"
        >
          {actionError}
        </p>
      ) : null}

      <Card title="Remediation tasks" description={`${tasks.filter((row) => row.status === 'open').length} open`}>
        <DataTable
          columns={columns}
          rows={tasks}
          rowKey={(row) => row.id}
          emptyTitle="No remediation tasks"
          emptyDescription="A task is assigned to you when a reviewer revokes access on a source you own."
        />
      </Card>

      <Card title="Review items reassigned to you" description={`${reviews.length} item${reviews.length === 1 ? '' : 's'}`}>
        {reviews.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">No review items are assigned to you.</p>
        ) : (
          <ul className="space-y-2">
            {reviews.map((review) => (
              <li
                key={review.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 px-3 py-2 text-sm dark:border-slate-800"
              >
                <div>
                  <p className="font-medium text-slate-800 dark:text-slate-200">
                    {review.campaign_name || `Campaign #${review.campaign_id}`}
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Identity #{review.identity_id} · entitlement #{review.entitlement_id}
                  </p>
                </div>
                <Link
                  to={`/campaigns/${review.campaign_id}`}
                  className="text-sm text-indigo-600 hover:underline dark:text-indigo-400"
                  data-testid="reassigned-review-link"
                >
                  Review
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Modal
        open={doneTarget !== null}
        onClose={() => setDoneTarget(null)}
        title="Mark access removed"
        description="Confirm that the entitlement no longer exists on the account."
        footer={
          <>
            <Button variant="ghost" onClick={() => setDoneTarget(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => void markDone()}
              loading={busy === 'done'}
              disabled={!doneNote.trim()}
              data-testid="my-task-done-submit"
            >
              Mark done
            </Button>
          </>
        }
      >
        <Field label="Note (required)">
          <Textarea value={doneNote} onChange={(event) => setDoneNote(event.target.value)} rows={3} autoFocus />
        </Field>
      </Modal>

      <Modal
        open={reassignTarget !== null}
        onClose={() => setReassignTarget(null)}
        title="Reassign task"
        description="The same roles and reason as review reassignment."
        footer={
          <>
            <Button variant="ghost" onClick={() => setReassignTarget(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => void reassign()}
              loading={busy === 'reassign'}
              disabled={!reassignReason.trim()}
              data-testid="my-task-reassign-submit"
            >
              Reassign
            </Button>
          </>
        }
      >
        <Field label="Reassign to">
          <Select value={role} onChange={(event) => setRole(event.target.value)} data-testid="my-task-reassign-role">
            {Object.entries(ROLE_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Reason (required)">
          <Textarea value={reassignReason} onChange={(event) => setReassignReason(event.target.value)} rows={3} autoFocus />
        </Field>
      </Modal>
    </div>
  );
}
