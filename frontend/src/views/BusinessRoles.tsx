import { useEffect, useState } from 'react';
import { Hand, Plus, Sparkles, Users } from 'lucide-react';
import { accessProfilesApi, businessRolesApi, identitiesApi } from '../api';
import type {
  AccessProfile,
  BusinessRole,
  BusinessRoleMember,
  CooccurrenceSuggestion,
  Identity,
} from '../api/types';
import { useAsync, errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { WhoHasPanel } from '../components/governance/WhoHasPanel';
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Input,
  Modal,
  Select,
  Textarea,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';

export function BusinessRoles() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<BusinessRole | null | 'new'>(null);
  const [suggestionIds, setSuggestionIds] = useState<number[]>([]);
  const [viewing, setViewing] = useState<BusinessRole | null>(null);
  const list = useAsync(() => businessRolesApi.list(), []);

  const remove = async (role: BusinessRole) => {
    if (!window.confirm(`Delete business role "${role.name}"?`)) return;
    try {
      await businessRolesApi.remove(role.id);
      toast('success', 'Business role deleted');
      void list.reload();
    } catch (err) {
      toast('error', 'Delete failed', errorMessage(err));
    }
  };

  const columns: Column<BusinessRole>[] = [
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
    {
      key: 'members',
      header: 'Members',
      sortValue: (row) => row.member_count,
      render: (row) => <Badge tone="indigo">{row.member_count}</Badge>,
    },
    {
      key: 'profiles',
      header: 'Access profiles',
      sortValue: (row) => row.access_profiles.length,
      render: (row) => <span>{row.access_profiles.length}</span>,
    },
    {
      key: 'birthright',
      header: 'Birthright',
      sortValue: (row) => (row.birthright_enabled ? 1 : 0),
      render: (row) =>
        row.birthright_enabled ? <Badge tone="emerald">On</Badge> : <Badge tone="slate">Off</Badge>,
    },
    {
      key: 'active',
      header: 'Status',
      render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>),
    },
    {
      key: 'actions',
      header: '',
      sortable: false,
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button variant="ghost" className="px-2 py-1 text-xs" onClick={(event) => { event.stopPropagation(); setEditing(row); }} disabled={!isAdmin}>Edit</Button>
          <Button variant="ghost" className="px-2 py-1 text-xs text-rose-600 dark:text-rose-400" onClick={(event) => { event.stopPropagation(); void remove(row); }} disabled={!isAdmin}>Delete</Button>
        </div>
      ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeletonInline />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Business roles</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Bundle access profiles into a role with an owner and attribute-based membership.
          </p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => { setSuggestionIds([]); setEditing('new'); }} disabled={!isAdmin}>
          New business role
        </Button>
      </div>

      <SuggestionsPanel onCreate={(ids) => { setSuggestionIds(ids); setEditing('new'); }} />

      <DataTable
        columns={columns}
        rows={list.data ?? []}
        loading={list.loading}
        onRowClick={(row) => setViewing(row)}
        rowKey={(row) => row.id}
        emptyTitle="No business roles yet"
        emptyDescription="A business role groups access profiles that belong together, so you can grant and certify them as one thing."
        emptyAction={
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => { setSuggestionIds([]); setEditing('new'); }} disabled={!isAdmin}>
            Create business role
          </Button>
        }
      />

      <RoleModal
        open={editing !== null}
        role={editing === 'new' ? null : editing}
        suggestionIds={suggestionIds}
        onClose={() => { setEditing(null); setSuggestionIds([]); }}
        onSaved={() => {
          setEditing(null);
          setSuggestionIds([]);
          void list.reload();
          toast('success', editing === 'new' ? 'Business role created' : 'Business role updated');
        }}
      />

      <RoleDetailModal
        role={viewing}
        onClose={() => setViewing(null)}
        onChanged={() => void list.reload()}
      />
    </div>
  );
}

function PageSkeletonInline() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 4 }).map((_, index) => (
        <div key={index} className="h-14 animate-pulse rounded-lg bg-slate-100 dark:bg-slate-800" />
      ))}
    </div>
  );
}

function SuggestionsPanel({ onCreate }: { onCreate: (ids: number[]) => void }) {
  const suggestions = useAsync(() => businessRolesApi.suggestions(), []);
  if (!suggestions.data || suggestions.data.length === 0) return null;
  return (
    <Card>
      <div className="flex items-center gap-2 pb-2">
        <Sparkles className="h-4 w-4 text-indigo-500" />
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Suggested roles</h3>
        <span className="text-xs text-slate-500 dark:text-slate-400">from access profiles frequently assigned together</span>
      </div>
      <div className="flex flex-wrap gap-2">
        {suggestions.data.map((item: CooccurrenceSuggestion) => (
          <button
            key={item.name}
            type="button"
            onClick={() => onCreate(item.access_profile_ids)}
            className="rounded-lg border border-slate-200 px-3 py-2 text-left text-sm hover:border-indigo-400 hover:bg-indigo-50 dark:border-slate-700 dark:hover:border-indigo-500 dark:hover:bg-indigo-500/10"
          >
            <span className="font-medium text-slate-800 dark:text-slate-100">{item.name}</span>
            <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">{item.shared_holder_count} shared holders</span>
          </button>
        ))}
      </div>
    </Card>
  );
}

