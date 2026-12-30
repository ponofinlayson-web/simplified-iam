import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Download } from 'lucide-react';
import { remediationApi } from '../api';
import type { RemediationTask } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, PageSkeleton, Select, statusLabel, statusTone, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { formatDate } from '../utils/format';

const STATUS_ORDER = ['open', 'done', 'detected', 'cancelled'];

export function Remediation() {
  const { toast } = useToast();
  const [status, setStatus] = useState('');
  const [kind, setKind] = useState('');
  const [exporting, setExporting] = useState(false);
  const list = useAsync(
    () => remediationApi.list({ status: status || undefined, kind: kind || undefined, limit: 200 }),
    [status, kind],
  );

  const columns: Column<RemediationTask>[] = [
    {
      key: 'id',
      header: 'Task',
      sortValue: (row) => row.id,
      render: (row) => (
        <Link to={`/remediation/${row.id}`} className="font-mono text-xs text-indigo-600 hover:underline dark:text-indigo-400">
          #{row.id}
        </Link>
      ),
    },
    {
      key: 'identity',
      header: 'Identity',
      sortValue: (row) => row.identity_name ?? '',
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800 dark:text-slate-200">{row.identity_name || row.identity_username}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">{row.identity_email}</p>
        </div>
      ),
    },
    {
      key: 'entitlement',
      header: 'Remove',
      sortValue: (row) => row.entitlement_name ?? '',
      render: (row) => (
        <div>
          <p className="text-sm text-slate-800 dark:text-slate-200">{row.entitlement_name}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">{row.entitlement_type}</p>
        </div>
      ),
    },
    { key: 'source', header: 'Source', sortValue: (row) => row.source_name ?? '', render: (row) => row.source_name ?? '—' },
    {
      key: 'assignee',
      header: 'Assignee',
      sortValue: (row) => row.assignee_name ?? '',
      render: (row) => row.assignee_name ?? <span className="text-slate-500 dark:text-slate-400">unassigned</span>,
    },
    {
      key: 'status',
      header: 'Status',
      sortValue: (row) => row.status,
      render: (row) => (
        <div className="flex flex-col items-start gap-1">
          <Badge tone={statusTone(row.status)} dot>
            {statusLabel(row.status)}
          </Badge>
          {row.verification === 'still_present' ? <Badge tone="amber">Still present</Badge> : null}
        </div>
      ),
    },
    {
      key: 'created',
      header: 'Opened',
      sortValue: (row) => row.created_at,
      render: (row) => <span className="text-xs text-slate-500 dark:text-slate-400">{formatDate(row.created_at)}</span>,
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;
  const data = list.data;
  const counts = data?.counts ?? {};

  const exportCsv = async () => {
    setExporting(true);
    try {
      const url = remediationApi.exportCsvUrl({ status: status || undefined });
      const response = await fetch(url, { credentials: 'include' });
      if (!response.ok) throw new Error('Export failed');
      const blob = await response.blob();
      const href = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = href;
      anchor.download = `remediation-${new Date().toISOString().slice(0, 10)}.csv`;
      anchor.click();
      URL.revokeObjectURL(href);
      toast('success', 'Export ready', 'The CSV report was downloaded.');
    } catch (err) {
      toast('error', 'Export failed', err instanceof Error ? err.message : 'Try again.');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Remediation</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Access that a certification revoked and a technician must remove, or that an approved access request granted.</p>
        </div>
        <Button variant="secondary" icon={<Download className="h-4 w-4" />} onClick={() => void exportCsv()} loading={exporting} data-testid="remediation-export">
          Export CSV
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {STATUS_ORDER.map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setStatus(status === key ? '' : key)}
            className={`rounded-lg border px-4 py-3 text-left transition-colors ${
              status === key
                ? 'border-indigo-300 bg-indigo-50 dark:border-indigo-700 dark:bg-indigo-500/10'
                : 'border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900'
            }`}
            data-testid={`remediation-chip-${key}`}
          >
            <p className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">{statusLabel(key)}</p>
            <p className="text-xl font-semibold text-slate-800 dark:text-slate-100">{counts[key] ?? 0}</p>
          </button>
        ))}
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-slate-200 pb-3 dark:border-slate-800">
          <Select className="w-44 shrink-0" value={status} onChange={(event) => setStatus(event.target.value)} data-testid="remediation-status-filter" aria-label="Filter by status">
            <option value="">All statuses</option>
            {STATUS_ORDER.map((key) => (
              <option key={key} value={key}>
                {statusLabel(key)}
              </option>
            ))}
          </Select>
          <Select className="w-44 shrink-0" value={kind} onChange={(event) => setKind(event.target.value)} data-testid="remediation-kind-filter" aria-label="Filter by kind">
            <option value="">All kinds</option>
            <option value="revoke">Revoke</option>
            <option value="grant">Grant</option>
          </Select>
          <span className="ml-auto text-xs text-slate-500 dark:text-slate-400">{data?.total ?? 0} task{(data?.total ?? 0) === 1 ? '' : 's'}</span>
        </div>
        <DataTable columns={columns} rows={data?.items ?? []} rowKey={(row) => row.id} emptyTitle="No remediation tasks" emptyDescription="A task opens automatically when a reviewer revokes access or a request is approved." />
      </Card>
    </div>
  );
}
