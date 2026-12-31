import { useEffect, useState } from 'react';
import { ClipboardCheck, Plus } from 'lucide-react';
import { businessRolesApi, identitiesApi, roleCertificationsApi } from '../api';
import type { BusinessRole, Identity, RoleCertification } from '../api/types';
import { useAsync, errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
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

export function RoleCertifications() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [creating, setCreating] = useState(false);
  const [viewing, setViewing] = useState<RoleCertification | null>(null);
  const list = useAsync(() => roleCertificationsApi.list(), []);

  const columns: Column<RoleCertification>[] = [
    { key: 'name', header: 'Name', sortValue: (row) => row.name, render: (row) => (
      <div>
        <p className="font-medium text-slate-900 dark:text-slate-100">{row.name}</p>
        <p className="text-xs text-slate-500 dark:text-slate-400">Business role #{row.business_role_id}</p>
      </div>
    ) },
    { key: 'status', header: 'Status', sortValue: (row) => row.status, render: (row) => <StatusBadge status={row.status} /> },
    { key: 'total', header: 'Members', sortValue: (row) => row.total, render: (row) => row.total },
    { key: 'pending', header: 'Pending', sortValue: (row) => row.pending, render: (row) => <Badge tone="amber">{row.pending}</Badge> },
    { key: 'removed', header: 'Removed', sortValue: (row) => row.removed, render: (row) => row.removed },
    { key: 'created_by', header: 'Created by', sortValue: (row) => row.created_by ?? '', render: (row) => row.created_by ?? '—' },
  ];

  if (list.loading && !list.data) return <Skeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Role certifications</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Review a business role's members and decide who keeps access.</p>
        </div>
        <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)} disabled={!isAdmin}>New certification</Button>
      </div>

      <DataTable
        columns={columns}
        rows={list.data ?? []}
        loading={list.loading}
        onRowClick={(row) => setViewing(row)}
        rowKey={(row) => row.id}
        emptyTitle="No certifications yet"
        emptyDescription="Create a certification to review who still needs a business role."
      />

      <CreateModal
        open={creating}
        onClose={() => setCreating(false)}
        onSaved={() => { setCreating(false); void list.reload(); toast('success', 'Certification created'); }}
      />

      <DetailModal
        certification={viewing}
        onClose={() => setViewing(null)}
        onChanged={() => void list.reload()}
      />
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const tone = status === 'completed' ? 'emerald' : status === 'active' ? 'indigo' : status === 'cancelled' ? 'rose' : 'slate';
  return <Badge tone={tone}>{status}</Badge>;
}

function Skeleton() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 4 }).map((_, index) => (
        <div key={index} className="h-14 animate-pulse rounded-lg bg-slate-100 dark:bg-slate-800" />
      ))}
    </div>
  );
}

function CreateModal({
  open,
  onClose,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [roleId, setRoleId] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [reviewerId, setReviewerId] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const roles = useAsync(() => businessRolesApi.list(), []);
  const identities = useAsync(() => identitiesApi.list({ limit: 200 }), []);

  useEffect(() => {
    if (!open) return;
    setRoleId('');
    setName('');
    setDescription('');
    setReviewerId('');
    setError(null);
  }, [open]);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      await roleCertificationsApi.create({
        business_role_id: Number(roleId),
        name,
        description: description || null,
        reviewer_identity_id: reviewerId ? Number(reviewerId) : null,
      });
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const roleItems: BusinessRole[] = roles.data ?? [];
  const identityItems: Identity[] = identities.data?.items ?? [];

  return (
    <Modal
      open={open}
      title="New role certification"
      description="Snapshots the role's current members into review items."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!roleId || !name}>Create</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Business role">
          <Select value={roleId} onChange={(event) => setRoleId(event.target.value)}>
            <option value="">Select a role…</option>
            {roleItems.map((role) => <option key={role.id} value={role.id}>{role.name}</option>)}
          </Select>
        </Field>
        <Field label="Name">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Q4 certification" autoFocus />
        </Field>
        <Field label="Description">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Annual access review" />
        </Field>
        <Field label="Reviewer">
          <Select value={reviewerId} onChange={(event) => setReviewerId(event.target.value)}>
            <option value="">Administrators only…</option>
            {identityItems.map((identity) => <option key={identity.id} value={identity.id}>{identity.display_name || identity.username}</option>)}
          </Select>
        </Field>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}

function DetailModal({
  certification,
  onClose,
  onChanged,
}: {
  certification: RoleCertification | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const canDecide = isAdmin || (certification?.reviewer_identity_id != null && certification.reviewer_identity_id === user?.identity_id);

  if (!certification) return null;

  const start = async () => {
    try { await roleCertificationsApi.start(certification.id); onChanged(); toast('success', 'Certification started'); } catch (err) { toast('error', errorMessage(err)); }
  };
  const complete = async () => {
    try { await roleCertificationsApi.complete(certification.id); onChanged(); toast('success', 'Certification completed'); } catch (err) { toast('error', errorMessage(err)); }
  };
  const decide = async (itemId: number, decision: 'keep' | 'remove') => {
    let comment: string | undefined;
    if (decision === 'remove') {
      comment = window.prompt('Why remove this member? (required)') ?? '';
      if (!comment.trim()) return;
    }
    try {
      await roleCertificationsApi.decide(certification.id, itemId, decision, comment);
      onChanged();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  return (
    <Modal
      open
      title={certification.name}
      description={certification.description ?? undefined}
      onClose={onClose}
      size="lg"
      footer={
        <div className="flex justify-end gap-2">
          {certification.status === 'draft' ? <Button onClick={() => void start()}>Start</Button> : null}
          {certification.status === 'active' && certification.pending === 0 ? <Button onClick={() => void complete()}>Complete</Button> : null}
          <Button variant="secondary" onClick={onClose}>Close</Button>
        </div>
      }
    >
      <div className="space-y-4">
        <div className="flex items-center gap-3">
          <StatusBadge status={certification.status} />
          <span className="text-sm text-slate-500 dark:text-slate-400">{certification.total} members · {certification.pending} pending · {certification.kept} kept · {certification.removed} removed</span>
        </div>
        {certification.items.length === 0 ? (
          <EmptyState icon={<ClipboardCheck className="h-5 w-5" />} title="No items" description="This certification has no members to review." />
        ) : (
          <div className="divide-y divide-slate-200 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
            {certification.items.map((item) => (
              <div key={item.id} className="flex items-center justify-between gap-3 px-3 py-2">
                <div className="min-w-0">
                  <p className="truncate text-sm text-slate-800 dark:text-slate-200">{item.identity_display_name || item.identity_username}</p>
                  <p className="truncate text-xs text-slate-500">{item.identity_username}</p>
                  {item.comment ? <p className="mt-0.5 text-xs italic text-slate-500">“{item.comment}”</p> : null}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {item.decision === 'pending' ? (
                    canDecide && certification.status === 'active' ? (
                      <>
                        <Button variant="secondary" className="px-2 py-1 text-xs" onClick={() => void decide(item.id, 'keep')}>Keep</Button>
                        <Button variant="ghost" className="px-2 py-1 text-xs text-rose-600 dark:text-rose-400" onClick={() => void decide(item.id, 'remove')}>Remove</Button>
                      </>
                    ) : (
                      <Badge tone="amber">Pending</Badge>
                    )
                  ) : (
                    <Badge tone={item.decision === 'keep' ? 'emerald' : 'rose'}>{item.decision}</Badge>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Modal>
  );
}
