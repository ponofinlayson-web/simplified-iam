import { useEffect, useMemo, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { accessProfilesApi, policiesApi, sourcesApi } from '../../api';
import type {
  ExtraRecipient,
  NotificationRule,
  RecipientRole,
  RuleScopeKind,
} from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { IdentitySelect, ROLE_LABEL, ROUTE_ROLES } from '../governance/RoutingCard';
import { Button, Card, Field, Input, Select, Skeleton, Textarea, Toggle, useToast } from '../ui';

const SCOPE_LABEL: Record<RuleScopeKind, string> = {
  all: 'All (every event match)',
  source: 'A specific source',
  access_profile: 'A specific access profile',
  privileged_only: 'Privileged items only',
};

const RECIPIENT_TYPES = [
  { value: 'role', label: 'Role' },
  { value: 'identity', label: 'Specific identity' },
] as const;

function emptyRule(eventKey: string): NotificationRule {
  return {
    id: -1,
    name: null,
    event_key: eventKey,
    scope_kind: 'all',
    source_id: null,
    access_profile_id: null,
    extra_recipients: [],
    subject: null,
    intro_text: null,
    enabled: true,
  };
}

function scopeSummary(rule: NotificationRule, sources: { id: number; name: string }[], profiles: { id: number; name: string }[]): string {
  if (rule.scope_kind === 'source') return sources.find((row) => row.id === rule.source_id)?.name ?? `#${rule.source_id}`;
  if (rule.scope_kind === 'access_profile') return profiles.find((row) => row.id === rule.access_profile_id)?.name ?? `#${rule.access_profile_id}`;
  return SCOPE_LABEL[rule.scope_kind];
}

export function NotificationRulesPanel() {
  const { toast } = useToast();
  const [rules, setRules] = useState<NotificationRule[] | null>(null);
  const [events, setEvents] = useState<{ key: string; label: string }[]>([]);
  const [sources, setSources] = useState<{ id: number; name: string }[]>([]);
  const [profiles, setProfiles] = useState<{ id: number; name: string }[]>([]);
  const [drafts, setDrafts] = useState<Record<number, NotificationRule>>({});
  const [newDraft, setNewDraft] = useState<NotificationRule | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = async () => {
    setError(null);
    try {
      const [ruleList, policyRows, sourceRows, profileRows] = await Promise.all([
        policiesApi.rules(),
        policiesApi.list(),
        sourcesApi.list({ limit: 200 }),
        accessProfilesApi.list(),
      ]);
      setRules(ruleList.items);
      setDrafts(Object.fromEntries(ruleList.items.map((row) => [row.id, row])));
      setEvents(policyRows.map((row) => ({ key: row.event_key, label: row.label })));
      setSources(sourceRows.items.map((row) => ({ id: row.id, name: row.name })));
      setProfiles(profileRows.map((row) => ({ id: row.id, name: row.name })));
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const patch = (id: number, changes: Partial<NotificationRule>) =>
    setDrafts((current) => ({ ...current, [id]: { ...current[id], ...changes } }));

  const patchNew = (changes: Partial<NotificationRule>) =>
    setNewDraft((current) => (current ? { ...current, ...changes } : current));

  const toPayload = (rule: NotificationRule) => ({
    name: rule.name?.trim() ? rule.name.trim() : null,
    event_key: rule.event_key,
    scope_kind: rule.scope_kind,
    source_id: rule.scope_kind === 'source' ? rule.source_id : null,
    access_profile_id: rule.scope_kind === 'access_profile' ? rule.access_profile_id : null,
    extra_recipients: rule.extra_recipients,
    subject: rule.subject?.trim() ? rule.subject.trim() : null,
    intro_text: rule.intro_text?.trim() ? rule.intro_text.trim() : null,
    enabled: rule.enabled,
  });

  const saveNew = async () => {
    if (!newDraft) return;
    if (!newDraft.event_key) {
      setError('Choose an event first.');
      return;
    }
    setBusy('new');
    setError(null);
    try {
      const saved = await policiesApi.createRule(toPayload(newDraft));
      setRules((current) => [...(current ?? []), saved]);
      setDrafts((current) => ({ ...current, [saved.id]: saved }));
      setNewDraft(null);
      toast('success', 'Rule created', 'The notification rule was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const save = async (id: number) => {
    const draft = drafts[id];
    if (!draft) return;
    setBusy(`save-${id}`);
    setError(null);
    try {
      const saved = await policiesApi.updateRule(id, toPayload(draft));
      setRules((current) => (current ? current.map((row) => (row.id === id ? saved : row)) : current));
      setDrafts((current) => ({ ...current, [id]: saved }));
      toast('success', 'Rule saved', 'The notification rule was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const remove = async (id: number) => {
    setBusy(`delete-${id}`);
    setError(null);
    try {
      await policiesApi.deleteRule(id);
      setRules((current) => (current ? current.filter((row) => row.id !== id) : current));
      setDrafts((current) => {
        const next = { ...current };
        delete next[id];
        return next;
      });
      toast('success', 'Rule deleted', 'The notification rule was removed.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const defaultEventKey = useMemo(() => events[0]?.key ?? '', [events]);

  const addRecipient = (id: number) =>
    patch(id, {
      extra_recipients: [
        ...drafts[id].extra_recipients,
        { type: 'role', role: 'manager', identity_id: null },
      ],
    });
  const addRecipientNew = () =>
    newDraft &&
    patchNew({
      extra_recipients: [
        ...newDraft.extra_recipients,
        { type: 'role', role: 'manager', identity_id: null },
      ],
    });

  if (!rules) return <Skeleton className="h-64" />;

  const renderRule = (rule: NotificationRule, isNew: boolean) => {
    const mutate = isNew ? patchNew : (changes: Partial<NotificationRule>) => patch(rule.id, changes);
    const summary = scopeSummary(rule, sources, profiles);
    const dirty = !isNew && (() => {
      const original = rules.find((row) => row.id === rule.id);
      return original ? JSON.stringify(toPayload(original)) !== JSON.stringify(toPayload(rule)) : false;
    })();

    const recipients = (
      <div className="space-y-2">
        {rule.extra_recipients.map((entry, index) => (
          <div key={index} className="flex flex-wrap items-end gap-2">
            <Field label="Recipient type">
              <Select
                className="w-36"
                value={entry.type}
                onChange={(event) => {
                  const type = event.target.value as ExtraRecipient['type'];
                  const next = rule.extra_recipients.map((row, i) =>
                    i === index
                      ? { type, role: type === 'role' ? ('manager' as RecipientRole) : null, identity_id: null }
                      : row,
                  );
                  mutate({ extra_recipients: next });
                }}
              >
                {RECIPIENT_TYPES.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </Field>
            {entry.type === 'role' ? (
              <Field label="Role">
                <Select
                  className="w-44"
                  value={entry.role ?? 'manager'}
                  onChange={(event) => {
                    const role = event.target.value as RecipientRole;
                    const next = rule.extra_recipients.map((row, i) =>
                      i === index ? { ...row, role } : row,
                    );
                    mutate({ extra_recipients: next });
                  }}
                >
                  {ROUTE_ROLES.map((role) => (
                    <option key={role} value={role}>
                      {ROLE_LABEL[role]}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : null}
            {(entry.type === 'identity' || entry.role === 'other') && (
              <Field label="Identity">
                <IdentitySelect
                  value={entry.identity_id}
                  onChange={(id) => {
                    const next = rule.extra_recipients.map((row, i) =>
                      i === index ? { ...row, identity_id: id } : row,
                    );
                    mutate({ extra_recipients: next });
                  }}
                  placeholder="Pick identity"
                />
              </Field>
            )}
            <Button
              variant="ghost"
              onClick={() =>
                mutate({ extra_recipients: rule.extra_recipients.filter((_, i) => i !== index) })
              }
              title="Remove recipient"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </div>
        ))}
        <Button
          variant="secondary"
          onClick={isNew ? addRecipientNew : () => addRecipient(rule.id)}
          data-testid={isNew ? 'rule-add-recipient-new' : `rule-add-recipient-${rule.id}`}
        >
          <Plus className="h-4 w-4" /> Add recipient
        </Button>
      </div>
    );

    return (
      <Card
        key={isNew ? 'new' : rule.id}
        className="space-y-3 p-3"
        data-testid={isNew ? 'rule-editor-new' : `rule-editor-${rule.id}`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            {isNew ? (
              <p className="text-sm font-medium text-slate-800 dark:text-slate-200">New rule</p>
            ) : (
              <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                {rule.name?.trim() || 'Untitled rule'}
              </p>
            )}
            <p className="text-[11px] text-slate-400">
              Most-specific match wins; equal specificity resolves to the lowest id.
            </p>
          </div>
          {isNew ? (
            <div className="flex gap-2">
              <Button variant="ghost" onClick={() => setNewDraft(null)}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => void saveNew()} loading={busy === 'new'}>
                Create
              </Button>
            </div>
          ) : (
            <div className="flex gap-2">
              <Button variant="ghost" onClick={() => void remove(rule.id)} loading={busy === `delete-${rule.id}`}>
                Delete
              </Button>
              <Button
                variant="primary"
                onClick={() => void save(rule.id)}
                loading={busy === `save-${rule.id}`}
                disabled={!dirty}
                data-testid={`rule-save-${rule.id}`}
              >
                Save
              </Button>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Field label="Name (optional)">
            <Input
              value={rule.name ?? ''}
              onChange={(event) => mutate({ name: event.target.value })}
              placeholder="e.g. Privileged engineering review"
            />
          </Field>
          <Field label="Event">
            <Select
              value={rule.event_key}
              onChange={(event) => mutate({ event_key: event.target.value })}
            >
              {events.map((event) => (
                <option key={event.key} value={event.key}>
                  {event.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Scope">
            <Select
              value={rule.scope_kind}
              onChange={(event) =>
                mutate({ scope_kind: event.target.value as RuleScopeKind, source_id: null, access_profile_id: null })
              }
            >
              {(Object.keys(SCOPE_LABEL) as RuleScopeKind[]).map((kind) => (
                <option key={kind} value={kind}>
                  {SCOPE_LABEL[kind]}
                </option>
              ))}
            </Select>
          </Field>
          {rule.scope_kind === 'source' ? (
            <Field label="Source">
              <Select
                value={rule.source_id === null ? '' : String(rule.source_id)}
                onChange={(event) => mutate({ source_id: event.target.value ? Number(event.target.value) : null })}
              >
                <option value="">Choose a source</option>
                {sources.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          {rule.scope_kind === 'access_profile' ? (
            <Field label="Access profile">
              <Select
                value={rule.access_profile_id === null ? '' : String(rule.access_profile_id)}
                onChange={(event) => mutate({ access_profile_id: event.target.value ? Number(event.target.value) : null })}
              >
                <option value="">Choose a profile</option>
                {profiles.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          <Field label="Enabled">
            <div className="flex h-9 items-center gap-2">
              <Toggle
                checked={rule.enabled}
                onChange={(checked) => mutate({ enabled: checked })}
                label="Rule enabled"
              />
              <span className="text-xs text-slate-500 dark:text-slate-400">{rule.enabled ? 'On' : 'Off'}</span>
            </div>
          </Field>
        </div>

        <Field
          label="Subject override"
          hint="Optional. Leave blank to use the event's default subject."
        >
          <Input
            value={rule.subject ?? ''}
            onChange={(event) => mutate({ subject: event.target.value })}
            placeholder="e.g. Urgent: {campaign_name}"
          />
        </Field>
        <Field label="Intro override" hint="Optional. Leave blank to use the event's default intro.">
          <Textarea
            rows={2}
            value={rule.intro_text ?? ''}
            onChange={(event) => mutate({ intro_text: event.target.value })}
          />
        </Field>

        <div>
          <p className="label">Extra recipients</p>
          <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">
            Role recipients resolve through the routing rules; an explicit identity always applies. The
            administrators receive a copy as the fallback.
          </p>
          {recipients}
        </div>

        {isNew ? (
          <p className="text-[11px] text-slate-400">
            Scope: <span className="font-medium text-slate-500 dark:text-slate-300">{summary}</span>
          </p>
        ) : (
          <p className="text-[11px] text-slate-400">
            Matches {rule.event_key} when scope is{' '}
            <span className="font-medium text-slate-500 dark:text-slate-300">{summary}</span>
            {rule.extra_recipients.length ? ` · +${rule.extra_recipients.length} recipient(s)` : ''}
          </p>
        )}
      </Card>
    );
  };

  return (
    <div className="space-y-4" data-testid="notification-rules-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-slate-800 dark:text-slate-200">Notification rules</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Scoped overrides that replace the subject/intro and add recipients for a matching event.
          </p>
        </div>
        <Button
          variant="secondary"
          onClick={() => setNewDraft(emptyRule(defaultEventKey))}
          disabled={newDraft !== null}
          data-testid="rule-new"
        >
          <Plus className="h-4 w-4" /> New rule
        </Button>
      </div>

      {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}

      {newDraft ? renderRule(newDraft, true) : null}

      {rules.length === 0 && !newDraft ? (
        <Card className="p-4 text-center text-sm text-slate-500 dark:text-slate-400">
          No notification rules yet. A rule overrides the template and adds recipients only for the
          events and scope it matches.
        </Card>
      ) : null}

      <div className="space-y-3">
        {rules.map((row) => renderRule(drafts[row.id] ?? row, false))}
      </div>
    </div>
  );
}
