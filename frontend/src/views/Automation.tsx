import { useState } from 'react';
import { Copy, Play, Plus, Trash2 } from 'lucide-react';
import { accessProfilesApi, automationApi, sourcesApi } from '../api';
import type { AutomationRule, AutomationRulePayload, DryRunOut } from '../api/types';
import { errorMessage, useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Button, Card, DataTable, Field, Input, Modal, Select, Toggle, useToast } from '../components/ui';
import type { Column } from '../components/ui';

const EVENT_LABEL: Record<string, string> = {
  joiner: 'Joiner',
  mover: 'Mover',
  leaver: 'Leaver',
  access_granted: 'Access granted',
  access_removed: 'Access removed',
};

const CONDITION_LABEL: Record<string, string> = {
  always: 'Always (any event of this type)',
  source: 'A specific source',
  department: 'A department',
  account_type: 'Account type',
  privileged: 'Privileged access involved',
  lifecycle_state: 'A lifecycle state',
};

const ACTION_LABEL: Record<string, string> = {
  notify: 'Send a notification',
  task: 'Open a task',
  access_request: 'Create an access request',
  mark: 'Mark the identity',
};

const NOTIFY_ROLE_LABEL: Record<string, string> = {
  manager: 'Manager',
  source_owner: 'Source owner',
  technician: 'Technician',
  reviewer: 'Reviewer',
  administrator: 'Administrator',
  identity: 'The identity',
};

const NOTIFY_ROLES = ['manager', 'source_owner', 'technician', 'reviewer', 'administrator', 'identity'] as const;

const LIFECYCLE_STATES = ['active', 'inactive', 'leave', 'prehire', 'terminated'] as const;
const EVENT_TYPES = ['joiner', 'mover', 'leaver', 'access_granted', 'access_removed'] as const;
const CONDITIONS = ['always', 'source', 'department', 'account_type', 'privileged', 'lifecycle_state'] as const;
const ACTIONS = ['notify', 'task', 'access_request', 'mark'] as const;

type Recipient = { type: 'role' | 'identity'; role?: string; identity_id?: number };

interface EditorState {
  id: number | null;
  name: string;
  event_type: string;
  condition: string;
  action: string;
  enabled: boolean;
  // condition_value fields
  sourceId: number | '';
  departments: string;
  accountType: 'person' | 'service';
  privileged: boolean;
  states: string;
  // action_config fields
  templateEventKey: string;
  recipients: Recipient[];
  taskKind: 'remove' | 'grant' | 'review';
  accessProfileId: number | '';
  markTarget: 'lifecycle_state' | 'is_active';
  markState: string;
  markActive: boolean;
}

function emptyEditor(): EditorState {
  return {
    id: null,
    name: '',
    event_type: 'joiner',
    condition: 'always',
    action: 'notify',
    enabled: true,
    sourceId: '',
    departments: '',
    accountType: 'person',
    privileged: false,
    states: '',
    templateEventKey: 'lifecycle_event',
    recipients: [{ type: 'role', role: 'manager' }],
    taskKind: 'review',
    accessProfileId: '',
    markTarget: 'lifecycle_state',
    markState: 'inactive',
    markActive: false,
  };
}

function fromRule(rule: AutomationRule): EditorState {
  const editor = emptyEditor();
  editor.id = rule.id;
  editor.name = rule.name ?? '';
  editor.event_type = rule.event_type;
  editor.condition = rule.condition;
  editor.action = rule.action;
  editor.enabled = rule.enabled;
  const cv = rule.condition_value ?? {};
  if (rule.condition === 'source') editor.sourceId = (cv.source_id as number) ?? '';
  if (rule.condition === 'department') editor.departments = ((cv.departments as string[]) ?? []).join(', ');
  if (rule.condition === 'account_type') editor.accountType = (cv.account_type as 'person' | 'service') ?? 'person';
  if (rule.condition === 'privileged') editor.privileged = Boolean(cv.privileged);
  if (rule.condition === 'lifecycle_state') editor.states = ((cv.states as string[]) ?? []).join(', ');
  const ac = rule.action_config ?? {};
  if (rule.action === 'notify') {
    editor.templateEventKey = (ac.template_event_key as string) ?? 'lifecycle_event';
    const recips = ac.recipients as Recipient[] | undefined;
    if (Array.isArray(recips) && recips.length > 0) editor.recipients = recips;
  }
  if (rule.action === 'task') editor.taskKind = (ac.task_kind as 'remove' | 'grant' | 'review') ?? 'review';
  if (rule.action === 'access_request') editor.accessProfileId = (ac.access_profile_id as number) ?? '';
  if (rule.action === 'mark') {
    editor.markTarget = (ac.target as 'lifecycle_state' | 'is_active') ?? 'lifecycle_state';
    if (editor.markTarget === 'lifecycle_state') editor.markState = (ac.value as string) ?? 'inactive';
    else editor.markActive = Boolean(ac.value);
  }
  return editor;
}

