import { useEffect, useState } from 'react';
import { Hand, Layers, Plus } from 'lucide-react';
import { accessProfilesApi, entitlementsApi, identitiesApi, sourcesApi } from '../api';
import type { AccessProfile, Entitlement, Identity, Source } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, EmptyState, Field, Input, Modal, PageSkeleton, Select, Textarea, useToast } from '../components/ui';
import { ProfileDetailDrawer } from '../components/access-profiles/ProfileDetailDrawer';
import { RequestAccessModal } from '../components/requests/RequestAccessModal';
import { roleLabel } from '../components/requests/parts';
import type { Column } from '../components/ui';

const ROUTE_ROLES = ['manager', 'source_owner', 'technician', 'administrator', 'other'] as const;
type RouteRole = (typeof ROUTE_ROLES)[number];

const ROUTE_PRESETS: { label: string; roles: RouteRole[] }[] = [
  { label: 'Manager', roles: ['manager'] },
  { label: 'Manager + source owner', roles: ['manager', 'source_owner'] },
  { label: 'Source owner', roles: ['source_owner'] },
  { label: 'Technician', roles: ['technician'] },
];

type ReminderChoice = 'policy' | 'minutes' | 'hours' | 'days';
const REMINDER_CHOICES: { value: ReminderChoice; label: string }[] = [
  { value: 'policy', label: 'Policy schedule (default)' },
  { value: 'minutes', label: 'Every 5 minutes' },
  { value: 'hours', label: 'Every 4 hours' },
  { value: 'days', label: 'Every 3 days' },
];

function reminderChoice(policy: Record<string, unknown> | null | undefined): ReminderChoice {
  const every = policy?.repeat_every;
  const unit = policy?.repeat_unit;
  if (every === 5 && unit === 'minutes') return 'minutes';
  if (every === 4 && unit === 'hours') return 'hours';
  if (every === 3 && unit === 'days') return 'days';
  return 'policy';
}

function reminderPolicy(choice: ReminderChoice): Record<string, unknown> {
  if (choice === 'minutes') return { repeat_every: 5, repeat_unit: 'minutes' };
  if (choice === 'hours') return { repeat_every: 4, repeat_unit: 'hours' };
  if (choice === 'days') return { repeat_every: 3, repeat_unit: 'days' };
  return {};
}

export function AccessProfiles() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<AccessProfile | null | 'new'>(null);
  const [viewing, setViewing] = useState<AccessProfile | null>(null);
  const [requesting, setRequesting] = useState<AccessProfile | null>(null);
  const list = useAsync(() => accessProfilesApi.list(), []);

  const remove = async (profile: AccessProfile) => {
    if (!window.confirm(`Delete access profile "${profile.name}"?`)) return;
    try {
      await accessProfilesApi.remove(profile.id);
      toast('success', 'Access profile deleted');
      void list.reload();
    } catch (err) {
      toast('error', 'Delete failed', errorMessage(err));
    }
  };

  const columns: Column<AccessProfile>[] = [
    {
      key: 'name',
      header: 'Name',
      sortValue: (row) => row.name,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-900 dark:text-slate-100">{row.name}</p>
          {row.description ? <p className="text-xs text-slate-500 dark:text-slate-400">{row.description}</p> : null}
        </div>
      ),
    },
    { key: 'source', header: 'Source', sortValue: (row) => row.source_id, render: (row) => `Source #${row.source_id}` },
    { key: 'entitlements', header: 'Entitlements', sortValue: (row) => row.entitlements.length, render: (row) => <Badge tone="slate">{row.entitlements.length}</Badge> },
    { key: 'holders', header: 'Holders', sortValue: (row) => row.holder_count, render: (row) => row.holder_count },
    { key: 'active', header: 'Status', render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>) },
    {
      key: 'requestable',
      header: 'Requestable',
      sortValue: (row) => (row.requestable === false ? 0 : 1),
      render: (row) =>
        row.requestable === false ? (
          <Badge tone="slate">Not requestable</Badge>
        ) : row.approval_route && row.approval_route.length === 0 ? (
          <Badge tone="slate" title="No approver on this profile">Route empty</Badge>
        ) : row.approval_route ? (
          <Badge tone="indigo" title={row.approval_route.map(roleLabel).join(' → ')}>Custom route</Badge>
        ) : (
          <Badge tone="indigo">Default route</Badge>
        ),
    },
    {
      key: 'actions',
      header: '',
      sortable: false,
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button
            variant="ghost"
            className="px-2 py-1 text-xs text-indigo-600 dark:text-indigo-400"
            icon={<Hand className="h-3.5 w-3.5" />}
            onClick={(event) => { event.stopPropagation(); setRequesting(row); }}
            disabled={row.requestable === false || !row.is_active}
            data-testid="profile-request"
          >
            Request
          </Button>
          <Button variant="ghost" className="px-2 py-1 text-xs" onClick={(event) => { event.stopPropagation(); setEditing(row); }} disabled={!isAdmin}>Edit</Button>
          <Button variant="ghost" className="px-2 py-1 text-xs text-rose-600 dark:text-rose-400" onClick={(event) => { event.stopPropagation(); void remove(row); }} disabled={!isAdmin}>Delete</Button>
        </div>
      ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Access profiles</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Bundle entitlements from one source into a reusable, named access package.</p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => setEditing('new')} disabled={!isAdmin}>
          New access profile
        </Button>
      </div>

      <DataTable
        columns={columns}
        rows={list.data ?? []}
        loading={list.loading}
        onRowClick={(row) => setViewing(row)}
        rowKey={(row) => row.id}
        emptyTitle="No access profiles yet"
        emptyDescription="Create a profile to bundle entitlements that are commonly granted together."
        emptyAction={
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => setEditing('new')} disabled={!isAdmin}>
            Create access profile
          </Button>
        }
      />

      <ProfileDetailDrawer
        profile={viewing}
        onClose={() => setViewing(null)}
        onChanged={() => void list.reload()}
        onRequest={setRequesting}
      />

      <RequestAccessModal
        open={requesting !== null}
        profile={requesting}
        onClose={() => setRequesting(null)}
        onSubmitted={() => void list.reload()}
      />

      <ProfileModal
        open={editing !== null}
        profile={editing === 'new' ? null : editing}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          void list.reload();
          toast('success', editing === 'new' ? 'Access profile created' : 'Access profile updated');
        }}
      />
    </div>
  );
}

