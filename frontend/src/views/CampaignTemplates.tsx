import { useMemo, useState } from 'react';
import { Play, Plus } from 'lucide-react';
import { campaignTemplatesApi, sourcesApi } from '../api';
import type { CampaignTemplate, CampaignTemplateRun, Source } from '../api/types';
import { useAsync } from '../hooks/useAsync';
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
  Toggle,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';
import { IdentitySelect } from '../components/governance/RoutingCard';

const RECURRENCE_LABEL: Record<string, string> = {
  none: 'One-off',
  weekly: 'Weekly',
  monthly: 'Monthly',
  quarterly: 'Quarterly',
  yearly: 'Yearly',
};

const ON_DUE_LABEL: Record<string, string> = {
  none: 'Keep pending',
  auto_approve: 'Auto-approve',
  escalate: 'Escalate',
};

interface TemplateForm {
  name: string;
  description: string;
  all_sources: boolean;
  source_ids: number[];
  entitlement_types: string;
  reviewer_mode: 'fixed' | 'manager';
  reviewer_identity_id: number | null;
  fallback_reviewer_identity_id: number | null;
  due_in_days: number;
  reminder_days_before: string;
  on_due: 'none' | 'auto_approve' | 'escalate';
  recurrence: 'none' | 'weekly' | 'monthly' | 'quarterly' | 'yearly';
  recurrence_day: number | null;
  start_enabled: boolean;
  is_active: boolean;
}

const EMPTY: TemplateForm = {
  name: '',
  description: '',
  all_sources: true,
  source_ids: [],
  entitlement_types: '',
  reviewer_mode: 'fixed',
  reviewer_identity_id: null,
  fallback_reviewer_identity_id: null,
  due_in_days: 14,
  reminder_days_before: '3,1',
  on_due: 'none',
  recurrence: 'none',
  recurrence_day: null,
  start_enabled: true,
  is_active: true,
};

