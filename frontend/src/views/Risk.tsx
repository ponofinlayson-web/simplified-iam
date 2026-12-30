import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Download, RefreshCw, Settings2 } from 'lucide-react';
import { riskApi } from '../api';
import type { RiskIdentity } from '../api/types';
import { useAsync, errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  Card,
  DataTable,
  Field,
  Input,
  Modal,
  PageSkeleton,
  ProgressBar,
  Select,
  Stat,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';

const LEVEL_TONE: Record<string, 'rose' | 'amber' | 'emerald' | 'slate'> = {
  high: 'rose',
  medium: 'amber',
  low: 'emerald',
  none: 'slate',
};

const SIGNAL_SEVERITY_TONE: Record<string, 'rose' | 'amber' | 'emerald' | 'slate'> = {
  high: 'rose',
  medium: 'amber',
  low: 'slate',
};

function SettingsModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const { toast } = useToast();
  const [medium, setMedium] = useState(25);
  const [high, setHigh] = useState(50);
  const [dormant, setDormant] = useState(90);
  const [count, setCount] = useState(5);
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    try {
      await riskApi.updateSettings({
        medium_threshold: medium,
        high_threshold: high,
        dormant_after_days: dormant,
        privileged_count_threshold: count,
      });
      toast('success', 'Risk settings saved and re-evaluated');
      onSaved();
      onClose();
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Risk settings" description="Thresholds, weights and signal toggles for the risk engine." size="lg" footer={
      <div className="flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button onClick={save} loading={saving} data-testid="risk-settings-save">Save settings</Button>
      </div>
    }>
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-4">
          <Field label="Medium threshold">
            <Input type="number" value={medium} onChange={(e) => setMedium(Number(e.target.value))} data-testid="risk-medium" />
          </Field>
          <Field label="High threshold">
            <Input type="number" value={high} onChange={(e) => setHigh(Number(e.target.value))} data-testid="risk-high" />
          </Field>
          <Field label="Dormant after (days)">
            <Input type="number" value={dormant} onChange={(e) => setDormant(Number(e.target.value))} />
          </Field>
          <Field label="Privileged count threshold">
            <Input type="number" value={count} onChange={(e) => setCount(Number(e.target.value))} />
          </Field>
        </div>
        <p className="text-xs text-slate-500">Saving re-evaluates every identity so the list reflects the new thresholds.</p>
      </div>
    </Modal>
  );
}

