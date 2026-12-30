import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowDownWideNarrow, Lock, UserPlus } from 'lucide-react';
import { identitiesApi, precedenceApi, sourcesApi } from '../api';
import type { Identity } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, DataTable, Modal, PageSkeleton, Select, statusTone, Field, Input, useToast } from '../components/ui';
import type { Column } from '../components/ui';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { ManagerModal } from '../components/identities/ManagerModal';
import { PrecedenceModal } from '../components/identities/PrecedenceModal';
import { BulkBar } from '../components/BulkBar';
import { SavedViewsMenu } from '../components/SavedViewsMenu';
import type { SavedView } from '../api/types';

const STATES = ['active', 'inactive', 'leave', 'prehire', 'terminated'];

export function initials(identity: Identity): string {
  const source = (identity.display_name ?? identity.username).trim();
  const parts = source.split(/\s+/);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return source.slice(0, 2).toUpperCase();
}

const AVATAR_TONES = [
  'bg-indigo-100 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300',
  'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300',
  'bg-amber-100 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300',
  'bg-sky-100 text-sky-700 dark:bg-sky-500/10 dark:text-sky-300',
  'bg-violet-100 text-violet-700 dark:bg-violet-500/10 dark:text-violet-300',
];

export function Avatar({ identity, size = 'md' }: { identity: Identity; size?: 'sm' | 'md' | 'lg' }) {
  const tone = AVATAR_TONES[identity.id % AVATAR_TONES.length];
  const sizing = size === 'lg' ? 'h-16 w-16 text-xl' : size === 'sm' ? 'h-7 w-7 text-[10px]' : 'h-9 w-9 text-xs';
  return <span className={`inline-flex shrink-0 items-center justify-center rounded-full font-semibold ${tone} ${sizing}`}>{initials(identity)}</span>;
}

/** An e-mail or login with one break opportunity - before the @ - so a long address wraps whole. */
function Address({ value }: { value: string }) {
  const at = value.indexOf('@');
  if (at < 0) return <>{value}</>;
  return (
    <>
      {value.slice(0, at)}
      <wbr />
      {value.slice(at)}
    </>
  );
}