function RoleModal({
  open,
  role,
  suggestionIds,
  onClose,
  onSaved,
}: {
  open: boolean;
  role: BusinessRole | null;
  suggestionIds?: number[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [ownerId, setOwnerId] = useState<string>('');
  const [isActive, setIsActive] = useState(true);
  const [birthright, setBirthright] = useState(false);
  const [ruleText, setRuleText] = useState('');
  const [selected, setSelected] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const profiles = useAsync(() => accessProfilesApi.list(), []);
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), []);

  useEffect(() => {
    if (!open) return;
    setName(role?.name ?? '');
    setDescription(role?.description ?? '');
    setOwnerId(role?.owner_identity_id != null ? String(role.owner_identity_id) : '');
    setIsActive(role?.is_active ?? true);
    setBirthright(role?.birthright_enabled ?? false);
    setRuleText(role?.membership_rule ? JSON.stringify(role.membership_rule, null, 2) : '');
    setSelected(role ? role.access_profiles.map((item) => item.id) : suggestionIds ?? []);
    setError(null);
  }, [open, role, suggestionIds]);

  const submit = async () => {
    setSaving(true);
    setError(null);
    let membershipRule: Record<string, unknown> | null = null;
    if (ruleText.trim()) {
      try {
        membershipRule = JSON.parse(ruleText) as Record<string, unknown>;
      } catch {
        setError('Membership rule must be valid JSON, e.g. {"all":[{"attribute":"department","op":"eq","value":"Engineering"}]}');
        setSaving(false);
        return;
      }
    }
    try {
      const body = {
        name,
        description: description || null,
        owner_identity_id: ownerId ? Number(ownerId) : null,
        is_active: isActive,
        birthright_enabled: birthright,
        membership_rule: membershipRule,
        access_profile_ids: selected,
      };
      if (role) {
        await businessRolesApi.update(role.id, body);
      } else {
        await businessRolesApi.create(body);
      }
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const profileItems: AccessProfile[] = profiles.data ?? [];
  const identityItems: Identity[] = identities.data?.items ?? [];

  return (
    <Modal
      open={open}
      title={role ? 'Edit business role' : 'New business role'}
      description="A business role bundles access profiles from any source and resolves its members from an attribute rule plus manual assignments."
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!name || selected.length === 0}>
            {role ? 'Save changes' : 'Create role'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Name">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Engineering baseline" autoFocus />
        </Field>
        <Field label="Description">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Standard engineering access" />
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Owner">
            <Select value={ownerId} onChange={(event) => setOwnerId(event.target.value)}>
              <option value="">No owner…</option>
              {identityItems.map((identity) => (
                <option key={identity.id} value={identity.id}>{identity.display_name || identity.username}</option>
              ))}
            </Select>
          </Field>
          <div className="flex items-end gap-4 pb-2">
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input type="checkbox" className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500" checked={isActive} onChange={(event) => setIsActive(event.target.checked)} />
              Active
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input type="checkbox" className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500" checked={birthright} onChange={(event) => setBirthright(event.target.checked)} />
              Birthright
            </label>
          </div>
        </div>
        <Field
          label="Membership rule"
          hint='JSON: {"all":[...],"any":[...]} with conditions {"attribute","op","value"} — op ∈ eq, ne, contains, starts_with, ends_with, in, exists.'
        >
          <Textarea
            value={ruleText}
            onChange={(event) => setRuleText(event.target.value)}
            placeholder='{"all":[{"attribute":"department","op":"eq","value":"Engineering"}]}'
            className="font-mono text-xs"
          />
        </Field>
        <div>
          <div className="mb-2 flex items-center justify-between">
            <p className="label mb-0">Access profiles</p>
            <span className="text-xs text-slate-500 dark:text-slate-400">{selected.length} selected</span>
          </div>
          <div className="max-h-56 space-y-1 overflow-y-auto rounded-lg border border-slate-200 p-2 dark:border-slate-800">
            {profileItems.map((profile) => {
              const checked = selected.includes(profile.id);
              return (
                <label key={profile.id} className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm ${checked ? 'bg-indigo-50 dark:bg-indigo-500/10' : 'hover:bg-slate-50 dark:hover:bg-slate-800'}`}>
                  <input
                    type="checkbox"
                    className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                    checked={checked}
                    onChange={() => setSelected((current) => (current.includes(profile.id) ? current.filter((value) => value !== profile.id) : [...current, profile.id]))}
                  />
                  <span className="flex-1 text-slate-800 dark:text-slate-200">{profile.name}</span>
                  <span className="text-xs text-slate-400">{profile.entitlements.length} entitlements</span>
                </label>
              );
            })}
          </div>
        </div>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}

function RoleDetailModal({
  role,
  onClose,
  onChanged,
}: {
  role: BusinessRole | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [adding, setAdding] = useState('');
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), []);

  if (!role) return null;

  const addMember = async () => {
    if (!adding) return;
    try {
      await businessRolesApi.addMember(role.id, Number(adding));
      setAdding('');
      toast('success', 'Member added');
      onChanged();
    } catch (err) {
      toast('error', 'Add member failed', errorMessage(err));
    }
  };

  const removeMember = async (member: BusinessRoleMember) => {
    try {
      await businessRolesApi.removeMember(role.id, member.id);
      toast('success', 'Member removed');
      onChanged();
    } catch (err) {
      toast('error', 'Remove member failed', errorMessage(err));
    }
  };

  const generate = async () => {
    try {
      const result = await businessRolesApi.generateBirthright(role.id);
      toast(
        'success',
        `Birthright: ${result.auto_approved} auto-approved, ${result.routed} routed, ${result.skipped} skipped`,
      );
      onChanged();
    } catch (err) {
      toast('error', 'Birthright failed', errorMessage(err));
    }
  };

  const identityItems: Identity[] = identities.data?.items ?? [];
  const manualMembers = role.members.filter((member) => member.source === 'manual');

  return (
    <Modal open title={role.name} description={role.description ?? undefined} onClose={onClose} size="lg">
      <div className="space-y-5">
        <WhoHasPanel selector={{ business_role_id: role.id }} kind="business role" />
        <div className="grid grid-cols-3 gap-3">
          <Card><p className="text-2xl font-semibold text-slate-900 dark:text-slate-50">{role.member_count}</p><p className="text-xs text-slate-500">Members</p></Card>
          <Card><p className="text-2xl font-semibold text-slate-900 dark:text-slate-50">{role.access_profiles.length}</p><p className="text-xs text-slate-500">Access profiles</p></Card>
          <Card><p className="text-2xl font-semibold text-slate-900 dark:text-slate-50">{role.birthright_enabled ? 'On' : 'Off'}</p><p className="text-xs text-slate-500">Birthright</p></Card>
        </div>

        <div>
          <h4 className="mb-1 text-sm font-semibold text-slate-900 dark:text-slate-100">Access profiles</h4>
          <div className="flex flex-wrap gap-2">
            {role.access_profiles.length === 0 ? <span className="text-sm text-slate-500">None</span> : role.access_profiles.map((profile) => <Badge key={profile.id} tone="indigo">{profile.name}</Badge>)}
          </div>
        </div>

        <div>
          <h4 className="mb-1 text-sm font-semibold text-slate-900 dark:text-slate-100">Membership rule</h4>
          <pre className="overflow-x-auto rounded-lg bg-slate-100 p-3 text-xs text-slate-700 dark:bg-slate-800 dark:text-slate-300">{role.membership_rule ? JSON.stringify(role.membership_rule, null, 2) : 'None (manual members only)'}</pre>
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Members</h4>
            {isAdmin ? (
              <div className="flex gap-2">
                <Select value={adding} onChange={(event) => setAdding(event.target.value)}>
                  <option value="">Add manual member…</option>
                  {identityItems.map((identity) => (
                    <option key={identity.id} value={identity.id}>{identity.display_name || identity.username}</option>
                  ))}
                </Select>
                <Button variant="secondary" onClick={() => void addMember()} disabled={!adding} icon={<Plus className="h-4 w-4" />}>Add</Button>
                <Button onClick={() => void generate()} icon={<Hand className="h-4 w-4" />} disabled={!role.birthright_enabled}>Generate birthright</Button>
              </div>
            ) : null}
          </div>
          {role.members.length === 0 ? (
            <EmptyState icon={<Users className="h-5 w-5" />} title="No members" description="Members appear when the rule matches or someone is added manually." />
          ) : (
            <div className="divide-y divide-slate-200 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
              {role.members.map((member) => (
                <div key={member.id} className="flex items-center justify-between px-3 py-2">
                  <div>
                    <p className="text-sm text-slate-800 dark:text-slate-200">{member.display_name || member.username}</p>
                    <p className="text-xs text-slate-500">{member.username}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge tone={member.source === 'rule' ? 'indigo' : 'slate'}>{member.source}</Badge>
                    {isAdmin && member.source === 'manual' ? (
                      <Button variant="ghost" className="px-2 py-1 text-xs text-rose-600 dark:text-rose-400" onClick={() => void removeMember(member)}>Remove</Button>
                    ) : null}
                  </div>
                </div>
              ))}
              {manualMembers.length === 0 && role.members.length > 0 ? (
                <p className="px-3 py-2 text-xs text-slate-500">All members come from the rule; rule members cannot be removed here.</p>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