function fmt(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export function CampaignTemplates() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<CampaignTemplate | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<TemplateForm>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState<CampaignTemplate | null>(null);
  const list = useAsync(() => campaignTemplatesApi.list(), []);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY);
    setShowForm(true);
  };

  const openEdit = (template: CampaignTemplate) => {
    setEditing(template);
    setForm({
      name: template.name,
      description: template.description ?? '',
      all_sources: template.scope.all_sources !== false,
      source_ids: template.scope.source_ids ?? [],
      entitlement_types: (template.scope.entitlement_types ?? []).join(', '),
      reviewer_mode: template.reviewer_mode,
      reviewer_identity_id: template.reviewer_identity_id,
      fallback_reviewer_identity_id: template.fallback_reviewer_identity_id,
      due_in_days: template.due_in_days,
      reminder_days_before: (template.reminder_days_before ?? []).join(','),
      on_due: template.on_due,
      recurrence: template.recurrence,
      recurrence_day: template.recurrence_day,
      start_enabled: template.start_enabled,
      is_active: template.is_active,
    });
    setShowForm(true);
  };

  const reminderDays = useMemo(
    () =>
      form.reminder_days_before
        .split(',')
        .map((item) => Number(item.trim()))
        .filter((n) => Number.isFinite(n) && n >= 0),
    [form.reminder_days_before],
  );

  const payload = () => ({
    name: form.name,
    description: form.description || null,
    scope: {
      all_sources: form.all_sources,
      source_ids: form.all_sources ? [] : form.source_ids,
      entitlement_types: form.entitlement_types
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    },
    reviewer_mode: form.reviewer_mode,
    reviewer_identity_id: form.reviewer_mode === 'fixed' ? form.reviewer_identity_id : null,
    fallback_reviewer_identity_id: form.fallback_reviewer_identity_id,
    due_in_days: form.due_in_days,
    reminder_days_before: reminderDays,
    on_due: form.on_due,
    recurrence: form.recurrence,
    recurrence_day: form.recurrence_day,
    start_enabled: form.start_enabled,
    is_active: form.is_active,
  });

  const save = async () => {
    if (!form.name.trim()) {
      toast('error', 'A name is required');
      return;
    }
    setSaving(true);
    try {
      if (editing) {
        await campaignTemplatesApi.update(editing.id, payload());
        toast('success', 'Template updated');
      } else {
        await campaignTemplatesApi.create(payload());
        toast('success', 'Template created');
      }
      setShowForm(false);
      await list.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not save template');
    } finally {
      setSaving(false);
    }
  };

  const runNow = async (template: CampaignTemplate) => {
    try {
      await campaignTemplatesApi.run(template.id);
      toast('success', 'Template run started');
      await list.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not run template');
    }
  };

  const remove = async (template: CampaignTemplate) => {
    if (!window.confirm(`Delete template "${template.name}"?`)) return;
    try {
      await campaignTemplatesApi.remove(template.id);
      toast('success', 'Template deleted');
      setSelected(null);
      await list.reload();
    } catch (error) {
      toast('error', error instanceof Error ? error.message : 'Could not delete template');
    }
  };

  const columns: Column<CampaignTemplate>[] = [
    { key: 'name', header: 'Template', sortValue: (row) => row.name, render: (row) => <span className="font-medium text-slate-800 dark:text-slate-200">{row.name}</span> },
    { key: 'recurrence', header: 'Recurrence', sortValue: (row) => row.recurrence, render: (row) => RECURRENCE_LABEL[row.recurrence] ?? row.recurrence },
    { key: 'reviewer_mode', header: 'Reviewer', sortValue: (row) => row.reviewer_mode, render: (row) => (row.reviewer_mode === 'manager' ? 'Manager' : row.reviewer_name ?? `#${row.reviewer_identity_id}`) },
    { key: 'on_due', header: 'On due', sortValue: (row) => row.on_due, render: (row) => ON_DUE_LABEL[row.on_due] ?? row.on_due },
    { key: 'next_run_at', header: 'Next run', sortValue: (row) => row.next_run_at ?? '', render: (row) => fmt(row.next_run_at) },
    {
      key: 'is_active',
      header: 'Status',
      sortValue: (row) => (row.is_active ? 1 : 0),
      render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Disabled</Badge>),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="animate-fade-in space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Campaign templates</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Reusable certification campaigns with recurrence, manager grouping and due-date actions.
          </p>
        </div>
        {isAdmin ? (
          <Button onClick={openCreate} icon={<Plus className="h-4 w-4" />}>
            New template
          </Button>
        ) : null}
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        rowKey={(row) => row.id}
        onRowClick={(row) => setSelected(row)}
        emptyTitle="No campaign templates"
        emptyDescription="Create a template to schedule recurring certification campaigns."
        emptyAction={isAdmin ? <Button onClick={openCreate}>New template</Button> : undefined}
      />

      <Modal
        open={showForm}
        title={editing ? 'Edit template' : 'New template'}
        description="Define who reviews what, and how often the campaign repeats."
        onClose={() => setShowForm(false)}
        size="lg"
        footer={
          <>
            <Button variant="secondary" onClick={() => setShowForm(false)}>
              Cancel
            </Button>
            <Button onClick={() => void save()} loading={saving}>
              {editing ? 'Save changes' : 'Create template'}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="Quarterly access review" />
          </Field>
          <Field label="Description">
            <Textarea value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} rows={2} />
          </Field>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Reviewer">
              <Select value={form.reviewer_mode} onChange={(event) => setForm({ ...form, reviewer_mode: event.target.value as 'fixed' | 'manager' })}>
                <option value="fixed">Fixed reviewer</option>
                <option value="manager">Each identity's manager</option>
              </Select>
            </Field>
            {form.reviewer_mode === 'fixed' ? (
              <Field label="Reviewer identity">
                <IdentitySelect value={form.reviewer_identity_id} onChange={(id) => setForm({ ...form, reviewer_identity_id: id })} placeholder="Pick a reviewer" />
              </Field>
            ) : (
              <Field label="Fallback reviewer" hint="For identities without a manager.">
                <IdentitySelect value={form.fallback_reviewer_identity_id} onChange={(id) => setForm({ ...form, fallback_reviewer_identity_id: id })} placeholder="None" />
              </Field>
            )}
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Recurrence">
              <Select value={form.recurrence} onChange={(event) => setForm({ ...form, recurrence: event.target.value as TemplateForm['recurrence'] })}>
                <option value="none">One-off</option>
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
                <option value="quarterly">Quarterly</option>
                <option value="yearly">Yearly</option>
              </Select>
            </Field>
            {(form.recurrence === 'monthly' || form.recurrence === 'quarterly') ? (
              <Field label="Day of month">
                <Input type="number" min={1} max={28} value={form.recurrence_day ?? ''} onChange={(event) => setForm({ ...form, recurrence_day: event.target.value ? Number(event.target.value) : null })} />
              </Field>
            ) : null}
            <Field label="Due in (days)">
              <Input type="number" min={0} max={365} value={form.due_in_days} onChange={(event) => setForm({ ...form, due_in_days: Number(event.target.value) })} />
            </Field>
            <Field label="Reminder days before" hint="Comma-separated, e.g. 3,1">
              <Input value={form.reminder_days_before} onChange={(event) => setForm({ ...form, reminder_days_before: event.target.value })} />
            </Field>
          </div>

          <Field label="On due date">
            <Select value={form.on_due} onChange={(event) => setForm({ ...form, on_due: event.target.value as TemplateForm['on_due'] })}>
              <option value="none">Keep pending</option>
              <option value="auto_approve">Auto-approve pending decisions</option>
              <option value="escalate">Escalate to administrators</option>
            </Select>
          </Field>

          <Field label="Scope" hint="Every source, or a chosen subset.">
            <label className="flex items-center gap-2 text-sm">
              <Toggle checked={form.all_sources} onChange={(checked) => setForm({ ...form, all_sources: checked })} label="All sources" />
              <span>All sources</span>
            </label>
          </Field>
          {!form.all_sources ? (
            <Field label="Sources">
              <div className="space-y-1">
                {(sources.data?.items ?? []).map((source: Source) => (
                  <label key={source.id} className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={form.source_ids.includes(source.id)}
                      onChange={(event) =>
                        setForm({
                          ...form,
                          source_ids: event.target.checked
                            ? [...form.source_ids, source.id]
                            : form.source_ids.filter((id) => id !== source.id),
                        })
                      }
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                    />
                    {source.name}
                  </label>
                ))}
              </div>
            </Field>
          ) : null}

          <div className="flex flex-wrap gap-6">
            <label className="flex items-center gap-2 text-sm">
              <Toggle checked={form.start_enabled} onChange={(checked) => setForm({ ...form, start_enabled: checked })} label="Start campaign immediately" />
              <span>Start campaigns immediately</span>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Toggle checked={form.is_active} onChange={(checked) => setForm({ ...form, is_active: checked })} label="Active" />
              <span>Active</span>
            </label>
          </div>
        </div>
      </Modal>

      <TemplateRunsDrawer
        template={selected}
        onClose={() => setSelected(null)}
        onRun={runNow}
        onEdit={openEdit}
        onDelete={remove}
      />
    </div>
  );
}

