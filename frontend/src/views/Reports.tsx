import { useState } from 'react';
import { Download, Play, Plus } from 'lucide-react';
import { reportsApi } from '../api';
import type { ReportRegistryItem, ReportRun, ScheduledReport } from '../api/types';
import { useAsync } from '../hooks/useAsync';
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
  Select,
  Toggle,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';

const CADENCE_LABEL: Record<string, string> = {
  daily: 'Daily',
  weekly: 'Weekly',
  monthly: 'Monthly',
};

interface ScheduleForm {
  report_key: string;
  name: string;
  cadence: 'daily' | 'weekly' | 'monthly';
  weekday: number;
  day_of_month: number;
  time_of_day: string;
  extra_recipients: string;
  is_active: boolean;
}

const EMPTY: ScheduleForm = {
  report_key: '',
  name: '',
  cadence: 'daily',
  weekday: 0,
  day_of_month: 1,
  time_of_day: '08:00',
  extra_recipients: '',
  is_active: true,
};

function fmt(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function Reports() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<ScheduledReport | null>(null);
  const [form, setForm] = useState<ScheduleForm>(EMPTY);
  const [saving, setSaving] = useState(false);
  const registry = useAsync(() => reportsApi.list(), []);
  const schedules = useAsync(() => reportsApi.schedules(), []);
  const runs = useAsync(() => reportsApi.runs({ limit: 50 }), []);

  const openCreate = () => {
    setEditing(null);
    setForm({ ...EMPTY, report_key: registry.data?.[0]?.key ?? '' });
    setShowForm(true);
  };

  const openEdit = (schedule: ScheduledReport) => {
    setEditing(schedule);
    setForm({
      report_key: schedule.report_key,
      name: schedule.name,
      cadence: schedule.cadence,
      weekday: schedule.weekday ?? 0,
      day_of_month: schedule.day_of_month ?? 1,
      time_of_day: schedule.time_of_day,
      extra_recipients: (schedule.extra_recipients ?? []).join(', '),
      is_active: schedule.is_active,
    });
    setShowForm(true);
  };

  const save = async () => {
    if (!form.name.trim() || !form.report_key) {
      toast('error', 'A name and report are required');
      return;
    }
    setSaving(true);
    const body = {
      report_key: form.report_key,
      name: form.name,
      cadence: form.cadence,
      weekday: form.cadence === 'weekly' ? form.weekday : null,
      day_of_month: form.cadence === 'monthly' ? form.day_of_month : null,
      time_of_day: form.time_of_day,
      recipient_user_ids: [],
      extra_recipients: form.extra_recipients
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
      is_active: form.is_active,
    };
    try {
      if (editing) {
        await reportsApi.updateSchedule(editing.id, body);
        toast('success', 'Schedule updated');
      } else {
        await reportsApi.createSchedule(body);
        toast('success', 'Schedule created');
      }
      setShowForm(false);
      await schedules.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not save schedule');
    } finally {
      setSaving(false);
    }
  };

  const remove = async (schedule: ScheduledReport) => {
    if (!window.confirm(`Delete schedule "${schedule.name}"?`)) return;
    try {
      await reportsApi.deleteSchedule(schedule.id);
      toast('success', 'Schedule deleted');
      await schedules.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not delete schedule');
    }
  };

  const exportNow = async (key: string) => {
    try {
      await reportsApi.export(key);
      toast('success', 'Report generated');
      await runs.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not generate report');
    }
  };

  const runSchedule = async (schedule: ScheduledReport) => {
    try {
      await reportsApi.runSchedule(schedule.id);
      toast('success', 'Report run queued');
      await runs.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not run schedule');
    }
  };

  const scheduleColumns: Column<ScheduledReport>[] = [
    { key: 'name', header: 'Name', sortValue: (row) => row.name, render: (row) => <span className="font-medium text-slate-800 dark:text-slate-200">{row.name}</span> },
    { key: 'report_key', header: 'Report', sortValue: (row) => row.report_key, render: (row) => registry.data?.find((item) => item.key === row.report_key)?.name ?? row.report_key },
    { key: 'cadence', header: 'Cadence', sortValue: (row) => row.cadence, render: (row) => CADENCE_LABEL[row.cadence] ?? row.cadence },
    { key: 'time_of_day', header: 'At', sortValue: (row) => row.time_of_day },
    { key: 'next_run_at', header: 'Next run', sortValue: (row) => row.next_run_at ?? '', render: (row) => fmt(row.next_run_at) },
    {
      key: 'is_active',
      header: 'Status',
      render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Disabled</Badge>),
    },
    ...(isAdmin
      ? [
          {
            key: 'actions',
            header: '',
            render: (row: ScheduledReport) => (
              <div className="flex items-center justify-end gap-2" onClick={(event) => event.stopPropagation()}>
                <Button variant="ghost" onClick={() => void runSchedule(row)} icon={<Play className="h-4 w-4" />}>
                  Run
                </Button>
                <Button variant="ghost" onClick={() => void remove(row)}>
                  Delete
                </Button>
              </div>
            ),
          },
        ]
      : []),
  ];

  const registryColumns: Column<ReportRegistryItem>[] = [
    { key: 'name', header: 'Report', sortValue: (row) => row.name, render: (row) => <span className="font-medium text-slate-800 dark:text-slate-200">{row.name}</span> },
    { key: 'description', header: 'Description', render: (row) => <span className="text-slate-500 dark:text-slate-400">{row.description}</span> },
  ];

  const runColumns: Column<ReportRun>[] = [
    { key: 'id', header: 'Run', render: (row) => <span className="font-mono text-xs">#{row.id}</span> },
    { key: 'report_key', header: 'Report', sortValue: (row) => row.report_key, render: (row) => registry.data?.find((item) => item.key === row.report_key)?.name ?? row.report_key },
    { key: 'status', header: 'Status', render: (row) => <Badge tone={row.status === 'completed' ? 'emerald' : row.status === 'failed' ? 'rose' : 'slate'}>{row.status}</Badge> },
    { key: 'row_count', header: 'Rows', sortValue: (row) => row.row_count },
    { key: 'created_at', header: 'Generated', sortValue: (row) => row.created_at ?? '', render: (row) => fmt(row.created_at) },
    {
      key: 'download',
      header: '',
      render: (row) =>
        row.status === 'completed' ? (
          <a href={reportsApi.downloadUrl(row.id)} className="link inline-flex items-center gap-1 text-sm" onClick={(event) => event.stopPropagation()}>
            <Download className="h-3.5 w-3.5" /> CSV
          </a>
        ) : (
          <span className="text-slate-400">—</span>
        ),
    },
  ];

  if (registry.loading && !registry.data) return <PageSkeleton />;

  return (
    <div className="animate-fade-in space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Reports</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Built-in governance reports, exportable on demand or on a schedule.</p>
        </div>
        {isAdmin ? (
          <Button onClick={openCreate} icon={<Plus className="h-4 w-4" />}>
            New schedule
          </Button>
        ) : null}
      </div>

      <Card title="Scheduled reports" description="Delivered by email with a link to the report.">
        <DataTable
          columns={scheduleColumns}
          rows={schedules.data?.items ?? []}
          rowKey={(row) => row.id}
          onRowClick={(row) => {
            if (isAdmin) openEdit(row);
          }}
          emptyTitle="No scheduled reports"
          emptyDescription="Schedule a report to be generated and emailed on a cadence."
          emptyAction={isAdmin ? <Button onClick={openCreate}>New schedule</Button> : undefined}
        />
        {isAdmin && schedules.data && schedules.data.total > 0 ? (
          <div className="flex justify-end gap-2 border-t border-slate-100 px-4 py-3 dark:border-slate-800">
            <span className="mr-auto self-center text-xs text-slate-400">Click a row to edit.</span>
          </div>
        ) : null}
      </Card>

      <Card title="Built-in reports" description="Generate any report on demand.">
        <DataTable
          columns={registryColumns}
          rows={registry.data ?? []}
          rowKey={(row) => row.key}
          emptyTitle="No reports available"
        />
        {isAdmin ? (
          <div className="flex flex-wrap gap-2 border-t border-slate-100 px-4 py-3 dark:border-slate-800">
            {(registry.data ?? []).map((item) => (
              <Button key={item.key} variant="secondary" onClick={() => void exportNow(item.key)} icon={<Play className="h-4 w-4" />}>
                Export {item.name}
              </Button>
            ))}
          </div>
        ) : null}
      </Card>

      <Card title="Run history" description="Recently generated reports and downloads.">
        <DataTable
          columns={runColumns}
          rows={runs.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={runs.loading}
          emptyTitle="No report runs yet"
          emptyDescription="Export a report or wait for a schedule to fire."
        />
      </Card>

      <Modal
        open={showForm}
        title={editing ? 'Edit schedule' : 'New schedule'}
        description="Deliver a report to one or more recipients on a cadence."
        onClose={() => setShowForm(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setShowForm(false)}>
              Cancel
            </Button>
            <Button onClick={() => void save()} loading={saving}>
              {editing ? 'Save changes' : 'Create schedule'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Report">
            <Select value={form.report_key} onChange={(event) => setForm({ ...form, report_key: event.target.value })}>
              {(registry.data ?? []).map((item) => (
                <option key={item.key} value={item.key}>
                  {item.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Name">
            <Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="Weekly access review" />
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Cadence">
              <Select value={form.cadence} onChange={(event) => setForm({ ...form, cadence: event.target.value as ScheduleForm['cadence'] })}>
                <option value="daily">Daily</option>
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
              </Select>
            </Field>
            <Field label="Time of day">
              <Input type="time" value={form.time_of_day} onChange={(event) => setForm({ ...form, time_of_day: event.target.value })} />
            </Field>
            {form.cadence === 'weekly' ? (
              <Field label="Weekday">
                <Select value={form.weekday} onChange={(event) => setForm({ ...form, weekday: Number(event.target.value) })}>
                  <option value={0}>Monday</option>
                  <option value={1}>Tuesday</option>
                  <option value={2}>Wednesday</option>
                  <option value={3}>Thursday</option>
                  <option value={4}>Friday</option>
                  <option value={5}>Saturday</option>
                  <option value={6}>Sunday</option>
                </Select>
              </Field>
            ) : null}
            {form.cadence === 'monthly' ? (
              <Field label="Day of month">
                <Input type="number" min={1} max={28} value={form.day_of_month} onChange={(event) => setForm({ ...form, day_of_month: Number(event.target.value) })} />
              </Field>
            ) : null}
          </div>
          <Field label="Recipients" hint="Comma-separated email addresses.">
            <Input value={form.extra_recipients} onChange={(event) => setForm({ ...form, extra_recipients: event.target.value })} placeholder="alice@example.com, bob@example.com" />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <Toggle checked={form.is_active} onChange={(checked) => setForm({ ...form, is_active: checked })} label="Active" />
            <span>Active</span>
          </label>
        </div>
      </Modal>
    </div>
  );
}