function toPayload(editor: EditorState): AutomationRulePayload {
  let conditionValue: Record<string, unknown> | null = null;
  if (editor.condition === 'source' && editor.sourceId !== '') conditionValue = { source_id: editor.sourceId };
  if (editor.condition === 'department' && editor.departments.trim())
    conditionValue = { departments: editor.departments.split(',').map((s) => s.trim()).filter(Boolean) };
  if (editor.condition === 'account_type') conditionValue = { account_type: editor.accountType };
  if (editor.condition === 'privileged') conditionValue = { privileged: editor.privileged };
  if (editor.condition === 'lifecycle_state' && editor.states.trim())
    conditionValue = { states: editor.states.split(',').map((s) => s.trim()).filter(Boolean) };

  let actionConfig: Record<string, unknown> = {};
  if (editor.action === 'notify') {
    actionConfig = {
      template_event_key: editor.templateEventKey || 'lifecycle_event',
      recipients: editor.recipients.filter((r) => r.type === 'identity' ? r.identity_id : r.role),
    };
  }
  if (editor.action === 'task') actionConfig = { task_kind: editor.taskKind };
  if (editor.action === 'access_request' && editor.accessProfileId !== '')
    actionConfig = { access_profile_id: editor.accessProfileId };
  if (editor.action === 'mark')
    actionConfig =
      editor.markTarget === 'lifecycle_state' ? { target: 'lifecycle_state', value: editor.markState } : { target: 'is_active', value: editor.markActive };

  return {
    name: editor.name.trim() || null,
    event_type: editor.event_type,
    condition: editor.condition,
    condition_value: conditionValue,
    action: editor.action,
    action_config: actionConfig,
    enabled: editor.enabled,
  };
}

function conditionSummary(rule: AutomationRule): string {
  const cv = rule.condition_value ?? {};
  if (rule.condition === 'source') return `source #${cv.source_id}`;
  if (rule.condition === 'department') return ((cv.departments as string[]) ?? []).join(', ');
  if (rule.condition === 'account_type') return (cv.account_type as string) ?? '';
  if (rule.condition === 'privileged') return cv.privileged ? 'privileged' : 'not privileged';
  if (rule.condition === 'lifecycle_state') return ((cv.states as string[]) ?? []).join(', ');
  return 'always';
}

function actionSummary(rule: AutomationRule): string {
  const ac = rule.action_config ?? {};
  if (rule.action === 'notify') return `notify ${ac.template_event_key ?? 'lifecycle_event'}`;
  if (rule.action === 'task') return `task (${ac.task_kind ?? 'review'})`;
  if (rule.action === 'access_request') return `request profile #${ac.access_profile_id}`;
  if (rule.action === 'mark') return `mark ${ac.target} → ${String(ac.value)}`;
  return rule.action;
}

