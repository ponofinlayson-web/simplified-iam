import { useEffect, useState } from 'react';
import { policiesApi } from '../../api';
import type { NotificationPlaceholder, NotificationPolicy, NotificationTemplate, RepeatUnit } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Card, Field, Input, Select, Skeleton, Textarea, Toggle, useToast } from '../ui';

const UNITS: RepeatUnit[] = ['minutes', 'hours', 'days', 'weeks', 'months'];

/** ``1 day`` / ``3 days`` — the option for the current count reads with the right number. */
function unitLabel(unit: RepeatUnit, every: number): string {
  return every === 1 ? unit.replace(/s$/, '') : unit;
}

export function ReminderPolicyPanel() {
  const { toast } = useToast();
  const [rows, setRows] = useState<NotificationPolicy[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, NotificationPolicy>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = async () => {
    setError(null);
    try {
      const loaded = await policiesApi.list();
      setRows(loaded);
      setDrafts(Object.fromEntries(loaded.map((row) => [row.event_key, row])));
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const patch = (key: string, changes: Partial<NotificationPolicy>) =>
    setDrafts((current) => ({ ...current, [key]: { ...current[key], ...changes } }));

  const save = async (key: string) => {
    const row = drafts[key];
    if (!row) return;
    setBusy(`save-${key}`);
    setError(null);
    try {
      const saved = await policiesApi.update(key, {
        enabled: row.enabled,
        repeat_every: row.repeat_every,
        repeat_unit: row.repeat_unit,
        max_repeats: row.max_repeats,
        escalate_after_repeats: row.escalate_after_repeats,
        subject: row.subject,
        intro_text: row.intro_text,
      });
      setRows((current) => (current ? current.map((item) => (item.event_key === key ? saved : item)) : current));
      setDrafts((current) => ({ ...current, [key]: saved }));
      toast('success', 'Policy saved', 'The change was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const resetRow = async (key: string) => {
    setBusy(`reset-${key}`);
    setError(null);
    try {
      const saved = await policiesApi.reset(key);
      setRows((current) => (current ? current.map((item) => (item.event_key === key ? saved : item)) : current));
      setDrafts((current) => ({ ...current, [key]: saved }));
      toast('success', 'Policy reset', 'Back to the shipped default.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const resetAll = async () => {
    setBusy('reset-all');
    setError(null);
    try {
      const saved = await policiesApi.reset();
      setRows(saved);
      setDrafts(Object.fromEntries(saved.map((row) => [row.event_key, row])));
      toast('success', 'All policies reset', 'Every event is back to its shipped default.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  if (!rows) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4" data-testid="reminder-policy-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-slate-800 dark:text-slate-200">Reminders &amp; escalation</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            How often each event repeats, when it stops, and when administrators are notified.
          </p>
        </div>
        <Button variant="secondary" onClick={() => void resetAll()} loading={busy === 'reset-all'} data-testid="policy-reset-all">
          Reset all to defaults
        </Button>
      </div>

      {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}

      <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
        <table className="w-full min-w-[820px] table-fixed text-sm">
          {/* Fixed widths: the six columns always fit the modal body (no horizontal scroll). */}
          <colgroup>
            <col />
            <col className="w-[72px]" />
            <col className="w-[184px]" />
            <col className="w-[104px]" />
            <col className="w-[104px]" />
            <col className="w-[148px]" />
          </colgroup>
          <thead className="bg-slate-50 text-left text-xs uppercase tracking-wider text-slate-500 dark:bg-slate-900 dark:text-slate-400">
            <tr>
              <th className="px-2 py-2">Event</th>
              <th className="px-2 py-2">Enabled</th>
              <th className="px-2 py-2">Repeat every</th>
              <th className="whitespace-nowrap px-2 py-2" title="Stop after this many reminders (blank = until acted upon)">Stop after</th>
              <th className="whitespace-nowrap px-2 py-2" title="Escalate to the administrators after this many reminders (blank = never)">Escalate</th>
              <th className="px-2 py-2 text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const draft = drafts[row.event_key] ?? row;
              const dirty =
                draft.enabled !== row.enabled ||
                draft.repeat_every !== row.repeat_every ||
                draft.repeat_unit !== row.repeat_unit ||
                draft.max_repeats !== row.max_repeats ||
                draft.escalate_after_repeats !== row.escalate_after_repeats;
              return (
                <tr key={row.event_key} className="border-t border-slate-200 dark:border-slate-800" data-testid={`policy-row-${row.event_key}`}>
                  <td className="px-2 py-2 align-top">
                    <p className="font-medium text-slate-800 dark:text-slate-200">{row.label}</p>
                    <p className="truncate font-mono text-[11px] text-slate-400" title={row.event_key}>
                      {row.event_key}
                    </p>
                  </td>
                  <td className="px-2 py-2 align-top">
                    <Toggle
                      checked={draft.enabled}
                      onChange={(checked) => patch(row.event_key, { enabled: checked })}
                      label={`Enable ${row.label}`}
                    />
                  </td>
                  <td className="px-2 py-2 align-top">
                    <div className="flex items-center gap-2">
                      <Input
                        type="number"
                        min={1}
                        className="w-16"
                        value={draft.repeat_every}
                        onChange={(event) => patch(row.event_key, { repeat_every: Number(event.target.value) })}
                        data-testid={`policy-repeat-every-${row.event_key}`}
                      />
                      <Select
                        className="w-24"
                        value={draft.repeat_unit}
                        onChange={(event) => patch(row.event_key, { repeat_unit: event.target.value as RepeatUnit })}
                        data-testid={`policy-repeat-unit-${row.event_key}`}
                      >
                        {UNITS.map((unit) => (
                          <option key={unit} value={unit}>
                            {unitLabel(unit, draft.repeat_every)}
                          </option>
                        ))}
                      </Select>
                    </div>
                  </td>
                  <td className="px-2 py-2 align-top">
                    <Input
                      type="number"
                      min={1}
                      className="w-20"
                      value={draft.max_repeats ?? ''}
                      placeholder="none"
                      onChange={(event) =>
                        patch(row.event_key, {
                          max_repeats: event.target.value ? Number(event.target.value) : null,
                        })
                      }
                      data-testid={`policy-max-${row.event_key}`}
                    />
                  </td>
                  <td className="px-2 py-2 align-top">
                    <Input
                      type="number"
                      min={1}
                      className="w-20"
                      value={draft.escalate_after_repeats ?? ''}
                      placeholder="never"
                      onChange={(event) =>
                        patch(row.event_key, {
                          escalate_after_repeats: event.target.value ? Number(event.target.value) : null,
                        })
                      }
                      data-testid={`policy-escalate-${row.event_key}`}
                    />
                  </td>
                  <td className="px-2 py-2 align-top">
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="secondary"
                        onClick={() => void save(row.event_key)}
                        loading={busy === `save-${row.event_key}`}
                        disabled={!dirty}
                        data-testid={`policy-save-${row.event_key}`}
                      >
                        Save
                      </Button>
                      <Button variant="ghost" onClick={() => void resetRow(row.event_key)} loading={busy === `reset-${row.event_key}`}>
                        Reset
                      </Button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-slate-400 dark:text-slate-500">
        An empty max repeats repeats until acted upon; an empty escalation never escalates. Subjects and
        intro text are edited on the Message templates tab.
      </p>
    </div>
  );
}

export function TemplatePanel() {
  const { toast } = useToast();
  const [rows, setRows] = useState<NotificationTemplate[] | null>(null);
  const [placeholders, setPlaceholders] = useState<NotificationPlaceholder[]>([]);
  const [drafts, setDrafts] = useState<Record<string, NotificationTemplate>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = async () => {
    setError(null);
    try {
      const [loaded, catalogue] = await Promise.all([policiesApi.templates(), policiesApi.placeholders()]);
      setRows(loaded);
      setPlaceholders(catalogue);
      setDrafts(Object.fromEntries(loaded.map((row) => [row.event_key, row])));
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const patch = (key: string, changes: Partial<NotificationTemplate>) =>
    setDrafts((current) => ({ ...current, [key]: { ...current[key], ...changes } }));

  const save = async (key: string) => {
    const row = drafts[key];
    if (!row) return;
    if (/[\r\n]/.test(row.subject)) {
      setError('A subject cannot contain a line break.');
      return;
    }
    setBusy(`save-${key}`);
    setError(null);
    try {
      const saved = await policiesApi.updateTemplate(key, { subject: row.subject, intro_text: row.intro_text });
      setRows((current) => (current ? current.map((item) => (item.event_key === key ? saved : item)) : current));
      setDrafts((current) => ({ ...current, [key]: saved }));
      toast('success', 'Template saved', 'The change was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const resetAll = async () => {
    setBusy('reset-all');
    setError(null);
    try {
      const saved = await policiesApi.resetTemplates();
      setRows(saved);
      setDrafts(Object.fromEntries(saved.map((row) => [row.event_key, row])));
      toast('success', 'All templates reset', 'Every event is back to its shipped text.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  if (!rows) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4" data-testid="template-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-slate-800 dark:text-slate-200">Message templates</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Subjects and intro text, rendered server-side. An unknown placeholder becomes empty.
          </p>
        </div>
        <Button variant="secondary" onClick={() => void resetAll()} loading={busy === 'reset-all'} data-testid="template-reset-all">
          Reset all to defaults
        </Button>
      </div>

      <Card className="p-3">
        <p className="text-xs font-medium text-slate-600 dark:text-slate-300">Placeholders</p>
        <div className="mt-1 flex flex-wrap gap-1.5" data-testid="template-placeholders">
          {placeholders.map((item) => (
            <Badge key={item.name} tone="slate" testId={`placeholder-${item.name.slice(1, -1)}`} title={item.help}>
              <span className="font-mono">{item.name}</span>
            </Badge>
          ))}
        </div>
      </Card>

      {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}

      <div className="space-y-3">
        {rows.map((row) => {
          const draft = drafts[row.event_key] ?? row;
          const dirty = draft.subject !== row.subject || draft.intro_text !== row.intro_text;
          return (
            <div key={row.event_key} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800" data-testid={`template-row-${row.event_key}`}>
              <p className="text-sm font-medium text-slate-800 dark:text-slate-200" data-testid={`template-label-${row.event_key}`}>
                {row.label}
              </p>
              <p className="font-mono text-[11px] text-slate-400">{row.event_key}</p>
              <Field label="Subject" hint="No line breaks allowed.">
                <Input
                  value={draft.subject}
                  onChange={(event) => patch(row.event_key, { subject: event.target.value })}
                  data-testid={`template-subject-${row.event_key}`}
                />
              </Field>
              <Field label="Intro text">
                <Textarea
                  rows={2}
                  value={draft.intro_text}
                  onChange={(event) => patch(row.event_key, { intro_text: event.target.value })}
                  data-testid={`template-intro-${row.event_key}`}
                />
              </Field>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" onClick={() => void save(row.event_key)} loading={busy === `save-${row.event_key}`} disabled={!dirty} data-testid={`template-save-${row.event_key}`}>
                  Save
                </Button>
                <Button variant="ghost" onClick={() => patch(row.event_key, { subject: row.subject, intro_text: row.intro_text })} disabled={!dirty}>
                  Undo
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
