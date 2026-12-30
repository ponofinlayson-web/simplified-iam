import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { CalendarClock, ClipboardCheck, Clock, Download, Hourglass, ShieldCheck, XCircle } from 'lucide-react';
import { requestsApi } from '../api';
import type { RequestListRow, RequestStats, SavedView } from '../api/types';
import { errorMessage, useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, Input, PageSkeleton, Stat, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { RequestDetailDrawer } from '../components/requests/RequestDetailDrawer';
import { REQUEST_STATUS_LABEL, RequestStatusBadge, deadlineText, roleLabel } from '../components/requests/parts';
import { BulkBar } from '../components/BulkBar';
import { SavedViewsMenu } from '../components/SavedViewsMenu';
import { formatDateTime } from '../utils/format';

const STATUSES = Object.entries(REQUEST_STATUS_LABEL);

export function AccessRequests() {
  const navigate = useNavigate();
  const { toast } = useToast();
  const { id } = useParams<{ id: string }>();
  const [status, setStatus] = useState('');
  const [query, setQuery] = useState('');
  const [needsOverride, setNeedsOverride] = useState(false);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const limit = 25;

  const list = useAsync(
    () => requestsApi.list({ status: status || undefined, q: query.trim() || undefined, needs_override: needsOverride || undefined, limit, offset }),
    [status, query, needsOverride, offset],
  );
  const stats = useAsync(() => requestsApi.stats(), [list.data]);

  useEffect(() => {
    if (id) void list.reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const reload = useCallback(() => void list.reload(), [list]);
  const rows = list.data?.items ?? [];
  const total = list.data?.total ?? 0;

  const savedViewFilters = {
    status: status || null,
    q: query.trim() || null,
    needs_override: needsOverride || null,
  };

  const applySavedView = (view: SavedView) => {
    const filters = view.filters ?? {};
    setStatus(typeof filters.status === 'string' ? filters.status : '');
    setQuery(typeof filters.q === 'string' ? filters.q : '');
    setNeedsOverride(Boolean(filters.needs_override));
    setOffset(0);
  };

  const bulkCancel = async () => {
    const ids = [...selected];
    if (ids.length === 0) return;
    setBulkBusy(true);
    try {
      const result = await requestsApi.bulkCancel(ids);
      setSelected(new Set());
      await list.reload();
      toast('success', 'Bulk cancel', `${result.done.length} cancelled${result.failed.length ? `, ${result.failed.length} failed` : ''}`);
    } catch (error) {
      toast('error', 'Bulk cancel failed', errorMessage(error));
    } finally {
      setBulkBusy(false);
    }
  };

  const columns: Column<RequestListRow>[] = [
    {
      key: 'profile',
      header: 'Request',
      sortValue: (row) => row.created_at,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-900 dark:text-slate-100">{row.profile_name ?? `Profile #${row.access_profile_id}`}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            #{row.id} · {row.source_name ?? `Source #${row.source_id}`}
            {row.justification ? ` · ${row.justification}` : ''}
          </p>
          {deadlineText(row) ? (
            <p className="text-xs text-violet-600 dark:text-violet-400" data-testid="admin-request-deadline">
              {deadlineText(row)}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      key: 'recipient',
      header: 'For',
      render: (row) => (
        <div>
          <Link to={`/identities/${row.identity_id}`} className="font-medium text-slate-800 hover:underline dark:text-slate-200" onClick={(event) => event.stopPropagation()}>
            {row.identity_name ?? row.identity_username ?? `Identity #${row.identity_id}`}
          </Link>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            by {row.requested_by}
            {row.on_behalf ? ' (on behalf)' : ''}
          </p>
        </div>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortValue: (row) => row.status,
      render: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <RequestStatusBadge status={row.status} testId="admin-request-status" />
          {row.needs_override ? <Badge tone="amber">Override</Badge> : null}
        </div>
      ),
    },
    {
      key: 'approvals',
      header: 'Approvals',
      render: (row) =>
        row.pending_approvals > 0 ? (
          <Badge tone="sky">{row.pending_approvals} open</Badge>
        ) : row.status === 'fulfilled' ? (
          <Badge tone="emerald">Granted</Badge>
        ) : (
          <span className="text-xs text-slate-400">—</span>
        ),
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
  const s = (stats.data ?? { open: 0, pending_override: 0, awaiting_fulfilment: 0, fulfilled_30d: 0, rejected_30d: 0, scheduled: 0, expiring_30d: 0 }) as RequestStats;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Access requests</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Every access request across sources, with its approvals, overrides and grant task.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SavedViewsMenu
            page="requests"
            filters={savedViewFilters}
            columns={columns.map((column) => column.key)}
            sort={null}
            onApply={applySavedView}
          />
          <a
            href={requestsApi.exportCsvUrl({ status: status || undefined, q: query.trim() || undefined })}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
            data-testid="requests-export"
          >
            <Download className="h-4 w-4" /> Export CSV
          </a>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-7">
        <Stat reserveLabelLines={2} label="Open" value={s.open} icon={<ClipboardCheck className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Waiting for override" value={s.pending_override} tone="amber" icon={<ShieldCheck className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Awaiting grant" value={s.awaiting_fulfilment} tone="sky" icon={<Hourglass className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Scheduled" value={s.scheduled} tone="violet" icon={<CalendarClock className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Expiring 30 d" value={s.expiring_30d} tone="sky" icon={<Clock className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Fulfilled 30 d" value={s.fulfilled_30d} tone="emerald" icon={<ClipboardCheck className="h-5 w-5" />} />
        <Stat reserveLabelLines={2} label="Rejected 30 d" value={s.rejected_30d} tone="rose" icon={<XCircle className="h-5 w-5" />} />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Input value={query} onChange={(event) => { setQuery(event.target.value); setOffset(0); }} placeholder="Filter by person or profile…" className="max-w-xs" />
        <select
          value={status}
          onChange={(event) => { setStatus(event.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
          aria-label="Status"
        >
          <option value="">All statuses</option>
          {STATUSES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            checked={needsOverride}
            onChange={(event) => { setNeedsOverride(event.target.checked); setOffset(0); }}
          />
          Needs override only
        </label>
        <span className="ml-auto text-xs text-slate-500 dark:text-slate-400">{total} request{total === 1 ? '' : 's'}</span>
      </div>

      {selected.size > 0 ? (
        <BulkBar count={selected.size} onClear={() => setSelected(new Set())}>
          <button type="button" className="btn-secondary" disabled={bulkBusy} onClick={() => void bulkCancel()} data-testid="bulk-cancel">
            Cancel selected
          </button>
        </BulkBar>
      ) : null}

      <Card padded={false}>
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          selectable
          selected={selected}
          onSelectionChange={(next) => setSelected(new Set([...next].map(Number)))}
          onRowClick={(row) => navigate(`/requests/${row.id}`)}
          loading={list.loading}
          emptyTitle="No access requests"
          emptyDescription="Requests appear here as soon as someone asks for a profile."
        />
      </Card>
      {list.error ? <p className="text-sm text-rose-600 dark:text-rose-400">{errorMessage(list.error)}</p> : null}
      {total > limit ? (
        <div className="flex items-center justify-end gap-2 text-sm">
          <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
            Previous
          </Button>
          <span className="text-xs text-slate-500">
            {offset + 1}–{Math.min(offset + limit, total)} of {total}
          </span>
          <Button variant="ghost" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>
            Next
          </Button>
        </div>
      ) : null}

      <RequestDetailDrawer requestId={id ? Number(id) : null} onClose={() => navigate('/requests')} onChanged={reload} />
    </div>
  );
}

export { roleLabel };
