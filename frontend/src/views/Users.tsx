import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { UserPlus } from 'lucide-react';
import { identitiesApi, usersApi } from '../api';
import type { Identity, Role, User } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, DataTable, Field, Input, Modal, PageSkeleton, Select, Toggle, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { formatDateTime, formatDate } from '../utils/format';

const ROLE_LABEL: Record<Role, string> = { admin: 'Admin', auditor: 'Auditor', reviewer: 'Reviewer' };
const ROLE_TONE: Record<Role, 'indigo' | 'slate' | 'sky'> = { admin: 'indigo', auditor: 'slate', reviewer: 'sky' };

export function Users() {
  const { toast } = useToast();
  const list = useAsync(() => usersApi.list(), []);
  const [modal, setModal] = useState<User | 'new' | null>(null);

  const columns: Column<User>[] = [
    {
      key: 'username',
      header: 'User',
      sortValue: (row) => row.username,
      render: (row) => (
        <div className="flex items-center gap-3">
          <span className="flex h-9 w-9 items-center justify-center rounded-full bg-indigo-600 text-xs font-semibold text-white">{row.username.slice(0, 2).toUpperCase()}</span>
          <div>
            <p className="font-medium text-slate-900 dark:text-slate-100">{row.username}</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">{row.email ?? '—'}</p>
            {row.identity_id ? (
              <Link to={`/identities/${row.identity_id}`} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
                Identity #{row.identity_id}
              </Link>
            ) : null}
          </div>
        </div>
      ),
    },
    { key: 'role', header: 'Role', sortValue: (row) => row.role, render: (row) => <Badge tone={ROLE_TONE[row.role] ?? 'slate'}>{ROLE_LABEL[row.role] ?? row.role}</Badge> },
    { key: 'active', header: 'Status', sortValue: (row) => (row.is_active ? 1 : 0), render: (row) => (row.is_active ? <Badge tone="emerald">Active</Badge> : <Badge tone="slate">Disabled</Badge>) },
    { key: 'must_change', header: 'Must change password', sortValue: (row) => (row.must_change_password ? 1 : 0), render: (row) => (row.must_change_password ? <Badge tone="amber">Required</Badge> : <span className="text-slate-500 dark:text-slate-400">No</span>) },
    {
      key: 'last_login',
      header: 'Last sign-in',
      sortValue: (row) => row.last_login_at ?? '',
      render: (row) =>
        row.last_login_at ? (
          <span title={formatDateTime(row.last_login_at)}>
            {formatDate(row.last_login_at)}
          </span>
        ) : (
          <span className="text-slate-500 dark:text-slate-400">Never</span>
        ),
    },
    { key: 'created', header: 'Created', sortValue: (row) => row.created_at ?? '', render: (row) => (row.created_at ? formatDate(row.created_at) : '—') },
    {
      key: 'actions',
      header: '',
      sortable: false,
      render: (row) => (
        <div className="flex justify-end">
          <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => setModal(row)}>Edit</Button>
        </div>
      ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Users & roles</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Administrator accounts for Simplified-IAM itself.</p>
        </div>
        <Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setModal('new')}>New user</Button>
      </div>

      <DataTable
        columns={columns}
        rows={list.data ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        emptyTitle="No users"
        emptyDescription="Create an administrator, auditor or reviewer account."
      />

      <UserModal
        open={modal !== null}
        user={modal === 'new' ? null : modal}
        onClose={() => setModal(null)}
        onSaved={() => {
          setModal(null);
          void list.reload();
          toast('success', modal === 'new' ? 'User created' : 'User updated');
        }}
      />
    </div>
  );
}

function UserModal({ open, user, onClose, onSaved }: { open: boolean; user: User | null; onClose: () => void; onSaved: () => void }) {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<Role>('auditor');
  const [mustChange, setMustChange] = useState(true);
  const [isActive, setIsActive] = useState(true);
  const [identityId, setIdentityId] = useState('');
  const [identities, setIdentities] = useState<Identity[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setUsername(user?.username ?? '');
    setEmail(user?.email ?? '');
    setPassword('');
    setRole((user?.role as Role) ?? 'auditor');
    setMustChange(user?.must_change_password ?? true);
    setIsActive(user?.is_active ?? true);
    setIdentityId(user?.identity_id ? String(user.identity_id) : '');
    setError(null);
    identitiesApi
      .list({ limit: 200 })
      .then((result) => setIdentities(result.items))
      .catch(() => setIdentities([]));
  }, [open, user]);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      if (user) {
        await usersApi.update(user.id, {
          email: email || null,
          role,
          must_change_password: mustChange,
          is_active: isActive,
          identity_id: identityId ? Number(identityId) : null,
          ...(password ? { password } : {}),
        });
      } else {
        await usersApi.create({
          username,
          email: email || null,
          password,
          role,
          must_change_password: mustChange,
          identity_id: identityId ? Number(identityId) : null,
        });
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
      title={user ? `Edit ${user.username}` : 'New user'}
      description={user ? undefined : 'The user will be prompted to change their password on first sign-in.'}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()} disabled={!user && (!username || password.length < 8)}>
            {user ? 'Save changes' : 'Create user'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Username">
            <Input value={username} onChange={(event) => setUsername(event.target.value)} disabled={Boolean(user)} autoFocus={!user} />
          </Field>
          <Field label="Email">
            <Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
          </Field>
        </div>
        <Field label={user ? 'New password' : 'Password'} hint={user ? 'Leave blank to keep the current password' : 'At least 8 characters'}>
          <Input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" />
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Role" hint="Admins manage everything; auditors are read-only; reviewers handle their own profile.">
            <Select value={role} onChange={(event) => setRole(event.target.value as Role)}>
              <option value="admin">Admin</option>
              <option value="auditor">Auditor</option>
              <option value="reviewer">Reviewer</option>
            </Select>
          </Field>
          {user ? (
            <Field label="Account status">
              <div className="flex h-[38px] items-center gap-2">
                <Toggle checked={isActive} onChange={setIsActive} label="Active" />
                <span className="text-sm text-slate-600 dark:text-slate-300">{isActive ? 'Active' : 'Disabled'}</span>
              </div>
            </Field>
          ) : null}
        </div>
        <Field
          label="Linked identity"
          hint="Reviewers need a linked identity to be assigned certification campaigns."
        >
          <Select value={identityId} onChange={(event) => setIdentityId(event.target.value)}>
            <option value="">No linked identity</option>
            {identities.map((identity) => (
              <option key={identity.id} value={identity.id}>
                {identity.display_name || identity.username} ({identity.username})
              </option>
            ))}
          </Select>
        </Field>
        <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
          <Toggle checked={mustChange} onChange={setMustChange} label="Must change password" />
          Must change password at next sign-in
        </label>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
