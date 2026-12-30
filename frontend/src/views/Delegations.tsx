import { useCallback, useState } from 'react';
import { Info, Plus } from 'lucide-react';
import { delegationsApi } from '../api';
import type { Delegation } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { errorMessage, useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, Field, Input, Modal, Textarea, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { IdentitySelect } from '../components/governance/RoutingCard';
import { formatWhen } from '../components/requests/parts';

const STATUS_TONE = { active: 'emerald', cancelled: 'slate', ended: 'sky' } as const;

export function Delegations() {
  const { toast } = useToast();
  const [creating, setCreating] = useState(false);
  const list = useAsync(() => delegationsApi.list({ limit: 200 }), []);
  const reload = useCallback(() => void list.reload(), [list]);

  async function cancel(delegation: Delegation) {
    try {
      await delegationsApi.cancel(delegation.id);
      toast('success', 'Delegation cancelled', 'The delegate no longer acts for the delegator.');
      void reload();
    } catch (err) {
      toast('error', 'Could not cancel', errorMessage(err));
    }
  }

  const columns: Column<Delegation>[] = [
    {
      key: 'delegator',
      header: 'Delegator',
      sortValue: (row) => row.delegator_name ?? '',
      render: (row) => <p className="font-medium text-slate-900 dark:text-slate-100">{row.delegator_name ?? `Identity #${row.delegator_identity_id}`}</p>,
    },
    {
      key: 'delegate',
      header: 'Delegate',
      sortValue: (row) => row.delegate_name ?? '',
      render: (row) => <p className="text-slate-700 dark:text-slate-300">{row.delegate_name ?? `Identity #${row.delegate_identity_id}`}</p>,
    },
    {
      key: 'window',
      header: 'Window',
      sortValue: (row) => row.starts_at,
      render: (row) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {formatWhen(row.starts_at)} → {formatWhen(row.ends_at)}
        </span>
      ),
    },
    { key: 'reason', header: 'Reason', render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{row.reason}</span> },
    {
      key: 'status',
      header: 'Status',
      sortValue: (row) => row.status,
      render: (row) => (
        <Badge tone={STATUS_TONE[row.status]} testId={`delegation-status-${row.status}`}>
          {row.status}
        </Badge>
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        row.status === 'active' ? (
          <Button variant="ghost" onClick={() => void cancel(row)} data-testid={`delegation-cancel-${row.id}`}>
            Cancel
          </Button>
        ) : (
          <span className="text-xs text-slate-400">
            {row.status === 'cancelled' && row.cancelled_by ? `by ${row.cancelled_by}` : ''}
          </span>
        ),
    },
  ];

  const rows = list.data?.items ?? [];

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">Delegations</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Hand your approval authority to someone else for a window — while you are away, requests route to your delegate.
          </p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)} data-testid="delegation-new">
          New delegation
        </Button>
      </div>

      <div className="flex items-start gap-2 rounded-lg bg-indigo-50 px-3 py-2 text-sm text-indigo-800 dark:bg-indigo-500/10 dark:text-indigo-300" data-testid="delegation-supersede-note">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <span>A new delegation ends the current one. Each delegator has at most one active delegate at a time.</span>
      </div>

      <Card padded={false}>
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          loading={list.loading}
          emptyTitle="No delegations yet"
          emptyDescription="Create a delegation so another identity can approve on your behalf while you are away."
          emptyAction={
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
              New delegation
            </Button>
          }
        />
      </Card>
      {list.error ? <p className="text-sm text-rose-600 dark:text-rose-400">{errorMessage(list.error)}</p> : null}

      <CreateDelegationModal
        open={creating}
        onClose={() => setCreating(false)}
        onDone={() => {
          setCreating(false);
          void reload();
        }}
      />
    </div>
  );
}

function CreateDelegationModal({
  open,
  onClose,
  onDone,
}: {
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [delegatorId, setDelegatorId] = useState<number | null>(null);
  const [delegateId, setDelegateId] = useState<number | null>(null);
  const [startsAt, setStartsAt] = useState('');
  const [endsAt, setEndsAt] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const effectiveDelegator = isAdmin && delegatorId !== null ? delegatorId : user?.identity_id ?? null;
  const windowInvalid = Boolean(startsAt && endsAt && endsAt <= startsAt);
  const canSubmit = Boolean(effectiveDelegator && delegateId && startsAt && endsAt && reason.trim() && !windowInvalid);

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    try {
      await delegationsApi.create({
        delegate_identity_id: delegateId!,
        delegator_identity_id: isAdmin ? delegatorId : null,
        starts_at: new Date(startsAt).toISOString(),
        ends_at: new Date(endsAt).toISOString(),
        reason: reason.trim(),
      });
      toast('success', 'Delegation created', 'Approvals for the delegator now route to the delegate during the window.');
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New delegation"
      description="Give another identity your approval authority for a bounded window."
      size="lg"
      footer={
        <>
          {error ? <span role="alert" className="mr-auto text-sm text-rose-600 dark:text-rose-400">{error}</span> : null}
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={busy} disabled={!canSubmit} onClick={() => void submit()} data-testid="delegation-submit">
            Create delegation
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {isAdmin ? (
          <Field label="Delegator" hint="Who is handing off approval authority. Defaults to you.">
            <IdentitySelect value={delegatorId} onChange={setDelegatorId} placeholder="You (default)" excludeId={delegateId ?? undefined} testId="delegation-delegator" />
          </Field>
        ) : null}
        <Field label="Delegate" hint="The person who approves in your place.">
          <IdentitySelect value={delegateId} onChange={setDelegateId} placeholder="Pick a delegate…" excludeId={effectiveDelegator ?? undefined} testId="delegation-delegate" />
        </Field>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Starts (UTC)" hint="When the delegate takes over.">
            <Input type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} data-testid="delegation-starts-at" />
          </Field>
          <Field label="Ends (UTC)" hint="When the delegation ends.">
            <Input type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} aria-invalid={windowInvalid} data-testid="delegation-ends-at" />
          </Field>
        </div>
        {windowInvalid ? (
          <p role="alert" className="text-xs text-rose-600 dark:text-rose-400">
            The end must be after the start.
          </p>
        ) : null}
        <Field label="Reason (required)" hint="Recorded with the delegation and shown in the audit log.">
          <Textarea value={reason} onChange={(event) => setReason(event.target.value)} rows={2} placeholder="e.g. On vacation until Friday" data-testid="delegation-reason" />
        </Field>
      </div>
    </Modal>
  );
}
