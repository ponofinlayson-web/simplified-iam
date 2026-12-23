import { useState } from 'react';
import { Plus } from 'lucide-react';
import { profilesApi, sourcesApi } from '../api';
import type { IdentityProfile } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, DataTable, Field, Input, Modal, PageSkeleton, Select, useToast } from '../components/ui';
import type { Column } from '../components/ui';

const AUTH_MODES = ['local', 'ldap', 'entra_oidc'];

export function IdentityProfiles() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [creating, setCreating] = useState(false);
  const list = useAsync(() => profilesApi.list(), []);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);

  const columns: Column<IdentityProfile>[] = [
    {
      key: 'name',
      header: 'Profile',
      sortValue: (row) => row.name,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-900 dark:text-slate-100">{row.name}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">Priority {row.priority} · {row.attribute_mappings.length} mappings</p>
        </div>
      ),
    },
    { key: 'source', header: 'Source', sortValue: (row) => row.source_id, render: (row) => (sources.data?.items ?? []).find((item) => item.id === row.source_id)?.name ?? `#${row.source_id}` },
    { key: 'auth', header: 'Auth mode', sortValue: (row) => row.auth_mode, render: (row) => <Badge tone="slate">{row.auth_mode}</Badge> },
    { key: 'identities', header: 'Identities', sortValue: (row) => row.identity_count, render: (row) => row.identity_count },
    { key: 'active', header: 'Status', render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Inactive</Badge>) },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Identity profiles</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Authoritative sources and how their attributes become identity fields.</p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)} disabled={!isAdmin}>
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

      <CreateProfileModal
        open={creating}
        sources={sources.data?.items ?? []}
        onClose={() => setCreating(false)}
        onCreated={() => {
          setCreating(false);
          void list.reload();
          toast('success', 'Identity profile created');
        }}
      />
    </div>
  );
}

function CreateProfileModal({
  open,
  sources,
  onClose,
  onCreated,
}: {
  open: boolean;
  sources: { id: number; name: string; is_authoritative: boolean }[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const [name, setName] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [priority, setPriority] = useState(10);
  const [authMode, setAuthMode] = useState('local');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      await profilesApi.create({ name, source_id: Number(sourceId), priority, auth_mode: authMode, attribute_mappings: [] });
      onCreated();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="New identity profile"
      description="An identity profile owns the identities created from an authoritative source."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!name || !sourceId}>Create</Button>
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
            {sources.filter((source) => source.is_authoritative).map((source) => (
              <option key={source.id} value={source.id}>{source.name}</option>
            ))}
          </Select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Priority" hint="Lower wins when several profiles claim an identity">
            <Input type="number" value={priority} onChange={(event) => setPriority(Number(event.target.value))} />
          </Field>
          <Field label="Authentication mode">
            <Select value={authMode} onChange={(event) => setAuthMode(event.target.value)}>
              {AUTH_MODES.map((mode) => (
                <option key={mode} value={mode}>{mode}</option>
              ))}
            </Select>
          </Field>
        </div>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
