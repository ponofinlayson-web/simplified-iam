import { useEffect, useState } from 'react';
import { Layers, Plus } from 'lucide-react';
import { accessProfilesApi, entitlementsApi, sourcesApi } from '../api';
import type { AccessProfile, Entitlement, Source } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, DataTable, EmptyState, Field, Input, Modal, PageSkeleton, Select, Textarea, useToast } from '../components/ui';
import { ProfileDetailDrawer } from '../components/access-profiles/ProfileDetailDrawer';
import type { Column } from '../components/ui';

export function AccessProfiles() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<AccessProfile | null | 'new'>(null);
  const [viewing, setViewing] = useState<AccessProfile | null>(null);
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
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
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
    setError(null);
  }, [open, profile]);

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
        });
      } else {
        await accessProfilesApi.create({
          name,
          description: description || null,
          source_id: Number(sourceId),
          entitlement_ids: selected,
          is_active: isActive,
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
                  <label key={item.id} className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm ${checked ? 'bg-indigo-50 dark:bg-indigo-500/10' : 'hover:bg-slate-50 dark:hover:bg-slate-800'}`}>
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      checked={checked}
                      onChange={() => setSelected((current) => (current.includes(item.id) ? current.filter((value) => value !== item.id) : [...current, item.id]))}
                    />
                    <span className="flex-1 text-slate-800 dark:text-slate-200">{item.display_name ?? item.name}</span>
                    <Badge tone="slate" className="capitalize">{item.entitlement_type.replace('_', ' ')}</Badge>
                    {item.is_privileged ? <Badge tone="rose" title={item.catalog ? `${item.catalog.role_name} (${item.catalog.vendor ?? item.catalog.vendor_code})` : 'Set manually'}>Privileged{item.catalog ? ' · catalog' : ''}</Badge> : null}
                    <span className="text-xs text-slate-400">{item.holder_count}</span>
                  </label>
                );
              })}
            </div>
          )}
        </div>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