export function Identities() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const [query, setQuery] = useState('');
  const [state, setState] = useState('');
  const [source, setSource] = useState('');
  const [creating, setCreating] = useState(false);
  const [precedenceOpen, setPrecedenceOpen] = useState(false);
  const [managerTarget, setManagerTarget] = useState<Identity | null>(null);
  const [orderExpanded, setOrderExpanded] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);

  const identities = useAsync(() => identitiesApi.list({ q: query || undefined, lifecycle_state: state || undefined, source_id: source ? Number(source) : undefined, limit: 200 }), [query, state, source]);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const precedence = useAsync(() => precedenceApi.get(), []);

  const orderNames = useMemo(() => precedence.data?.order.map((item) => item.name) ?? [], [precedence.data]);
  const visibleOrderNames = orderExpanded ? orderNames : orderNames.slice(0, 3);
  const hiddenCount = orderExpanded ? 0 : Math.max(0, orderNames.length - 3);

  const managerNames = useMemo(() => {
    const map = new Map<number, Identity>();
    for (const row of identities.data?.items ?? []) map.set(row.id, row);
    return map;
  }, [identities.data]);

  const columns = useMemo<Column<Identity>[]>(
    () => [
      {
        key: 'name',
        header: 'Identity',
        sortValue: (row) => row.display_name ?? row.username,
        render: (row) => (
          <div className="flex items-center gap-3">
            <Avatar identity={row} />
            <div className="min-w-0 max-w-[220px]">
              <Link
                to={`/identities/${row.id}`}
                className="block break-words font-medium text-slate-900 hover:text-indigo-600 dark:text-slate-100 dark:hover:text-indigo-400"
                title={row.display_name ?? row.username}
              >
                {row.display_name ?? row.username}
              </Link>
              <p className="truncate text-xs text-slate-500 dark:text-slate-400">{row.title ?? row.department ?? '—'}</p>
            </div>
          </div>
        ),
      },
      {
        key: 'username',
        header: 'Username',
        sortValue: (row) => row.username,
        // An address stays on one line while it fits; a longer one wraps before the @ (whole,
        // never ellipsised); a local part longer than the cell breaks inside as a last resort.
        // The full value is on hover.
        className: 'max-w-[200px]',
        render: (row) => (
          <span className="block font-mono text-xs [overflow-wrap:anywhere]" title={row.username}>
            <Address value={row.username} />
          </span>
        ),
      },
      {
        key: 'email',
        header: 'Email',
        sortValue: (row) => row.email ?? '',
        // Wide enough for a corporate address (name@company.example.com) to stay whole; a
        // longer one wraps before the @ instead of being ellipsised.
        className: 'max-w-[210px]',
        render: (row) =>
          row.email ? (
            <span className="block [overflow-wrap:anywhere]" title={row.email}>
              <Address value={row.email} />
            </span>
          ) : (
            '—'
          ),
      },
      {
        key: 'manager',
        header: 'Manager',
        sortValue: (row) => managerNames.get(row.manager_identity_id ?? -1)?.display_name ?? '',
        render: (row) => {
          const manager = row.manager_identity_id !== null ? managerNames.get(row.manager_identity_id) : undefined;
          return (
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                setManagerTarget(row);
              }}
              disabled={!isAdmin}
              className="group inline-flex max-w-[150px] items-center gap-1.5 rounded text-left text-sm text-slate-700 hover:text-indigo-600 disabled:hover:text-slate-700 dark:text-slate-300 dark:hover:text-indigo-400"
              title={isAdmin ? 'Set or lock the manager' : 'Managers can be set by administrators'}
              data-testid="manager-cell"
            >
              <span className="truncate">{manager ? manager.display_name ?? manager.username : '—'}</span>
              {row.manager_locked ? (
                <span
                  className="inline-flex shrink-0 text-amber-500"
                  title="Manager locked — the sync cannot change it"
                  data-testid="manager-lock"
                >
                  <Lock className="h-3.5 w-3.5" aria-label="Manager locked">
                    <title>Manager locked</title>
                  </Lock>
                </span>
              ) : null}
            </button>
          );
        },
      },
      {
        key: 'department',
        header: 'Department',
        sortValue: (row) => row.department ?? '',
        className: 'max-w-[120px]',
        render: (row) => <span className="block truncate" title={row.department ?? undefined}>{row.department ?? '—'}</span>,
      },
      {
        key: 'source',
        header: 'Attributes from',
        sortValue: (row) => row.attribute_source_name ?? '',
        render: (row) =>
          row.attribute_source_name ? (
            <Link
              to={`/sources/${row.attribute_source_id}`}
              onClick={(event) => event.stopPropagation()}
              className="link"
              title="Authoritative source supplying this identity's attributes"
              data-testid="attribute-source-cell"
            >
              {row.attribute_source_name}
            </Link>
          ) : (
            <span className="text-slate-400">manual</span>
          ),
      },
      {
        key: 'state',
        header: 'Lifecycle',
        sortValue: (row) => row.lifecycle_state,
        render: (row) => (
          <Badge tone={statusTone(row.lifecycle_state)} dot>
            {row.lifecycle_state}
          </Badge>
        ),
      },
      {
        key: 'risk',
        header: 'Risk',
        sortValue: (row) => row.risk_score ?? 0,
        render: (row) =>
          row.risk_score ? (
            <span className="flex items-center gap-2">
              <Badge tone={row.risk_level === 'high' ? 'rose' : row.risk_level === 'medium' ? 'amber' : 'emerald'} data-testid={`identity-risk-${row.id}`}>
                {row.risk_score}
              </Badge>
              {row.account_type === 'service' ? <Badge tone="violet">service</Badge> : null}
            </span>
          ) : (
            <span className="text-slate-400">—</span>
          ),
      },
    ],
    [managerNames, isAdmin],
  );

  const savedViewFilters = {
    q: query || null,
    lifecycle_state: state || null,
    source_id: source ? Number(source) : null,
  };

  const applySavedView = (view: SavedView) => {
    const filters = view.filters ?? {};
    setQuery(typeof filters.q === 'string' ? filters.q : '');
    setState(typeof filters.lifecycle_state === 'string' ? filters.lifecycle_state : '');
    setSource(filters.source_id ? String(filters.source_id) : '');
  };

  const bulkSetState = async (active: boolean) => {
    const ids = [...selected];
    if (ids.length === 0) return;
    setBulkBusy(true);
    try {
      const result = await identitiesApi.bulkState(ids, active);
      setSelected(new Set());
      await identities.reload();
      toast('success', `Bulk ${active ? 'enable' : 'disable'}`, `${result.done.length} updated${result.failed.length ? `, ${result.failed.length} failed` : ''}`);
    } catch (error) {
      toast('error', 'Bulk update failed', errorMessage(error));
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Identities</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">People in your organization, correlated from authoritative sources.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SavedViewsMenu
            page="identities"
            filters={savedViewFilters}
            columns={columns.map((column) => column.key)}
            sort={null}
            onApply={applySavedView}
          />
          <Button
            variant="secondary"
            icon={<ArrowDownWideNarrow className="h-4 w-4" />}
            onClick={() => setPrecedenceOpen(true)}
            disabled={!isAdmin}
            data-testid="open-precedence"
          >
            Precedence
          </Button>
          <Button icon={<UserPlus className="h-4 w-4" />} onClick={() => setCreating(true)} disabled={!isAdmin}>
            New identity
          </Button>
        </div>
      </div>

      {precedence.data ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500 dark:text-slate-400" data-testid="precedence-summary">
          <ArrowDownWideNarrow className="h-3.5 w-3.5 text-indigo-500" />
          <span>
            Authoritative order:{' '}
            <span className="font-medium text-slate-700 dark:text-slate-200" data-testid="precedence-order-names">
              {visibleOrderNames.length > 0 ? visibleOrderNames.join(' › ') : 'none yet'}
            </span>
            {hiddenCount > 0 ? (
              <button
                type="button"
                className="ml-1 rounded px-1 text-indigo-600 hover:bg-indigo-50 dark:text-indigo-300 dark:hover:bg-indigo-500/10"
                onClick={() => setOrderExpanded((value) => !value)}
                aria-expanded={orderExpanded}
                aria-label={orderExpanded ? 'Show only the top three sources' : `Show all ${precedence.data.order.length} sources`}
                data-testid="precedence-order-toggle"
              >
                +{hiddenCount} more
              </button>
            ) : null}
          </span>
          <span>· strict top-wins: every attribute comes from the highest source with an account</span>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <input type="search" className="input w-64" placeholder="Search name, username, email…" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search identities" />
        <Select value={state} onChange={(event) => setState(event.target.value)} className="w-40" aria-label="Filter by lifecycle state">
          <option value="">All states</option>
          {STATES.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </Select>
        <Select value={source} onChange={(event) => setSource(event.target.value)} className="w-56" aria-label="Filter by source">
          <option value="">All sources</option>
          {(sources.data?.items ?? []).map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
      </div>

      {identities.loading && !identities.data ? (
        <PageSkeleton />
      ) : (
        <>
          {selected.size > 0 ? (
            <BulkBar count={selected.size} onClear={() => setSelected(new Set())}>
              <button
                type="button"
                className="btn-secondary"
                disabled={bulkBusy || !isAdmin}
                onClick={() => void bulkSetState(true)}
                data-testid="bulk-enable"
              >
                Enable
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={bulkBusy || !isAdmin}
                onClick={() => void bulkSetState(false)}
                data-testid="bulk-disable"
              >
                Disable
              </button>
            </BulkBar>
          ) : null}
          <DataTable
            columns={columns}
            rows={identities.data?.items ?? []}
            loading={identities.loading}
            rowKey={(row) => row.id}
            selectable
            selected={selected}
            onSelectionChange={(next) => setSelected(new Set([...next].map(Number)))}
            onRowClick={(row) => navigate(`/identities/${row.id}`)}
          emptyTitle={query || state || source ? 'No identities match your filters' : 'No identities yet'}
          emptyDescription="Identities are created when an authoritative source aggregates accounts, or you can add one manually."
          emptyAction={
            !query && !state && !source ? (
              <Button variant="secondary" onClick={() => setCreating(true)} disabled={!isAdmin}>
                Create identity
              </Button>
            ) : undefined
          }
          />
        </>
      )}

      <CreateIdentityModal open={creating} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); void identities.reload(); toast('success', 'Identity created'); }} />
      <ManagerModal
        identity={managerTarget}
        open={managerTarget !== null}
        onClose={() => setManagerTarget(null)}
        onSaved={() => {
          void identities.reload();
          void precedence.reload();
        }}
      />
      <PrecedenceModal
        open={precedenceOpen}
        onClose={() => setPrecedenceOpen(false)}
        onApplied={() => {
          void identities.reload();
          void precedence.reload();
        }}
      />
    </div>
  );
}

function CreateIdentityModal({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: () => void }) {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [department, setDepartment] = useState('');
  const [title, setTitle] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      await identitiesApi.create({
        username,
        email: email || null,
        display_name: displayName || null,
        department: department || null,
        title: title || null,
      });
      onCreated();
      setUsername('');
      setEmail('');
      setDisplayName('');
      setDepartment('');
      setTitle('');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Create identity"
      description="Manual identities are useful for people who have not arrived via a source yet."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={saving} onClick={() => void submit()}>Create</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Username" hint="Must be unique">
          <Input value={username} onChange={(event) => setUsername(event.target.value)} autoFocus />
        </Field>
        <Field label="Email">
          <Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
        </Field>
        <Field label="Display name">
          <Input value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Department">
            <Input value={department} onChange={(event) => setDepartment(event.target.value)} />
          </Field>
          <Field label="Title">
            <Input value={title} onChange={(event) => setTitle(event.target.value)} />
          </Field>
        </div>
        {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      </div>
    </Modal>
  );
}
