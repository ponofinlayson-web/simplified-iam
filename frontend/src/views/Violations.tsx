import { useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Download, RotateCcw } from 'lucide-react';
import { violationsApi } from '../api';
import type { SodViolation } from '../api/types';
import { useAsync, errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  DataTable,
  Drawer,
  Field,
  Input,
  Modal,
  PageSkeleton,
  Select,
  Textarea,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';
import { formatDate } from '../utils/format';

const SEVERITY_TONE: Record<string, 'rose' | 'amber'> = { high: 'rose', medium: 'amber' };

export function Violations() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [status, setStatus] = useState('');
  const [severity, setSeverity] = useState('');
  const [q, setQ] = useState('');
  const [selected, setSelected] = useState<SodViolation | null>(null);
  const [ackIds, setAckIds] = useState<Set<string | number>>(new Set());
  const [ackOpen, setAckOpen] = useState(false);
  const [ackNote, setAckNote] = useState('');
  const [saving, setSaving] = useState(false);

  const list = useAsync(
    () =>
      violationsApi.list({
        status: status || undefined,
        severity: severity || undefined,
        q: q || undefined,
        limit: 200,
      }),
    [status, severity, q],
  );

  const acknowledge = async () => {
    setSaving(true);
    try {
      await violationsApi.acknowledge({ ids: [...ackIds] as number[], note: ackNote });
      toast('success', 'Violation acknowledged');
      setAckOpen(false);
      setAckNote('');
      setAckIds(new Set());
      await list.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const reopen = async (ids: number[]) => {
    try {
      await violationsApi.reopen({ ids });
      toast('success', 'Violation reopened');
      await list.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<SodViolation>[] = [
    {
      key: 'identity',
      header: 'Identity',
      sortValue: (row) => row.identity_name ?? row.identity_email ?? '',
      render: (row) => (
        <Link to={`/identities/${row.identity_id}`} className="link font-medium" onClick={(e) => e.stopPropagation()}>
          {row.identity_name ?? row.identity_email}
        </Link>
      ),
    },
    {
      key: 'policy',
      header: 'Policy',
      sortValue: (row) => row.policy_name ?? '',
      render: (row) => <span>{row.policy_name}</span>,
    },
    {
      key: 'severity',
      header: 'Severity',
      sortValue: (row) => row.severity,
      render: (row) => <Badge tone={SEVERITY_TONE[row.severity] ?? 'slate'}>{row.severity}</Badge>,
    },
    {
      key: 'since',
      header: 'Since',
      sortValue: (row) => row.first_seen_at ?? '',
      render: (row) => (row.first_seen_at ? formatDate(row.first_seen_at) : '—'),
    },
    {
      key: 'status',
      header: 'Status',
      sortValue: (row) => row.status,
      render: (row) => (
        <Badge tone={row.status === 'open' ? 'rose' : row.status === 'acknowledged' ? 'amber' : 'slate'}>
          {row.status}
        </Badge>
      ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Policy violations</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {list.data?.counts.open ?? 0} open · {list.data?.counts.acknowledged ?? 0} acknowledged ·{' '}
            {list.data?.counts.resolved ?? 0} resolved
          </p>
        </div>
        <div className="flex gap-2">
          {isAdmin && ackIds.size > 0 ? (
            <>
              <Button variant="secondary" icon={<RotateCcw className="h-4 w-4" />} onClick={() => reopen([...ackIds] as number[])} data-testid="violation-reopen">
                Reopen
              </Button>
              <Button icon={<CheckCircle2 className="h-4 w-4" />} onClick={() => setAckOpen(true)} data-testid="violation-acknowledge">
                Acknowledge
              </Button>
            </>
          ) : null}
          <a href={violationsApi.exportUrl({ status: status || undefined, severity: severity || undefined, q: q || undefined })} download>
            <Button variant="secondary" icon={<Download className="h-4 w-4" />}>CSV</Button>
          </a>
        </div>
      </div>

      <div className="flex flex-wrap gap-3">
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-40" aria-label="Filter by status">
          <option value="">All statuses</option>
          <option value="open">Open</option>
          <option value="acknowledged">Acknowledged</option>
          <option value="resolved">Resolved</option>
        </Select>
        <Select value={severity} onChange={(e) => setSeverity(e.target.value)} className="w-40" aria-label="Filter by severity">
          <option value="">All severities</option>
          <option value="medium">Medium</option>
          <option value="high">High</option>
        </Select>
        <Input placeholder="Search identity or policy…" value={q} onChange={(e) => setQ(e.target.value)} className="w-64" />
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        onRowClick={(row) => setSelected(row)}
        selectable={isAdmin}
        selected={ackIds}
        onSelectionChange={setAckIds}
        emptyTitle="No violations"
        emptyDescription="When an identity holds both sides of an active policy, it appears here."
      />

      <Drawer open={selected !== null} onClose={() => setSelected(null)} title="Violation evidence">
        {selected ? (
          <div className="space-y-4 text-sm">
            <div className="flex gap-2">
              <Badge tone={SEVERITY_TONE[selected.severity] ?? 'slate'}>{selected.severity}</Badge>
              <Badge tone={selected.status === 'open' ? 'rose' : 'amber'}>{selected.status}</Badge>
            </div>
            <div>
              <div className="font-medium text-slate-700 dark:text-slate-300">Side A</div>
              <ul className="list-disc pl-5">
                {(selected.evidence.side_a ?? []).map((item, i) => {
                  const row = item as { entitlement_name?: string; matched_via?: string[] };
                  return <li key={i}>{row.entitlement_name} <span className="text-slate-400">via {row.matched_via?.join(', ')}</span></li>;
                })}
              </ul>
            </div>
            <div>
              <div className="font-medium text-slate-700 dark:text-slate-300">Side B</div>
              <ul className="list-disc pl-5">
                {(selected.evidence.side_b ?? []).map((item, i) => {
                  const row = item as { entitlement_name?: string; matched_via?: string[] };
                  return <li key={i}>{row.entitlement_name} <span className="text-slate-400">via {row.matched_via?.join(', ')}</span></li>;
                })}
              </ul>
            </div>
            {selected.ack_note ? (
              <p className="text-slate-500">
                Acknowledged by {selected.ack_by} — “{selected.ack_note}”
              </p>
            ) : null}
          </div>
        ) : null}
      </Drawer>

      <Modal
        open={ackOpen}
        onClose={() => setAckOpen(false)}
        title="Acknowledge violations"
        description="Record that these violations were reviewed and accepted for now."
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setAckOpen(false)}>Cancel</Button>
            <Button onClick={acknowledge} loading={saving} disabled={!ackNote.trim()} data-testid="ack-save">
              Acknowledge
            </Button>
          </div>
        }
      >
        <Field label="Note" hint="Required.">
          <Textarea value={ackNote} onChange={(e) => setAckNote(e.target.value)} rows={3} data-testid="ack-note" />
        </Field>
      </Modal>
    </div>
  );
}
