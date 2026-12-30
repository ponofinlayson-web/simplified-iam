import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Layers, Plus } from 'lucide-react';
import { requestsApi } from '../api';
import type { RequestListRow } from '../api/types';
import { errorMessage, useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, Input, PageSkeleton } from '../components/ui';
import type { Column } from '../components/ui';
import { RequestAccessModal } from '../components/requests/RequestAccessModal';
import { BulkRequestModal } from '../components/requests/BulkRequestModal';
import { RequestDetailDrawer } from '../components/requests/RequestDetailDrawer';
import { REQUEST_STATUS_LABEL, RequestStatusBadge, deadlineText, roleLabel } from '../components/requests/parts';
import { formatDateTime } from '../utils/format';

export function MyRequests() {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [requesting, setRequesting] = useState(false);
  const [bulk, setBulk] = useState(false);
  const list = useAsync(() => requestsApi.mine({ limit: 200 }), []);
  const reload = useCallback(() => void list.reload(), [list]);

  useEffect(() => {
    if (id) void list.reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const rows = (list.data?.items ?? []).filter((row) => {
    if (status && row.status !== status) return false;
    const needle = query.trim().toLowerCase();
    if (!needle) return true;
    return `${row.profile_name ?? ''} ${row.identity_name ?? ''} ${row.identity_username ?? ''}`.toLowerCase().includes(needle);
  });

  const columns: Column<RequestListRow>[] = [
    {
      key: 'profile',
      header: 'Request',
      sortValue: (row) => row.created_at,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-900 dark:text-slate-100">{row.profile_name ?? `Profile #${row.access_profile_id}`}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            #{row.id} · {row.identity_name ?? row.identity_username ?? `Identity #${row.identity_id}`}
            {row.on_behalf ? ' · on behalf' : ''}
            {row.justification ? ` · ${row.justification}` : ''}
          </p>
          {deadlineText(row) ? (
            <p className="text-xs text-violet-600 dark:text-violet-400" data-testid="my-request-deadline">
              {deadlineText(row)}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortValue: (row) => row.status,
      render: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <RequestStatusBadge status={row.status} testId="my-request-status" />
          {row.my_approval_status === 'pending' || row.my_approval_status === 'locked' ? (
            <Badge tone={row.my_approval_status === 'locked' ? 'amber' : 'violet'}>{roleLabel(row.my_role ?? '')} · you</Badge>
          ) : null}
        </div>
      ),
    },
    {
      key: 'approvals',
      header: 'Approvals',
      render: (row) => `${row.pending_approvals} open`,
    },
    {
      key: 'created',
      header: 'Submitted',
      sortValue: (row) => row.created_at,
      render: (row) => (
        <time className="whitespace-nowrap text-xs text-slate-500 dark:text-slate-400" dateTime={row.created_at}>
          {formatDateTime(row.created_at)}
        </time>
      ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">My requests</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Access you requested, for yourself or on behalf of someone — and requests where you approve.</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" icon={<Layers className="h-4 w-4" />} onClick={() => setBulk(true)} data-testid="bulk-request">
            Bulk request
          </Button>
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => setRequesting(true)} data-testid="new-request">
            Request access
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Filter by profile or person…" className="max-w-xs" />
        <select
          value={status}
          onChange={(event) => setStatus(event.target.value)}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
          aria-label="Status"
        >
          <option value="">All statuses</option>
          {Object.entries(REQUEST_STATUS_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {rows.length} of {list.data?.total ?? 0}
        </span>
      </div>

      <Card padded={false}>
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          onRowClick={(row) => navigate(`/my-requests/${row.id}`)}
          loading={list.loading}
          emptyTitle="No access requests yet"
          emptyDescription="Request an access profile and follow its approvals here."
          emptyAction={
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => setRequesting(true)}>
              Request access
            </Button>
          }
        />
      </Card>
      {list.error ? <p className="text-sm text-rose-600 dark:text-rose-400">{errorMessage(list.error)}</p> : null}

      <RequestAccessModal open={requesting} profile={null} onClose={() => setRequesting(false)} />
      <BulkRequestModal
        open={bulk}
        onClose={() => setBulk(false)}
        onSubmitted={() => {
          setBulk(false);
          reload();
        }}
      />
      <RequestDetailDrawer requestId={id ? Number(id) : null} onClose={() => navigate('/my-requests')} onChanged={reload} />
    </div>
  );
}
