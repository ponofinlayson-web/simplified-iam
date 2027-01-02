import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Plus, RefreshCw, ShieldCheck } from 'lucide-react';
import { sodApi } from '../api';
import type { SodPolicy, SodSideMember, SodViolation, SodSideMemberIn } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  DataTable,
  Drawer,
  EmptyState,
  Field,
  Input,
  Modal,
  PageSkeleton,
  Select,
  Textarea,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';
import { errorMessage } from '../hooks/useAsync';
import { formatDateTime } from '../utils/format';

const ENFORCEMENT_TONE: Record<string, 'rose' | 'amber'> = { block: 'rose', warn: 'amber' };
const SEVERITY_TONE: Record<string, 'rose' | 'amber'> = { high: 'rose', medium: 'amber' };

function memberChips(members: SodSideMember[]): string {
  if (!members.length) return '—';
  return members.map((member) => member.label).join(', ');
}

interface EditorProps {
  policy: SodPolicy | null;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}

function PolicyEditor({ policy, open, onClose, onSaved }: EditorProps) {
  const { toast } = useToast();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [severity, setSeverity] = useState<'medium' | 'high'>('medium');
  const [enforcement, setEnforcement] = useState<'block' | 'warn'>('block');
  const [sideA, setSideA] = useState<SodSideMemberIn[]>([]);
  const [sideB, setSideB] = useState<SodSideMemberIn[]>([]);
  const [saving, setSaving] = useState(false);

  // Member picker state: search entitlements / profiles / roles.
  const [pickTab, setPickTab] = useState<'entitlement' | 'access_profile' | 'catalog_role'>('entitlement');
  const [pickQuery, setPickQuery] = useState('');
  const [pickSide, setPickSide] = useState<'a' | 'b'>('a');

  const save = async () => {
    setSaving(true);
    try {
      const body = {
        name,
        description: description || null,
        severity,
        enforcement,
        is_active: true,
        side_a: sideA,
        side_b: sideB,
      };
      if (policy) await sodApi.update(policy.id, body);
      else await sodApi.create(body);
      toast('success', 'Policy saved');
      onSaved();
      if (!policy) onClose(); // a created policy closes; an edited one stays open
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const addMember = (member: SodSideMemberIn) => {
    const setter = pickSide === 'a' ? setSideA : setSideB;
    setter((current) => [...current, member]);
  };

  const removeMember = (side: 'a' | 'b', index: number) => {
    const setter = side === 'a' ? setSideA : setSideB;
    setter((current) => current.filter((_, i) => i !== index));
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={policy ? 'Edit policy' : 'New policy'}
      description="Two sides of access that must never sit on one identity."
      size="lg"
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button onClick={save} loading={saving} data-testid="policy-save">Save policy</Button>
        </div>
      }
    >
      <div className="space-y-4">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="policy-name" />
        </Field>
        <Field label="Description">
          <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2} />
        </Field>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Severity">
            <Select value={severity} onChange={(e) => setSeverity(e.target.value as 'medium' | 'high')}>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </Select>
          </Field>
          <Field label="Enforcement" hint="Block refuses the request; Warn lets it proceed and shows the conflict to approvers.">
            <Select value={enforcement} onChange={(e) => setEnforcement(e.target.value as 'block' | 'warn')}>
              <option value="block">Block</option>
              <option value="warn">Warn</option>
            </Select>
          </Field>
        </div>

        {(['a', 'b'] as const).map((side) => (
          <div key={side} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-slate-700 dark:text-slate-300">
                Side {side === 'a' ? 'A' : 'B'}
              </span>
              <Button variant="ghost" onClick={() => setPickSide(side)}>Add member</Button>
            </div>
            <ul className="mt-2 space-y-1">
              {(side === 'a' ? sideA : sideB).map((member, index) => (
                <li key={index} className="flex items-center justify-between text-sm">
                  <span>{member.label || member.catalog_key || `#${member.entitlement_id ?? member.access_profile_id ?? member.catalog_role_id}`}</span>
                  <button type="button" className="text-rose-500" onClick={() => removeMember(side, index)}>Remove</button>
                </li>
              ))}
            </ul>
          </div>
        ))}

        {/* Member picker (minimal): three tabs with a text search box. */}
        <div className="rounded-lg border border-indigo-200 bg-indigo-50/40 p-3 dark:border-indigo-500/30 dark:bg-indigo-500/10">
          <div className="flex gap-2 text-xs font-medium">
            {(['entitlement', 'access_profile', 'catalog_role'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                className={`rounded px-2 py-1 ${pickTab === tab ? 'bg-indigo-600 text-white' : 'text-slate-500'}`}
                onClick={() => setPickTab(tab)}
              >
                {tab === 'entitlement' ? 'Entitlements' : tab === 'access_profile' ? 'Access profiles' : 'Catalog roles'}
              </button>
            ))}
          </div>
          <div className="mt-2 flex gap-2">
            <Input
              placeholder={`Search ${pickTab.replace('_', ' ')}…`}
              value={pickQuery}
              onChange={(e) => setPickQuery(e.target.value)}
            />
            <Button
              variant="secondary"
              onClick={() =>
                addMember(
                  pickTab === 'catalog_role'
                    ? { type: 'catalog_role', catalog_key: pickQuery, label: pickQuery }
                    : pickTab === 'access_profile'
                      ? { type: 'access_profile', access_profile_id: Number(pickQuery) || undefined, label: pickQuery }
                      : { type: 'entitlement', entitlement_id: Number(pickQuery) || undefined, label: pickQuery },
                )
              }
            >
              Add
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

export function Policies() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [editing, setEditing] = useState<SodPolicy | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [selected, setSelected] = useState<SodPolicy | null>(null);
  const list = useAsync(() => sodApi.list({}), []);
  const violations = useAsync(
    () => (selected ? sodApi.violations(selected.id, { limit: 200 }) : Promise.resolve(null)),
    [selected?.id],
    { enabled: selected !== null },
  );

  const evaluate = async () => {
    try {
      await sodApi.evaluate();
      toast('success', 'Policies evaluated');
      await list.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<SodPolicy>[] = [
    {
      key: 'name',
      header: 'Policy',
      sortValue: (row) => row.name,
      render: (row) => (
        <div>
          <div className="font-medium text-slate-900 dark:text-slate-100">{row.name}</div>
          {row.description ? <div className="text-xs text-slate-500">{row.description}</div> : null}
        </div>
      ),
    },
    {
      key: 'severity',
      header: 'Severity',
      sortValue: (row) => row.severity,
      render: (row) => <Badge tone={SEVERITY_TONE[row.severity] ?? 'slate'}>{row.severity}</Badge>,
    },
    {
      key: 'enforcement',
      header: 'Enforcement',
      sortValue: (row) => row.enforcement,
      render: (row) => <Badge tone={ENFORCEMENT_TONE[row.enforcement] ?? 'slate'}>{row.enforcement}</Badge>,
    },
    {
      key: 'side_a',
      header: 'Side A',
      render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{memberChips(row.side_a)}</span>,
    },
    {
      key: 'side_b',
      header: 'Side B',
      render: (row) => <span className="text-sm text-slate-600 dark:text-slate-300">{memberChips(row.side_b)}</span>,
    },
    {
      key: 'violations',
      header: 'Open violations',
      sortValue: (row) => row.open_violations,
      render: (row) => (
        <span className={row.open_violations ? 'font-medium text-rose-600' : 'text-slate-400'}>
          {row.open_violations}
        </span>
      ),
    },
    {
      key: 'last',
      header: 'Last evaluated',
      sortValue: (row) => row.last_evaluated_at ?? '',
      render: (row) => (row.last_evaluated_at ? formatDateTime(row.last_evaluated_at) : '—'),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Separation-of-duties policies</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Two sets of access that must never sit on one identity.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" icon={<RefreshCw className="h-4 w-4" />} onClick={evaluate} data-testid="policy-evaluate">
            Evaluate now
          </Button>
          {isAdmin ? (
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => { setEditing(null); setEditorOpen(true); }} data-testid="policy-new">
              New policy
            </Button>
          ) : null}
        </div>
      </div>

      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        loading={list.loading}
        rowKey={(row) => row.id}
        onRowClick={(row) => setSelected(row)}
        emptyTitle="No policies"
        emptyDescription={isAdmin ? 'Create a policy to start flagging conflicting access.' : 'No separation-of-duties policies are defined.'}
      />

      <Drawer
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={selected?.name ?? ''}
      >
        {selected ? (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex gap-2">
                <Badge tone={SEVERITY_TONE[selected.severity] ?? 'slate'}>severity: {selected.severity}</Badge>
                <Badge tone={ENFORCEMENT_TONE[selected.enforcement] ?? 'slate'}>{selected.enforcement}</Badge>
              </div>
              {isAdmin ? (
                <Button onClick={() => { setEditing(selected); setEditorOpen(true); }} data-testid="policy-edit">Edit</Button>
              ) : null}
            </div>
            <div className="grid grid-cols-2 gap-4 text-sm">
              <div>
                <div className="font-medium text-slate-700 dark:text-slate-300">Side A</div>
                <div>{memberChips(selected.side_a)}</div>
              </div>
              <div>
                <div className="font-medium text-slate-700 dark:text-slate-300">Side B</div>
                <div>{memberChips(selected.side_b)}</div>
              </div>
            </div>

            <div>
              <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Violations</h4>
              {violations.data && violations.data.total === 0 ? (
                <EmptyState icon={<ShieldCheck className="h-6 w-6" />} title="No violations" description="No identity currently holds both sides." />
              ) : (
                <ul className="mt-2 space-y-2">
                  {(violations.data?.items ?? []).map((row: SodViolation) => (
                    <li key={row.id} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                      <div className="flex items-center justify-between">
                        <Link to={`/identities/${row.identity_id}`} className="link font-medium">
                          {row.identity_name ?? row.identity_email}
                        </Link>
                        <Badge tone={row.status === 'open' ? 'rose' : 'amber'}>{row.status}</Badge>
                      </div>
                      <div className="mt-1 text-xs text-slate-500">
                        Side A: {(row.evidence.side_a ?? []).map((item) => (item as { entitlement_name?: string }).entitlement_name).join(', ')}
                        {' · '}
                        Side B: {(row.evidence.side_b ?? []).map((item) => (item as { entitlement_name?: string }).entitlement_name).join(', ')}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : null}
      </Drawer>

      <PolicyEditor
        policy={editing}
        open={editorOpen}
        onClose={() => setEditorOpen(false)}
        onSaved={() => list.reload()}
      />
    </div>
  );
}
