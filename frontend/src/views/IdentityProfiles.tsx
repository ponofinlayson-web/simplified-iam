import { useState } from 'react';
import { KeyRound, Plus } from 'lucide-react';
import { profilesApi, sourcesApi } from '../api';
import type { IdentityProfile, Source } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, DataTable, Field, Input, Modal, PageSkeleton, Select, useToast } from '../components/ui';
import type { Column } from '../components/ui';

const AUTH_MODES = [
  { value: 'local', label: 'Local (password managed here)' },
  { value: 'ldap', label: 'Directory (pass-through authentication)' },
  { value: 'entra_oidc', label: 'Microsoft Entra ID' },
];

export function IdentityProfiles() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<IdentityProfile | 'new' | null>(null);
  const list = useAsync(() => profilesApi.list(), []);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const sourceName = (id: number) => (sources.data?.items ?? []).find((item) => item.id === id)?.name ?? `#${id}`;

  const columns: Column<IdentityProfile>[] = [
    {
      key: 'name',
      header: 'Profile',
      sortValue: (row) => row.name,
      render: (row) => (
        <button
          type="button"
          className="text-left"
          onClick={() => setEditing(row)}
          disabled={!isAdmin}
        >
          <p className="font-medium text-slate-900 hover:text-indigo-600 disabled:hover:text-slate-900 dark:text-slate-100 dark:hover:text-indigo-400">
            {row.name}
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400">Priority {row.priority} · {row.attribute_mappings.length} mappings</p>
        </button>
      ),
    },
    {
      key: 'source',
      header: 'Source',
      sortValue: (row) => row.source_id,
      render: (row) => sourceName(row.source_id),
    },
    {
      key: 'auth',
      header: 'Authentication',
      sortValue: (row) => row.auth_mode,
      render: (row) =>
        row.auth_mode === 'ldap' ? (
          <Badge tone="indigo">
            <KeyRound className="mr-1 h-3 w-3" /> Directory
          </Badge>
        ) : row.auth_mode === 'entra_oidc' ? (
          <Badge tone="indigo">
            <KeyRound className="mr-1 h-3 w-3" /> Entra SSO
          </Badge>
        ) : (
          <Badge tone="slate">{row.auth_mode}</Badge>
        ),
    },
    { key: 'identities', header: 'Identities', sortValue: (row) => row.identity_count, render: (row) => row.identity_count },
    {
      key: 'active',
      header: 'Status',
      render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Identity profiles</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Authoritative sources, how their attributes become identity fields, and how those users sign in.
          </p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => setEditing('new')} disabled={!isAdmin}>
          New profile
        </Button>
      </div>

      <DataTable
        columns={columns}
        rows={list.data ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        emptyTitle="No identity profiles"
        emptyDescription="Mark a source as authoritative to create its profile automatically."
      />

      <ProfileModal
        key={editing === 'new' ? 'new' : editing?.id ?? 'closed'}
        open={editing !== null}
        profile={editing === 'new' ? null : editing}
        sources={sources.data?.items ?? []}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          void list.reload();
          toast('success', editing === 'new' ? 'Identity profile created' : 'Identity profile updated');
        }}
      />
    </div>
  );
}