export function Automation() {
  const { toast } = useToast();
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';

  const rules = useAsync(() => automationApi.rules({ limit: 200 }), []);
  const sources = useAsync(() => sourcesApi.list({ limit: 200 }), []);
  const profiles = useAsync(() => accessProfilesApi.list(), []);

  const [editor, setEditor] = useState<EditorState | null>(null);
  const [saving, setSaving] = useState(false);
  const [dryRun, setDryRun] = useState<DryRunOut | null>(null);
  const [dryRunning, setDryRunning] = useState(false);
  const [dryRunError, setDryRunError] = useState<string | null>(null);
  const [evaluating, setEvaluating] = useState(false);

  const openNew = () => {
    setEditor(emptyEditor());
    setDryRun(null);
    setDryRunError(null);
  };

  const openEdit = (rule: AutomationRule) => {
    setEditor(fromRule(rule));
    setDryRun(null);
    setDryRunError(null);
  };

  const close = () => setEditor(null);

  const runDryRun = async () => {
    if (!editor) return;
    setDryRunning(true);
    setDryRunError(null);
    try {
      setDryRun(await automationApi.dryRun(toPayload(editor)));
    } catch (err) {
      setDryRunError(errorMessage(err));
    } finally {
      setDryRunning(false);
    }
  };

  const save = async () => {
    if (!editor) return;
    setSaving(true);
    try {
      const payload = toPayload(editor);
      if (editor.id === null) {
        await automationApi.create(payload);
        toast('success', 'Automation rule created');
      } else {
        await automationApi.update(editor.id, payload);
        toast('success', 'Automation rule updated');
      }
      await rules.reload();
      close();
    } catch (err) {
      toast('error', 'Could not save rule', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (rule: AutomationRule) => {
    if (!window.confirm('Delete this automation rule?')) return;
    try {
      await automationApi.remove(rule.id);
      toast('success', 'Automation rule deleted');
      await rules.reload();
    } catch (err) {
      toast('error', 'Could not delete rule', errorMessage(err));
    }
  };

  const clone = async (rule: AutomationRule) => {
    try {
      const copy = await automationApi.clone(rule.id);
      toast('success', 'Rule cloned as a disabled draft');
      await rules.reload();
      setEditor(fromRule(copy));
      setDryRun(null);
      setDryRunError(null);
    } catch (err) {
      toast('error', 'Could not clone rule', errorMessage(err));
    }
  };

  const evaluate = async () => {
    setEvaluating(true);
    try {
      const result = await automationApi.evaluate();
      toast('success', `Evaluated: ${result.fired} fired, ${result.skipped} skipped, ${result.errors} errors`);
    } catch (err) {
      toast('error', 'Evaluation failed', errorMessage(err));
    } finally {
      setEvaluating(false);
    }
  };

  const columns: Column<AutomationRule>[] = [
    {
      key: 'name',
      header: 'Name',
      sortValue: (row) => row.name ?? '',
      render: (row) => <span className="font-medium">{row.name ?? '(unnamed)'}</span>,
    },
    {
      key: 'event',
      header: 'Event',
      sortValue: (row) => row.event_type,
      render: (row) => <Badge tone="slate">{EVENT_LABEL[row.event_type] ?? row.event_type}</Badge>,
    },
    {
      key: 'condition',
      header: 'When',
      sortValue: (row) => row.condition,
      render: (row) => (
        <span className="text-sm text-slate-600 dark:text-slate-300">
          {CONDITION_LABEL[row.condition] ?? row.condition}
          {row.condition !== 'always' ? <span className="font-mono text-xs text-slate-500"> · {conditionSummary(row)}</span> : null}
        </span>
      ),
    },
    {
      key: 'action',
      header: 'Then',
      sortValue: (row) => row.action,
      render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{actionSummary(row)}</span>,
    },
    {
      key: 'enabled',
      header: 'Status',
      sortValue: (row) => (row.enabled ? 1 : 0),
      render: (row) => (row.enabled ? <Badge tone="emerald">Enabled</Badge> : <Badge tone="slate">Disabled</Badge>),
    },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        isAdmin ? (
          <span className="flex items-center gap-1">
            <button type="button" onClick={() => void clone(row)} className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800 dark:hover:text-slate-200" aria-label={`Clone ${row.name ?? 'rule'}`}>
              <Copy className="h-4 w-4" />
            </button>
            <button type="button" onClick={() => void remove(row)} className="rounded-md p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-500/10" aria-label={`Delete ${row.name ?? 'rule'}`}>
              <Trash2 className="h-4 w-4" />
            </button>
          </span>
        ) : null,
    },
  ];

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Automation</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Bounded rules that react to lifecycle events — no scripting, fixed choices only. The
            most specific rule wins; ties go to the lowest id.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isAdmin ? (
            <Button variant="secondary" icon={<Play className="h-4 w-4" />} loading={evaluating} onClick={() => void evaluate()} data-testid="automation-evaluate">
              Evaluate now
            </Button>
          ) : null}
          {isAdmin ? (
            <Button icon={<Plus className="h-4 w-4" />} onClick={openNew} data-testid="automation-rule-new">
              New rule
            </Button>
          ) : null}
        </div>
      </div>

      <div data-testid="automation-rules-list">
        <DataTable
          columns={columns}
          rows={rules.data?.items ?? []}
          loading={rules.loading}
          rowKey={(row) => row.id}
          onRowClick={isAdmin ? openEdit : undefined}
          emptyTitle="No automation rules yet"
          emptyDescription={isAdmin ? 'Create a rule to react to lifecycle events.' : 'An administrator can create automation rules here.'}
        />
      </div>

      {editor ? (
        <Modal
          open
          title={editor.id === null ? 'New automation rule' : 'Edit automation rule'}
          description="Choose an event, a condition and one bounded action."
          onClose={close}
          size="lg"
          footer={
            <>
              {editor.id !== null ? (
                <Button variant="secondary" icon={<Copy className="h-4 w-4" />} onClick={() => void clone({ id: editor.id as number } as AutomationRule)} data-testid="automation-rule-clone">
                  Clone
                </Button>
              ) : null}
              <Button variant="secondary" onClick={close}>
                Cancel
              </Button>
              <Button loading={saving} onClick={() => void save()}>
                {editor.id === null ? 'Create rule' : 'Save rule'}
              </Button>
            </>
          }
        >
          <div className="space-y-4">
            <Field label="Name">
              <Input value={editor.name} onChange={(event) => setEditor({ ...editor, name: event.target.value })} placeholder="e.g. Notify managers of leavers" />
            </Field>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Event type">
                <Select value={editor.event_type} onChange={(event) => setEditor({ ...editor, event_type: event.target.value })}>
                  {EVENT_TYPES.map((value) => (
                    <option key={value} value={value}>
                      {EVENT_LABEL[value]}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Condition">
                <Select value={editor.condition} onChange={(event) => setEditor({ ...editor, condition: event.target.value })}>
                  {CONDITIONS.map((value) => (
                    <option key={value} value={value}>
                      {CONDITION_LABEL[value]}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Action">
                <Select value={editor.action} onChange={(event) => setEditor({ ...editor, action: event.target.value })}>
                  {ACTIONS.map((value) => (
                    <option key={value} value={value}>
                      {ACTION_LABEL[value]}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>

            {editor.condition === 'source' ? (
              <Field label="Source">
                <Select value={editor.sourceId} onChange={(event) => setEditor({ ...editor, sourceId: event.target.value === '' ? '' : Number(event.target.value) })}>
                  <option value="">Select a source…</option>
                  {(sources.data?.items ?? []).map((source) => (
                    <option key={source.id} value={source.id}>
                      {source.name}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : null}
            {editor.condition === 'department' ? (
              <Field label="Departments" hint="Comma-separated list. Matches any one of these departments.">
                <Input value={editor.departments} onChange={(event) => setEditor({ ...editor, departments: event.target.value })} placeholder="Engineering, Sales" />
              </Field>
            ) : null}
            {editor.condition === 'account_type' ? (
              <Field label="Account type">
                <Select value={editor.accountType} onChange={(event) => setEditor({ ...editor, accountType: event.target.value as 'person' | 'service' })}>
                  <option value="person">Person</option>
                  <option value="service">Service</option>
                </Select>
              </Field>
            ) : null}
            {editor.condition === 'privileged' ? (
              <Field label="Privileged" hint="Match only when a privileged entitlement is involved.">
                <div className="flex items-center gap-2 pt-1">
                  <Toggle checked={editor.privileged} onChange={(checked) => setEditor({ ...editor, privileged: checked })} label="Privileged" />
                  <span className="text-sm text-slate-600 dark:text-slate-300">{editor.privileged ? 'Privileged' : 'Not privileged'}</span>
                </div>
              </Field>
            ) : null}
            {editor.condition === 'lifecycle_state' ? (
              <Field label="Lifecycle states" hint="Comma-separated list of states to match.">
                <Input value={editor.states} onChange={(event) => setEditor({ ...editor, states: event.target.value })} placeholder="terminated, inactive" />
              </Field>
            ) : null}

            {editor.action === 'notify' ? (
              <>
                <Field label="Notification template" hint="Defaults to the lifecycle_event template.">
                  <Input value={editor.templateEventKey} onChange={(event) => setEditor({ ...editor, templateEventKey: event.target.value })} />
                </Field>
                <Field label="Recipients" hint="Pick the roles (or a specific identity) to notify. An unresolvable role falls back to administrators.">
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {NOTIFY_ROLES.map((role) => {
                      const active = editor.recipients.some((r) => r.type === 'role' && r.role === role);
                      return (
                        <button
                          key={role}
                          type="button"
                          onClick={() =>
                            setEditor({
                              ...editor,
                              recipients: active
                                ? editor.recipients.filter((r) => !(r.type === 'role' && r.role === role))
                                : [...editor.recipients, { type: 'role', role }],
                            })
                          }
                          className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                            active
                              ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300'
                              : 'border-slate-200 text-slate-600 hover:border-slate-300 dark:border-slate-700 dark:text-slate-300'
                          }`}
                          aria-pressed={active}
                        >
                          {NOTIFY_ROLE_LABEL[role]}
                        </button>
                      );
                    })}
                  </div>
                </Field>
              </>
            ) : null}
            {editor.action === 'task' ? (
              <Field label="Task kind" hint="Review opens a review task for the identity; remove/grant name the event's entitlement.">
                <Select value={editor.taskKind} onChange={(event) => setEditor({ ...editor, taskKind: event.target.value as 'remove' | 'grant' | 'review' })}>
                  <option value="remove">Remove access</option>
                  <option value="grant">Grant access</option>
                  <option value="review">Review the identity</option>
                </Select>
              </Field>
            ) : null}
            {editor.action === 'access_request' ? (
              <Field label="Access profile">
                <Select value={editor.accessProfileId} onChange={(event) => setEditor({ ...editor, accessProfileId: event.target.value === '' ? '' : Number(event.target.value) })}>
                  <option value="">Select a profile…</option>
                  {(profiles.data ?? []).map((profile) => (
                    <option key={profile.id} value={profile.id}>
                      {profile.name}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : null}
            {editor.action === 'mark' ? (
              <div className="space-y-3">
                <p className="text-xs text-amber-600 dark:text-amber-400">
                  Marking a lifecycle change also notifies the identity's manager and the identity.
                </p>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Field label="Mark target">
                    <Select value={editor.markTarget} onChange={(event) => setEditor({ ...editor, markTarget: event.target.value as 'lifecycle_state' | 'is_active' })}>
                      <option value="lifecycle_state">Lifecycle state</option>
                      <option value="is_active">Active flag</option>
                    </Select>
                  </Field>
                  {editor.markTarget === 'lifecycle_state' ? (
                    <Field label="New lifecycle state">
                      <Select value={editor.markState} onChange={(event) => setEditor({ ...editor, markState: event.target.value })}>
                        {LIFECYCLE_STATES.map((state) => (
                          <option key={state} value={state}>
                            {state}
                          </option>
                        ))}
                      </Select>
                    </Field>
                  ) : (
                    <Field label="Active flag">
                      <div className="flex items-center gap-2 pt-1">
                        <Toggle checked={editor.markActive} onChange={(checked) => setEditor({ ...editor, markActive: checked })} label="Active" />
                        <span className="text-sm text-slate-600 dark:text-slate-300">{editor.markActive ? 'Active' : 'Inactive'}</span>
                      </div>
                    </Field>
                  )}
                </div>
              </div>
            ) : null}

            <Field label="Enabled">
              <div className="flex items-center gap-2 pt-1">
                <Toggle checked={editor.enabled} onChange={(checked) => setEditor({ ...editor, enabled: checked })} label="Enabled" />
                <span className="text-sm text-slate-600 dark:text-slate-300">{editor.enabled ? 'Enabled' : 'Disabled'}</span>
              </div>
            </Field>

            <Card title="Dry run" description="What would this rule do right now? Nothing is written." data-testid="automation-dry-run">
              <div className="flex items-center gap-2">
                <Button variant="secondary" icon={<Play className="h-4 w-4" />} loading={dryRunning} onClick={() => void runDryRun()} data-testid="automation-dry-run-trigger">
                  Run dry run
                </Button>
                {dryRun ? (
                  <span className="text-sm text-slate-600 dark:text-slate-300">
                    {dryRun.matches} of {dryRun.scanned} unprocessed events match
                  </span>
                ) : null}
              </div>
              {dryRunError ? <p className="mt-2 text-xs text-rose-600 dark:text-rose-400">{dryRunError}</p> : null}
              {dryRun && dryRun.would_fire.length > 0 ? (
                <ul className="mt-3 space-y-1.5">
                  {dryRun.would_fire.map((match) => (
                    <li key={match.event_id} className="rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-800">
                      <span className="font-medium text-slate-800 dark:text-slate-200">
                        {EVENT_LABEL[match.event_type] ?? match.event_type} · identity #{match.identity_id}
                      </span>
                      <span className="ml-2 text-slate-500 dark:text-slate-400">{match.would_fire}</span>
                    </li>
                  ))}
                </ul>
              ) : dryRun && dryRun.matches === 0 && !dryRunning ? (
                <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">No unprocessed events match this rule.</p>
              ) : null}
            </Card>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