export function Risk() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [level, setLevel] = useState('');
  const [signal, setSignal] = useState('');
  const [department, setDepartment] = useState('');
  const [minScore, setMinScore] = useState('');
  const [q, setQ] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);

  const summary = useAsync(() => riskApi.summary(), []);
  const list = useAsync(
    () =>
      riskApi.list({
        level: level || undefined,
        signal: signal || undefined,
        department: department || undefined,
        min_score: minScore ? Number(minScore) : undefined,
        q: q || undefined,
        limit: 200,
      }),
    [level, signal, department, minScore, q],
  );

  const evaluate = async () => {
    try {
      await riskApi.evaluate();
      toast('success', 'Risk evaluated');
      await list.reload();
      await summary.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<RiskIdentity>[] = [
    {
      key: 'identity',
      header: 'Identity',
      sortValue: (row) => row.display_name ?? row.username,
      render: (row) => (
        <Link to={`/identities/${row.id}`} className="link font-medium" onClick={(e) => e.stopPropagation()}>
          {row.display_name ?? row.username}
        </Link>
      ),
    },
    {
      key: 'score',
      header: 'Score',
      sortValue: (row) => row.risk_score,
      render: (row) => <span className="font-mono font-semibold">{row.risk_score}</span>,
    },
    {
      key: 'level',
      header: 'Level',
      sortValue: (row) => row.risk_level,
      render: (row) => <Badge tone={LEVEL_TONE[row.risk_level] ?? 'slate'}>{row.risk_level}</Badge>,
    },
    {
      key: 'signals',
      header: 'Signals',
      render: (row) => (
        <span className="flex flex-wrap gap-1">
          {row.signals.map((s) => (
            <span key={s.signal} title={JSON.stringify(s.details)}>
              <Badge tone={SIGNAL_SEVERITY_TONE[s.severity] ?? 'slate'}>{s.label ?? s.signal}</Badge>
            </span>
          ))}
        </span>
      ),
    },
    { key: 'department', header: 'Department', sortValue: (row) => row.department ?? '', render: (row) => row.department ?? '—' },
    { key: 'lifecycle', header: 'Lifecycle', sortValue: (row) => row.lifecycle_state ?? '', render: (row) => <span className="capitalize">{row.lifecycle_state}</span> },
    {
      key: 'account_type',
      header: 'Account',
      sortValue: (row) => row.account_type,
      render: (row) => (row.account_type === 'service' ? <Badge tone="violet">service</Badge> : <span className="text-slate-500 dark:text-slate-400">person</span>),
    },
  ];

  const totalSignals = Object.values(summary.data?.by_signal ?? {}).reduce((a, b) => a + b, 0);

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Identity risk</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Signals from dormant, privileged, service and leaver access.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" icon={<RefreshCw className="h-4 w-4" />} onClick={evaluate} data-testid="risk-evaluate">
            Evaluate now
          </Button>
          {isAdmin ? (
            <Button variant="secondary" icon={<Settings2 className="h-4 w-4" />} onClick={() => setSettingsOpen(true)} data-testid="risk-settings">
              Settings
            </Button>
          ) : null}
          <a href={riskApi.exportUrl({ level: level || undefined, signal: signal || undefined, department: department || undefined, min_score: minScore || undefined, q: q || undefined })} download>
            <Button variant="secondary" icon={<Download className="h-4 w-4" />}>CSV</Button>
          </a>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-4">
        <Stat label="High-risk identities" value={summary.data?.high ?? 0} tone="rose" testId="risk-high-count" />
        <Stat label="Medium-risk identities" value={summary.data?.medium ?? 0} tone="amber" testId="risk-medium-count" />
        <Stat label="Low-risk identities" value={summary.data?.low ?? 0} tone="emerald" testId="risk-low-count" />
      </div>

      <Card title="Signals" description="Active signals across all identities.">
        <div className="space-y-3">
          {Object.entries(summary.data?.by_signal ?? {}).map(([key, count]) => (
            <div key={key} className="flex items-center gap-3">
              <span className="w-52 text-sm text-slate-600 dark:text-slate-300">{summary.data?.labels[key] ?? key}</span>
              <ProgressBar percent={totalSignals ? (count / totalSignals) * 100 : 0} className="flex-1" />
              <span className="w-10 text-right font-mono text-sm">{count}</span>
            </div>
          ))}
          {totalSignals === 0 ? <p className="text-sm text-slate-500 dark:text-slate-400">No active signals.</p> : null}
        </div>
      </Card>

      <div className="flex flex-wrap gap-3">
        <Select value={level} onChange={(e) => setLevel(e.target.value)} className="w-36" aria-label="Filter by risk level">
          <option value="">All levels</option>
          <option value="none">None</option>
          <option value="low">Low</option>
          <option value="medium">Medium</option>
          <option value="high">High</option>
        </Select>
        <Select value={signal} onChange={(e) => setSignal(e.target.value)} className="w-48" aria-label="Filter by risk signal">
          <option value="">All signals</option>
          {Object.entries(summary.data?.labels ?? {}).map(([key, label]) => (
            <option key={key} value={key}>{label}</option>
          ))}
        </Select>
        <Input placeholder="Department" value={department} onChange={(e) => setDepartment(e.target.value)} className="w-40" />
        <Input placeholder="Min score" type="number" value={minScore} onChange={(e) => setMinScore(e.target.value)} className="w-28" />
        <Input placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} className="w-56" />
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        onRowClick={(row) => { window.location.href = `/identities/${row.id}`; }}
        emptyTitle="No risk"
        emptyDescription="When a signal fires, the identity appears here."
      />

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} onSaved={() => { list.reload(); summary.reload(); }} />
    </div>
  );
}