function ProfileModal({
  open,
  profile,
  sources,
  onClose,
  onSaved,
}: {
  open: boolean;
  profile: IdentityProfile | null;
  sources: Source[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const isEdit = profile !== null;
  const [name, setName] = useState(profile?.name ?? '');
  const [sourceId, setSourceId] = useState(profile ? String(profile.source_id) : '');
  const [priority, setPriority] = useState(profile?.priority ?? 10);
  const [authMode, setAuthMode] = useState(profile?.auth_mode ?? 'local');
  const [authSourceId, setAuthSourceId] = useState(profile?.auth_source_id ? String(profile.auth_source_id) : '');
  const [ptaUsernameAttr, setPtaUsernameAttr] = useState(profile?.pta_username_attr ?? '');
  const [isActive, setIsActive] = useState(profile?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const authoritativeSources = sources.filter((source) => source.is_authoritative);
  const ldapSources = sources.filter((source) => source.source_type === 'ldap');
  const selectedAuthSource = sources.find((source) => String(source.id) === authSourceId);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      const payload = {
        name,
        source_id: Number(sourceId),
        priority,
        auth_mode: authMode,
        auth_source_id: authMode === 'ldap' && authSourceId ? Number(authSourceId) : null,
        pta_username_attr: authMode === 'ldap' && ptaUsernameAttr ? ptaUsernameAttr : null,
        attribute_mappings: profile?.attribute_mappings ?? [],
        is_active: isActive,
      };
      if (isEdit) {
        await profilesApi.update(profile.id, payload);
      } else {
        await profilesApi.create(payload);
      }
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={isEdit ? 'Edit identity profile' : 'New identity profile'}
      description="An identity profile owns the identities created from an authoritative source."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!name || !sourceId}>
            {isEdit ? 'Save' : 'Create'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Name">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Corporate employees" autoFocus />
        </Field>
        <Field label="Authoritative source" hint="Each source can have at most one profile">
          <Select value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
            <option value="">Select a source…</option>
            {authoritativeSources.map((source) => (
              <option key={source.id} value={source.id}>{source.name}</option>
            ))}
          </Select>
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Priority" hint="Lower wins when several profiles claim an identity">
            <Input type="number" value={priority} onChange={(event) => setPriority(Number(event.target.value))} />
          </Field>
          <Field label="Authentication mode">
            <Select value={authMode} onChange={(event) => setAuthMode(event.target.value)}>
              {AUTH_MODES.map((mode) => (
                <option key={mode.value} value={mode.value}>{mode.label}</option>
              ))}
            </Select>
          </Field>
        </div>

        {authMode === 'entra_oidc' ? (
          <div className="space-y-3 rounded-xl border border-sky-200 bg-sky-50/40 p-4 dark:border-sky-500/30 dark:bg-sky-500/5">
            <div>
              <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Microsoft Entra ID single sign-on</p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Users sign in with &quot;Sign in with Microsoft&quot;. The identity provider must be configured with the
                <span className="font-mono"> SIA_ENTRA_OIDC_*</span> environment variables; the verified ID token claim
                (preferred_username, falling back to email) is matched against identity usernames and emails.
              </p>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              The bootstrap administrator always keeps a local password as an escape hatch.
            </p>
          </div>
        ) : null}

        {authMode === 'ldap' ? (
          <div className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 dark:border-indigo-500/30 dark:bg-indigo-500/5">
            <div>
              <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Directory sign-in (pass-through authentication)</p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Users sign in with their directory password. Simplified-IAM resolves their DN with a service account, then binds as
                them. Passwords are never stored.
              </p>
            </div>
            <Field label="Auth source" hint="The LDAP source whose users can sign in">
              <Select value={authSourceId} onChange={(event) => setAuthSourceId(event.target.value)}>
                <option value="">Select an LDAP source…</option>
                {ldapSources.map((source) => (
                  <option key={source.id} value={source.id}>{source.name}</option>
                ))}
              </Select>
            </Field>
            <Field
              label="Username attribute"
              hint={
                selectedAuthSource
                  ? `Defaults to the source's account attribute (${
                      (selectedAuthSource.connector_config as Record<string, unknown>).account_attr ?? 'sAMAccountName'
                    })`
                  : 'Defaults to the auth source account attribute'
              }
            >
              <Input value={ptaUsernameAttr} onChange={(event) => setPtaUsernameAttr(event.target.value)} placeholder="uid" />
            </Field>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              The bootstrap administrator always keeps a local password as an escape hatch.
            </p>
          </div>
        ) : null}

        <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />
          Profile active
        </label>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