function TemplateRunsDrawer({
  template,
  onClose,
  onRun,
  onEdit,
  onDelete,
}: {
  template: CampaignTemplate | null;
  onClose: () => void;
  onRun: (template: CampaignTemplate) => void;
  onEdit: (template: CampaignTemplate) => void;
  onDelete: (template: CampaignTemplate) => void;
}) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const runs = useAsync(
    () => (template ? campaignTemplatesApi.runs(template.id, { limit: 50 }) : Promise.resolve({ items: [], total: 0 })),
    [template?.id],
  );
  const columns: Column<CampaignTemplateRun>[] = [
    { key: 'id', header: 'Run', render: (row) => <span className="font-mono text-xs">#{row.id}</span> },
    { key: 'scheduled_for', header: 'Scheduled', render: (row) => fmt(row.scheduled_for) },
    { key: 'status', header: 'Status', render: (row) => <Badge tone={row.status === 'completed' ? 'emerald' : row.status === 'failed' ? 'rose' : 'slate'}>{row.status}</Badge> },
    { key: 'summary', header: 'Result', render: (row) => (row.summary?.error ? <span className="text-rose-600 dark:text-rose-400">{row.summary.error}</span> : `${(row.summary?.campaigns ?? []).length} campaign(s)`) },
  ];
  return (
    <Drawer
      open={template !== null}
      title={template ? `Runs · ${template.name}` : ''}
      subtitle={template ? `${RECURRENCE_LABEL[template.recurrence] ?? template.recurrence} · next ${fmt(template.next_run_at)}` : undefined}
      onClose={onClose}
    >
      {template ? (
        <div className="space-y-4">
          {isAdmin ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => onRun(template)} icon={<Play className="h-4 w-4" />}>
                Run now
              </Button>
              <Button variant="secondary" onClick={() => onEdit(template)}>
                Edit
              </Button>
              <Button variant="danger" onClick={() => onDelete(template)}>
                Delete
              </Button>
            </div>
          ) : null}
          <DataTable
            columns={columns}
            rows={runs.data?.items ?? []}
            rowKey={(row) => row.id}
            loading={runs.loading}
            emptyTitle="No runs yet"
            emptyDescription="Runs appear once the template's next run arrives."
          />
        </div>
      ) : null}
    </Drawer>
  );
}