function ProfileModal({
  open,
  profile,
  onClose,
  onSaved,
}: {
  open: boolean;
  profile: AccessProfile | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [selected, setSelected] = useState<number[]>([]);
  const [isActive, setIsActive] = useState(true);
  const [requestable, setRequestable] = useState(true);
  // null = inherit the default approval route; [] = explicit empty route.
  const [customRoute, setCustomRoute] = useState(false);
  const [route, setRoute] = useState<RouteRole[]>([]);
  const [otherId, setOtherId] = useState<number | null>(null);
  const [reminder, setReminder] = useState<ReminderChoice>('policy');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), []);
  const entitlements = useAsync(
    () => entitlementsApi.list({ source_id: sourceId ? Number(sourceId) : undefined, limit: 200 }),
    [sourceId],
  );

  useEffect(() => {
    if (!open) return;
    setName(profile?.name ?? '');
    setDescription(profile?.description ?? '');
    setSourceId(profile ? String(profile.source_id) : '');
    setSelected(profile?.entitlements.map((item) => item.id) ?? []);
    setIsActive(profile?.is_active ?? true);
    setRequestable(profile?.requestable ?? true);
    setCustomRoute(profile?.approval_route != null);
    setRoute((profile?.approval_route ?? []).filter((role): role is RouteRole => (ROUTE_ROLES as readonly string[]).includes(role)));
    setOtherId(profile?.route_other_identity_id ?? null);
    setReminder(reminderChoice(profile?.reminder_policy));
    setError(null);
  }, [open, profile]);

  function toggleRoute(role: RouteRole, checked: boolean) {
    setRoute((current) => (checked ? [...current.filter((item) => item !== role), role] : current.filter((item) => item !== role)));
  }

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      if (profile) {
        await accessProfilesApi.update(profile.id, {
          name,
          description: description || null,
          entitlement_ids: selected,
          is_active: isActive,
          requestable,
          approval_route: customRoute ? route : null,
          route_other_identity_id: customRoute && route.includes('other') ? otherId : null,
          reminder_policy: reminderPolicy(reminder),
        });
      } else {
        await accessProfilesApi.create({
          name,
          description: description || null,
          source_id: Number(sourceId),
          entitlement_ids: selected,
          is_active: isActive,
          requestable,
          approval_route: customRoute ? route : null,
          route_other_identity_id: customRoute && route.includes('other') ? otherId : null,
          reminder_policy: reminderPolicy(reminder),
        });
      }
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const sourceItems: Source[] = sources.data?.items ?? [];
  const entitlementItems: Entitlement[] = entitlements.data?.items ?? [];
  const identityItems: Identity[] = identities.data?.items ?? [];

  return (
    <Modal
      open={open}
      title={profile ? 'Edit access profile' : 'New access profile'}
      description="All entitlements in a profile must belong to the same source."
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!name || selected.length === 0}>
            {profile ? 'Save changes' : 'Create profile'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Name">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Engineering baseline" autoFocus />
        </Field>
        <Field label="Description">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Standard engineering access bundle" />
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Source" hint={profile ? 'Cannot change after creation' : undefined}>
            <Select value={sourceId} onChange={(event) => { setSourceId(event.target.value); setSelected([]); }} disabled={Boolean(profile)}>
              <option value="">Select a source…</option>
              {sourceItems.map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </Select>
          </Field>
          <div className="flex items-end pb-2">
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input type="checkbox" className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500" checked={isActive} onChange={(event) => setIsActive(event.target.checked)} />
              Active
            </label>
          </div>
        </div>
        <div>
          <div className="mb-2 flex items-center justify-between">
            <p className="label mb-0">Entitlements</p>
            <span className="text-xs text-slate-500 dark:text-slate-400">{selected.length} selected</span>
          </div>
          {!sourceId ? (
            <p className="rounded-lg border border-dashed border-slate-300 p-4 text-center text-sm text-slate-500 dark:border-slate-700 dark:text-slate-400">
              Pick a source to list its entitlements.
            </p>
          ) : entitlements.loading ? (
            <Card>
              <div className="space-y-2">
                {Array.from({ length: 4 }).map((_, index) => (
                  <div key={index} className="h-9 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
                ))}
              </div>
            </Card>
          ) : entitlementItems.length === 0 ? (
            <EmptyState icon={<Layers className="h-5 w-5" />} title="No entitlements on this source" description="Aggregate accounts with groups or roles first." />
          ) : (
            <div className="max-h-64 space-y-1 overflow-y-auto rounded-lg border border-slate-200 p-2 dark:border-slate-800">
              {entitlementItems.map((item) => {
                const checked = selected.includes(item.id);
                return (
                  <label key={item.id} className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm ${checked ? 'bg-indigo-50 dark:bg-indigo-500/10' : 'hover:bg-slate-50 dark:hover:bg-slate-800'}`} data-testid="profile-entitlement-row">
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      checked={checked}
                      onChange={() => setSelected((current) => (current.includes(item.id) ? current.filter((value) => value !== item.id) : [...current, item.id]))}
                    />
                    <span className="flex-1 text-slate-800 dark:text-slate-200">{item.display_name ?? item.name}</span>
                    <Badge tone="slate" className="capitalize">{item.entitlement_type.replace('_', ' ')}</Badge>
                    {item.is_privileged ? <Badge tone="rose" title={item.catalog ? `${item.catalog.role_name} (${item.catalog.vendor ?? item.catalog.vendor_code})` : 'Set manually'}>Privileged{item.catalog ? ' · catalog' : ''}</Badge> : null}
                    <span className="text-xs text-slate-400" title={`${item.holder_count} ${item.holder_count === 1 ? 'identity holds' : 'identities hold'} this entitlement`}>
                      {item.holder_count} {item.holder_count === 1 ? 'holder' : 'holders'}
                    </span>
                  </label>
                );
              })}
            </div>
          )}
        </div>
        <fieldset className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
          <legend className="px-1 text-sm font-medium text-slate-700 dark:text-slate-300">Request settings</legend>
          <div className="space-y-3">
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                checked={requestable}
                onChange={(event) => setRequestable(event.target.checked)}
                data-testid="profile-requestable"
              />
              People can request this profile
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                checked={customRoute}
                onChange={(event) => setCustomRoute(event.target.checked)}
                data-testid="profile-custom-route"
              />
              Override the approval route for this profile
            </label>
            {customRoute ? (
              <div className="space-y-2 pl-6">
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {route.length === 0
                    ? 'Empty route: only allowed when no entitlement is privileged — nobody is asked to approve.'
                    : 'Every checked role gets its own approval; all of them must approve.'}
                </p>
                <div className="flex flex-wrap gap-1.5" data-testid="profile-route-presets">
                  {ROUTE_PRESETS.map((preset) => {
                    const active = route.length === preset.roles.length && preset.roles.every((role) => route.includes(role));
                    return (
                      <button
                        key={preset.label}
                        type="button"
                        onClick={() => {
                          setRoute(preset.roles);
                          if (!preset.roles.includes('other')) setOtherId(null);
                        }}
                        className={`rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
                          active
                            ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300'
                            : 'border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800'
                        }`}
                        aria-pressed={active}
                        data-testid={`profile-route-preset-${preset.roles.join('-')}`}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                  <span className="self-center text-xs text-slate-400 dark:text-slate-500">or pick roles:</span>
                </div>
                {ROUTE_ROLES.map((role) => (
                  <label key={role} className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      checked={route.includes(role)}
                      onChange={(event) => toggleRoute(role, event.target.checked)}
                      data-testid={`profile-route-${role}`}
                    />
                    {roleLabel(role)}
                  </label>
                ))}
                {route.includes('other') ? (
                  <Field label="Other approver" hint="Pick the identity that approves as “other”.">
                    <Select
                      value={otherId ?? ''}
                      onChange={(event) => setOtherId(event.target.value ? Number(event.target.value) : null)}
                      data-testid="profile-route-other"
                    >
                      <option value="">Select an identity…</option>
                      {identityItems.map((identity) => (
                        <option key={identity.id} value={identity.id}>
                          {identity.display_name || identity.username}
                        </option>
                      ))}
                    </Select>
                  </Field>
                ) : null}
              </div>
            ) : (
              <p className="pl-6 text-xs text-slate-500 dark:text-slate-400">Uses the default approval route from the routing settings.</p>
            )}
            <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="profile-privileged-note">
              Privileged profiles always need an approver; nobody approves their own access without an admin override.
            </p>
            <Field
              label="Approval reminders"
              hint="Replaces the policy's repeat interval for this profile's requests; escalation and the cap still come from the policy."
            >
              <Select
                value={reminder}
                onChange={(event) => setReminder(event.target.value as ReminderChoice)}
                data-testid="profile-reminder"
              >
                {REMINDER_CHOICES.map((choice) => (
                  <option key={choice.value} value={choice.value}>
                    {choice.label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </fieldset>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
