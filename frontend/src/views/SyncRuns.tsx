import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ExternalLink, Play } from 'lucide-react';
import { sourcesApi, syncsApi } from '../api';
import type { SyncRun } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Button, DataTable, Drawer, PageSkeleton, Select, statusTone, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { formatDateTime } from '../utils/format';

function duration(run: SyncRun): string {
  if (!run.started_at || !run.finished_at) return '—';
  return `${((new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()) / 1000).toFixed(2)}s`;
}

/** Phase O2: ``delta`` / ``full`` land in the run stats as JSON booleans. */
function deltaMode(run: SyncRun): string {
  const stats = run.stats as Record<string, unknown> | undefined;
  const delta = stats?.delta;
  const full = stats?.full;
  if (delta === true || delta === 1) return 'delta';
  if (full === true || full === 1) return 'full';
  return '';
}

function DeltaModeBadge({ run }: { run: SyncRun }) {
  const mode = deltaMode(run);
  if (mode === 'delta') return <Badge tone="emerald" testId={`run-mode-${run.id}`}>Delta</Badge>;
  if (mode === 'full') return <Badge tone="slate" testId={`run-mode-${run.id}`}>Full</Badge>;
  return <span className="text-slate-400">—</span>;
}

export function SyncRuns() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [sourceId, setSourceId] = useState('');
  const [run, setRun] = useState<SyncRun | null>(null);
  const list = useAsync(() => syncsApi.list({ source_id: sourceId ? Number(sourceId) : undefined, limit: 200 }), [sourceId]);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const columns: Column<SyncRun>[] = [
    { key: 'id', header: 'Run', sortValue: (row) => row.id, render: (row) => <span className="font-mono text-xs">#{row.id}</span> },
    {
      key: 'source',
      header: 'Source',
      sortValue: (row) => row.source_id,
      render: (row) => {
        const name = (sources.data?.items ?? []).find((item) => item.id === row.source_id)?.name;
        return (
          <Link to={`/sources/${row.source_id}`} className="link" onClick={(event) => event.stopPropagation()}>
            {name ?? `Source #${row.source_id}`}
          </Link>
        );
      },
    },
    { key: 'status', header: 'Status', sortValue: (row) => row.status, render: (row) => <Badge tone={statusTone(row.status)} dot>{row.status}</Badge> },
    { key: 'trigger', header: 'Trigger', sortValue: (row) => row.trigger, render: (row) => <span className="capitalize">{row.trigger}</span> },
    { key: 'mode', header: 'Mode', sortValue: (row) => deltaMode(row), render: (row) => <DeltaModeBadge run={row} /> },
    { key: 'started', header: 'Started', sortValue: (row) => row.started_at ?? '', render: (row) => (row.started_at ? formatDateTime(row.started_at) : '—') },
    { key: 'duration', header: 'Duration', render: (row) => duration(row) },
    { key: 'seen', header: 'Seen', render: (row) => row.stats?.accounts_seen ?? 0 },
    { key: 'linked', header: 'Linked', render: (row) => row.stats?.accounts_linked ?? 0 },
    {
      key: 'error',
      header: 'Error',
      render: (row) => (row.error ? <span className="max-w-xs truncate text-rose-600 dark:text-rose-400">{row.error}</span> : <span className="text-slate-400">—</span>),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Sync runs</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Every aggregation attempt across all sources.</p>
        </div>
        <Select value={sourceId} onChange={(event) => setSourceId(event.target.value)} className="w-64" aria-label="Filter by source">
          <option value="">All sources</option>
          {(sources.data?.items ?? []).map((item) => (
            <option key={item.id} value={item.id}>{item.name}</option>
          ))}
        </Select>
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        onRowClick={(row) => setRun(row)}
        emptyTitle="No sync runs"
        emptyDescription="Upload a file to a source or press Sync now to start one."
      />

      <Drawer
        open={run !== null}
        title={run ? `Sync run #${run.id}` : ''}
        subtitle={run ? `${run.status} · ${run.trigger} · ${run.started_at ? formatDateTime(run.started_at) : ''}` : undefined}
        onClose={() => setRun(null)}
      >
        {run ? (
          <div className="space-y-5">
            {run.error ? (
              <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300">{run.error}</div>
            ) : null}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {Object.entries(run.stats ?? {}).map(([key, value]) => (
                <div key={key} className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800">
                  <p className="text-[11px] uppercase tracking-wider text-slate-500 dark:text-slate-400">{key.replace(/_/g, ' ')}</p>
                  <p className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-50">{value}</p>
                </div>
              ))}
            </div>
            <div>
              <p className="label">Logs</p>
              <div className="max-h-64 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-200">
                {run.logs.length > 0 ? run.logs.map((line, index) => <div key={index}>{line}</div>) : <span className="text-slate-500">No log lines recorded.</span>}
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" icon={<ExternalLink className="h-4 w-4" />} onClick={() => navigate(`/sources/${run.source_id}`)}>
                Open source
              </Button>
              <Button icon={<Play className="h-4 w-4" />} disabled={!isAdmin} onClick={() => { void sourcesApi.sync(run.source_id).then(() => { toast('success', 'Sync started'); setRun(null); }); }}>
                Run again
              </Button>
            </div>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
