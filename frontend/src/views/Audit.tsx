import { useState } from 'react';
import { Download, ShieldCheck, ShieldX } from 'lucide-react';
import { auditApi } from '../api';
import type { AuditEntry, AuditVerify } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, Input, Select, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { formatDateTime } from '../utils/format';

function shortHash(value: string): string {
  return `${value.slice(0, 10)}…${value.slice(-6)}`;
}

export function Audit() {
  const { toast } = useToast();
  const [action, setAction] = useState('');
  const [actor, setActor] = useState('');
  const [entityType, setEntityType] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [preset, setPreset] = useState('');

  const applyPreset = (value: string) => {
    setPreset(value);
    const now = new Date();
    const from = new Date(now);
    if (value === '24h') from.setDate(now.getDate() - 1);
    else if (value === '7d') from.setDate(now.getDate() - 7);
    else if (value === '30d') from.setDate(now.getDate() - 30);
    else {
      setDateFrom('');
      setDateTo('');
      return;
    }
    setDateFrom(from.toISOString().slice(0, 10));
    setDateTo(now.toISOString().slice(0, 10));
  };

  const list = useAsync(
    () =>
      auditApi.list({
        action: action || undefined,
        actor: actor || undefined,
        entity_type: entityType || undefined,
        date_from: dateFrom ? new Date(dateFrom).toISOString() : undefined,
        date_to: dateTo ? new Date(`${dateTo}T23:59:59`).toISOString() : undefined,
        limit: 200,
      }),
    [action, actor, entityType, dateFrom, dateTo],
  );

  const runVerify = async () => {
    setVerifying(true);
    try {
      setVerify(await auditApi.verify());
    } catch (err) {
      toast('error', 'Verification failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setVerifying(false);
    }
  };

  const columns: Column<AuditEntry>[] = [
    { key: 'id', header: 'ID', sortValue: (row) => row.id, render: (row) => <span className="font-mono text-xs text-slate-500 dark:text-slate-400">#{row.id}</span> },
    { key: 'created', header: 'When', sortValue: (row) => row.created_at ?? '', render: (row) => (row.created_at ? formatDateTime(row.created_at) : '—') },
    { key: 'actor', header: 'Actor', sortValue: (row) => row.actor, render: (row) => <span className="font-medium">{row.actor}</span> },
    { key: 'action', header: 'Action', sortValue: (row) => row.action, render: (row) => <Badge tone="indigo">{row.action}</Badge> },
    { key: 'entity', header: 'Entity', sortValue: (row) => `${row.entity_type}:${row.entity_id}`, render: (row) => <span className="font-mono text-xs">{row.entity_type}#{row.entity_id}</span> },
    { key: 'ip', header: 'IP', sortValue: (row) => row.ip_address ?? '', render: (row) => row.ip_address ?? '—' },
    { key: 'hash', header: 'Hash', sortValue: (row) => row.hash, render: (row) => <span className="font-mono text-xs text-slate-500 dark:text-slate-400" title={row.hash}>{shortHash(row.hash)}</span> },
  ];

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Audit log</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Append-only, hash-chained record of every write.</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" icon={<ShieldCheck className="h-4 w-4" />} loading={verifying} onClick={() => void runVerify()}>
            Verify chain
          </Button>
          <Button variant="secondary" icon={<Download className="h-4 w-4" />} onClick={() => auditApi.exportCsv()}>
            Export CSV
          </Button>
        </div>
      </div>

      {verify ? (
        <div
          className={`flex items-center gap-3 rounded-xl border px-4 py-3 ${
            verify.ok
              ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-200'
              : 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200'
          }`}
          role="status"
        >
          {verify.ok ? <ShieldCheck className="h-5 w-5" /> : <ShieldX className="h-5 w-5" />}
          <div>
            <p className="text-sm font-semibold">
              {verify.ok ? 'Chain verified' : `Chain broken at entry #${verify.first_bad_id}`}
            </p>
            <p className="text-sm opacity-80">{verify.checked} entries checked</p>
          </div>
        </div>
      ) : null}

      <Card>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-slate-500 dark:text-slate-400">Quick range:</span>
          {[
            { value: '', label: 'All time' },
            { value: '24h', label: 'Last 24 hours' },
            { value: '7d', label: 'Last 7 days' },
            { value: '30d', label: 'Last 30 days' },
          ].map((option) => (
            <button
              key={option.value || 'all'}
              type="button"
              onClick={() => applyPreset(option.value)}
              className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                preset === option.value
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
              }`}
            >
              {option.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => {
              setAction('');
              setActor('');
              setEntityType('');
              applyPreset('');
            }}
            className="ml-auto text-xs text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
          >
            Clear filters
          </button>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label className="label">Action</label>
            <Input
              value={action}
              onChange={(event) => setAction(event.target.value)}
              placeholder="source.create"
              list="audit-actions"
            />
            <datalist id="audit-actions">
              {[...new Set((list.data?.items ?? []).map((entry) => entry.action))]
                .sort()
                .map((value) => (
                  <option key={value} value={value} />
                ))}
            </datalist>
          </div>
          <div>
            <label className="label">Actor</label>
            <Input value={actor} onChange={(event) => setActor(event.target.value)} placeholder="admin" />
          </div>
          <div>
            <label className="label">Entity type</label>
            <Select value={entityType} onChange={(event) => setEntityType(event.target.value)} aria-label="Entity type">
              <option value="">All types</option>
              {[...new Set((list.data?.items ?? []).map((entry) => entry.entity_type))]
                .sort()
                .map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
            </Select>
          </div>
          <div>
            <label className="label">From</label>
            <Input type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} aria-label="From" />
          </div>
          <div>
            <label className="label">To</label>
            <Input type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} aria-label="To" />
          </div>
        </div>
      </Card>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        emptyTitle="No audit entries match"
        emptyDescription="Adjust the filters above."
      />
    </div>
  );
}
