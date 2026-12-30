import { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, Route as RouteIcon, Trash2 } from 'lucide-react';
import { routingApi, sourcesApi } from '../../api';
import type { ReassignTarget, RoutePreview, RoutingIdentity, RoutingSettings } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Card, Field, Select, Skeleton, Toggle, useToast } from '../ui';

export const ROUTE_ROLES = ['manager', 'source_owner', 'technician', 'administrator', 'other'] as const;
export const ROLE_LABEL: Record<string, string> = {
  manager: 'Manager',
  source_owner: 'Source owner',
  technician: 'Technician',
  administrator: 'Administrators',
  other: 'Other (specific identity)',
};

type RouteKey = 'default_revoke_route' | 'default_approval_route' | 'default_fulfilment_route';

const ROUTES: { key: RouteKey; label: string; hint: string }[] = [
  { key: 'default_revoke_route', label: 'Revoked access → remediation', hint: 'Who is asked to remove the access' },
  { key: 'default_approval_route', label: 'Approvals', hint: 'Who approves on behalf of a manager' },
  { key: 'default_fulfilment_route', label: 'Fulfilment', hint: 'Who carries out approved requests' },
];

/** Ordered routing per kind, the default technician and the independence toggles. */
export function RoutingCard() {
  const { toast } = useToast();
  const [settings, setSettings] = useState<RoutingSettings | null>(null);
  const [form, setForm] = useState<RoutingSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<RoutePreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  useEffect(() => {
    routingApi
      .get()
      .then((loaded) => {
        setSettings(loaded);
        setForm(loaded);
      })
      .catch((err) => setError(errorMessage(err)));
  }, []);

  const dirty = useMemo(() => JSON.stringify(settings) !== JSON.stringify(form), [settings, form]);

  const updateRoute = (key: RouteKey, value: string[]) => setForm((current) => (current ? { ...current, [key]: value } : current));

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await routingApi.update({
        default_revoke_route: form.default_revoke_route,
        default_approval_route: form.default_approval_route,
        default_fulfilment_route: form.default_fulfilment_route,
        default_technician_identity_id: form.default_technician_identity_id,
        fallback_to_admins: form.fallback_to_admins,
        allow_self_review: form.allow_self_review,
        allow_on_behalf: form.allow_on_behalf,
        require_justification: form.require_justification,
        max_open_per_identity: form.max_open_per_identity,
      });
      setSettings(saved);
      setForm(saved);
      toast('success', 'Routing saved', 'The change was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  if (!form || !settings) return <Card title="Routing"><Skeleton className="h-40" /></Card>;

  return (
    <Card
      title="Routing"
      description="Who is asked for each kind of work. The first role that resolves to someone (excluding the person the item is about) wins."
      actions={<Badge tone={settings.updated_by ? 'indigo' : 'slate'}>{settings.updated_by ? `Saved by ${settings.updated_by}` : 'Defaults'}</Badge>}
      data-testid="routing-card"
    >
      <div className="space-y-5">
        {ROUTES.map((route) => (
          <div key={route.key} data-testid={`route-${route.key}`}>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{route.label}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">{route.hint}</p>
            </div>
            <ol className="mt-2 flex flex-wrap items-center gap-2">
              {(form[route.key] as string[]).length === 0 ? (
                <li className="text-xs text-slate-400">Empty — {form.fallback_to_admins ? 'administrators' : 'nobody'}</li>
              ) : (
                (form[route.key] as string[]).map((role, index, arr) => (
                  <li key={`${role}-${index}`} className="flex items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                      {ROLE_LABEL[role] ?? role}
                      <button
                        type="button"
                        className="ml-0.5 rounded p-1 text-slate-500 hover:bg-rose-50 hover:text-rose-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40 dark:text-slate-400 dark:hover:bg-rose-500/10"
                        aria-label={`Remove ${role}`}
                        title={`Remove ${ROLE_LABEL[role] ?? role}`}
                        onClick={() => updateRoute(route.key, arr.filter((_, i) => i !== index))}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                      {index > 0 ? (
                        <button
                          type="button"
                          className="rounded p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/40 dark:text-slate-400 dark:hover:bg-slate-700 dark:hover:text-slate-100"
                          aria-label={`Move ${role} up`}
                          title={`Move ${ROLE_LABEL[role] ?? role} up`}
                          onClick={() => {
                            const next = [...arr];
                            [next[index - 1], next[index]] = [next[index], next[index - 1]];
                            updateRoute(route.key, next);
                          }}
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </button>
                      ) : null}
                      {index < arr.length - 1 ? (
                        <button
                          type="button"
                          className="rounded p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/40 dark:text-slate-400 dark:hover:bg-slate-700 dark:hover:text-slate-100"
                          aria-label={`Move ${role} down`}
                          title={`Move ${ROLE_LABEL[role] ?? role} down`}
                          onClick={() => {
                            const next = [...arr];
                            [next[index + 1], next[index]] = [next[index], next[index + 1]];
                            updateRoute(route.key, next);
                          }}
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </button>
                      ) : null}
                    </span>
                    {index < arr.length - 1 ? <span className="text-slate-400">→</span> : null}
                  </li>
                ))
              )}
              <li className="shrink-0">
                <Select
                  value=""
                  onChange={(event) => {
                    const role = event.target.value as ReassignTarget;
                    if (!role) return;
                    updateRoute(route.key, [...(form[route.key] as string[]), role]);
                  }}
                  className="w-44"
                  aria-label={`Add role to ${route.label}`}
                >
                  <option value="">Add role…</option>
                  {ROUTE_ROLES.filter((role) => !(form[route.key] as string[]).includes(role)).map((role) => (
                    <option key={role} value={role}>
                      {ROLE_LABEL[role]}
                    </option>
                  ))}
                </Select>
              </li>
            </ol>
          </div>
        ))}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Default technician" hint="Used when a source has no technician">
            <IdentitySelect
              value={form.default_technician_identity_id}
              onChange={(id) => setForm({ ...form, default_technician_identity_id: id })}
              placeholder={form.default_technician_name ?? 'Select identity'}
            />
          </Field>
          <Field
            label="Max open per identity"
            hint="A person at this many open tasks is skipped for new ones (the task goes to the next role). A manual reassign onto them is refused."
          >
            <input
              type="number"
              min={1}
              max={100}
              className="input"
              value={form.max_open_per_identity}
              onChange={(event) => setForm({ ...form, max_open_per_identity: Number(event.target.value) })}
            />
          </Field>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <ToggleRow
            checked={form.fallback_to_admins}
            onChange={(checked) => setForm({ ...form, fallback_to_admins: checked })}
            label="Fall back to administrators"
            hint="When nobody on the route resolves"
          />
          <ToggleRow
            checked={form.allow_self_review}
            onChange={(checked) => setForm({ ...form, allow_self_review: checked })}
            label="Allow self-review"
            hint="Off: an item about the reviewer is locked until an override is approved"
            testId="allow-self-review"
          />
          <ToggleRow
            checked={form.allow_on_behalf}
            onChange={(checked) => setForm({ ...form, allow_on_behalf: checked })}
            label="Allow deciding on behalf"
            hint="Managers may decide for their reports"
          />
          <ToggleRow
            checked={form.require_justification}
            onChange={(checked) => setForm({ ...form, require_justification: checked })}
            label="Require justification"
            hint="A comment is required for every decision"
          />
        </div>

        <RoutePreviewTester onPreview={setPreview} onError={setPreviewError} />
        {previewError ? <p className="text-xs text-rose-600 dark:text-rose-400">{previewError}</p> : null}
        {preview ? (
          <div className="rounded-lg border border-slate-200 px-3 py-2 text-xs dark:border-slate-800" data-testid="route-preview-result">
            Resolves to{' '}
            <span className="font-medium text-slate-900 dark:text-slate-100">
              {preview.identity_name ?? 'nobody'}
            </span>{' '}
            as <Badge tone={preview.is_admin_fallback ? 'amber' : 'indigo'}>{ROLE_LABEL[preview.role ?? ''] ?? preview.role ?? '—'}</Badge>
            <span className="ml-2 text-slate-500 dark:text-slate-400">
              {' '}
              tried: {preview.roles_tried.map((role) => ROLE_LABEL[role] ?? role).join(' → ') || '—'}
              {preview.skipped.length
                ? ` · skipped: ${preview.skipped.map((row) => `${ROLE_LABEL[row.role] ?? row.role} (${row.reason})`).join(', ')}`
                : ''}
            </span>
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-3 border-t border-slate-200 pt-4 dark:border-slate-800">
          {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
          <Button onClick={() => void save()} loading={saving} disabled={!dirty} data-testid="routing-save">
            Save routing
          </Button>
        </div>
      </div>
    </Card>
  );
}

function ToggleRow({
  checked,
  onChange,
  label,
  hint,
  testId,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  hint: string;
  testId?: string;
}) {
  return (
    <label className="flex items-start gap-3 text-sm" data-testid={testId}>
      <span className="mt-0.5">
        <Toggle checked={checked} onChange={onChange} label={label} />
      </span>
      <span>
        <span className="block font-medium text-slate-700 dark:text-slate-200">{label}</span>
        <span className="block text-xs text-slate-500 dark:text-slate-400">{hint}</span>
      </span>
    </label>
  );
}

export function identityLabel(row: RoutingIdentity): string {
  return row.display_name || row.username || row.email || `#${row.id}`;
}

export function IdentitySelect({
  value,
  onChange,
  placeholder,
  excludeId,
  disabled = false,
  testId,
  id,
}: {
  value: number | null;
  onChange: (id: number | null) => void;
  placeholder?: string;
  excludeId?: number;
  disabled?: boolean;
  testId?: string;
  id?: string;
}) {
  const [identities, setIdentities] = useState<RoutingIdentity[]>([]);
  useEffect(() => {
    routingApi
      .identities()
      .then(setIdentities)
      .catch(() => setIdentities([]));
  }, []);
  const options = identities.filter((row) => row.id !== excludeId);
  return (
    <Select
      id={id}
      value={value === null ? '' : String(value)}
      onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}
      disabled={disabled}
      data-testid={testId}
    >
      <option value="">{placeholder ?? 'None'}</option>
      {options.map((row) => (
        <option key={row.id} value={row.id}>
          {row.display_name || row.username}
          {row.display_name && row.username ? ` (@${row.username})` : ''}
        </option>
      ))}
    </Select>
  );
}

function RoutePreviewTester({
  onPreview,
  onError,
}: {
  onPreview: (preview: RoutePreview) => void;
  onError: (message: string | null) => void;
}) {
  const [identityId, setIdentityId] = useState<number | null>(null);
  const [sourceId, setSourceId] = useState<number | null>(null);
  const [route, setRoute] = useState<string>('manager');
  return (
    <div className="rounded-lg border border-dashed border-slate-300 p-3 dark:border-slate-700">
      <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
        <RouteIcon className="h-3.5 w-3.5" /> Try a route
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Role">
          <Select value={route} onChange={(event) => setRoute(event.target.value)} className="w-44">
            {ROUTE_ROLES.map((role) => (
              <option key={role} value={role}>
                {ROLE_LABEL[role]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="About identity">
          <IdentitySelect value={identityId} onChange={setIdentityId} placeholder="Pick identity" />
        </Field>
        <Field label="Source (optional)">
          <SourceSelect value={sourceId} onChange={setSourceId} />
        </Field>
        <Button
          variant="secondary"
          onClick={() => {
            onError(null);
            routingApi
              .preview({ route: [route], identity_id: identityId ?? 0, source_id: sourceId, exclude_identity_id: identityId })
              .then(onPreview)
              .catch((err) => onError(errorMessage(err)));
          }}
          disabled={identityId === null}
          data-testid="route-preview"
        >
          Resolve
        </Button>
      </div>
    </div>
  );
}

function SourceSelect({ value, onChange, id }: { value: number | null; onChange: (id: number | null) => void; id?: string }) {
  const [sources, setSources] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    sourcesApi
      .list({ limit: 100 })
      .then((list) => setSources(list.items.map((row) => ({ id: row.id, name: row.name }))))
      .catch(() => setSources([]));
  }, []);
  return (
    <Select id={id} value={value === null ? '' : String(value)} onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}>
      <option value="">Any</option>
      {sources.map((row) => (
        <option key={row.id} value={row.id}>
          {row.name}
        </option>
      ))}
    </Select>
  );
}
