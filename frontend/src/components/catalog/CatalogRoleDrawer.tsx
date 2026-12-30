import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import { catalogApi } from '../../api';
import type { CatalogRoleDetail } from '../../api/types';
import { useAsync } from '../../hooks/useAsync';
import { Badge, Button, Card, DataTable, Drawer, EmptyState, Field, Modal, Textarea, Toggle, useToast } from '../ui';
import type { Column } from '../ui';
import { CustomRoleModal } from './CustomRoleModal';
import { formatDate } from '../../utils/format';

/** Stored tiers are the shipped vocabulary (owner | admin | member | other); labels name the tier level. */
const TIER_LABELS: Record<string, string> = {
  owner: 'Tier 0 · owner',
  admin: 'Tier 1 · admin',
  member: 'Tier 2 · member',
};

export function basisText(basis: string | null | undefined): string {
  switch (basis) {
    case 'vendor_marked':
      return 'Vendor: the vendor documents this role as privileged.';
    case 'curated':
      return 'Curated: broad admin access, curated with a documented rationale.';
    case 'sensitive_action':
      return 'Rule: the role can perform one or more sensitive actions.';
    case 'tier':
      return 'Tier: the role sits at a privileged tier.';
    case 'custom':
      return 'Custom: defined by your organisation with a documented reason.';
    default:
      return 'Not privileged by the shipped rule set.';
  }
}

/** The privileged flag with its explanation inline (the brief's "explainable" requirement).
 *  `compact` keeps list rows to one line; the full text stays in `title`. A table cell's
 *  min-content is its pill's cap, so the cap follows the viewport: 22rem would push the Linked
 *  column out of a 1280 px window. Only the basis span shrinks: the flag label itself is
 *  never ellipsized ("⚠ Privil…" was the first attempt's regression). */
export function PrivilegedExplained({
  basis,
  detail,
  label = 'Privileged',
  compact = false,
}: {
  basis: string | null;
  detail?: string | null;
  label?: string;
  compact?: boolean;
}) {
  const explanation = [basisText(basis), detail ?? ''].filter(Boolean).join(' — ');
  return (
    <span
      title={explanation}
      data-testid="privileged-badge"
      className={`inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-medium text-rose-700 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/30 ${
        compact ? 'max-w-[14rem] whitespace-nowrap min-[1400px]:max-w-[22rem]' : 'max-w-full'
      }`}
    >
      <span aria-hidden="true">⚠</span>
      <span className="shrink-0 whitespace-nowrap">{label}</span>
      <span
        className={`font-normal text-rose-600/80 dark:text-rose-300/80 ${
          compact ? 'min-w-0 truncate' : 'hidden sm:inline'
        }`}
      >
        · {basisText(basis)}
      </span>
    </span>
  );
}

/** Admin-only tenant override with a mandatory reason; shipped data is never modified. */
function OverrideControl({ role, onChanged }: { role: CatalogRoleDetail; onChanged: () => void }) {
  const { toast } = useToast();
  const [notes, setNotes] = useState(role.override?.notes ?? '');
  const [busy, setBusy] = useState(false);
  const effective = role.privileged;

  const apply = async (privileged: boolean | null) => {
    if (privileged !== null && !notes.trim()) {
      toast('error', 'A reason is required', 'Explain why this tenant treats the role differently from the shipped classification.');
      return;
    }
    setBusy(true);
    try {
      await catalogApi.override(role.id, privileged, privileged === null ? undefined : notes.trim());
      toast('success', privileged === null ? 'Override cleared' : 'Override saved', `Effective privileged: ${privileged ? 'yes' : 'no'}`);
      onChanged();
    } catch (err) {
      toast('error', 'Override failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-lg border border-amber-200 bg-amber-50 p-3 dark:border-amber-500/30 dark:bg-amber-500/10">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-amber-900 dark:text-amber-200">
          Tenant override
          {role.override ? ` · ${role.override.privileged ? 'privileged' : 'not privileged'}${role.override.updated_by ? ` by ${role.override.updated_by}` : ''}` : ''}
        </p>
        <div className="flex items-center gap-2">
          <span className="text-xs text-amber-900 dark:text-amber-200">Effective: {effective ? 'Privileged' : 'Not privileged'}</span>
          <Toggle checked={effective} onChange={(checked) => void apply(checked)} disabled={busy} label="Override privileged" />
          {role.override ? (
            <Button variant="ghost" className="!px-2 !py-1 text-xs" disabled={busy} onClick={() => void apply(null)}>
              Clear
            </Button>
          ) : null}
        </div>
      </div>
      <Field label="Reason" hint="Required for a new override; stored in the audit trail." className="mt-2">
        <Textarea
          value={notes}
          onChange={(event) => setNotes(event.target.value)}
          rows={2}
          placeholder="e.g. Our tenant treats this role as privileged because it can reset MFA credentials."
        />
      </Field>
    </section>
  );
}

type Linked = CatalogRoleDetail['linked'][number];

/** Right-hand drawer: vendor description, why privileged, actions and linked tenant entitlements. */
export function CatalogRoleDrawer({
  roleId,
  onClose,
  onUnlink,
  canWrite,
  onChanged,
}: {
  roleId: number | null;
  onClose: () => void;
  onUnlink: (entitlementId: number) => Promise<void>;
  canWrite: boolean;
  /** Called after an edit or delete so the list and vendor counts can refresh. */
  onChanged?: () => void;
}) {
  const { toast } = useToast();
  const detail = useAsync(() => catalogApi.role(roleId as number), [roleId], { enabled: roleId !== null });
  const [actionsOpen, setActionsOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const role = detail.data;

  const remove = async () => {
    if (!role) return;
    setDeleting(true);
    try {
      const out = await catalogApi.deleteCustomRole(role.id);
      toast('success', 'Custom role deleted', `${out.links_removed} link${out.links_removed === 1 ? '' : 's'} removed.`);
      onChanged?.();
      onClose();
    } catch (err) {
      toast('error', 'Delete failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setDeleting(false);
      setConfirmingDelete(false);
    }
  };

  const linkedColumns: Column<Linked>[] = [
    {
      key: 'name',
      header: 'Entitlement',
      render: (row) => (
        <Link to={`/entitlements?vendor_role=${role?.vendor_code ?? ''}#${row.id}`} className="font-mono text-xs text-indigo-600 hover:underline dark:text-indigo-400">
          {row.name}
        </Link>
      ),
    },
    { key: 'source', header: 'Source', render: (row) => row.source_name ?? `#${row.source_id}` },
    { key: 'method', header: 'Linked by', className: 'whitespace-nowrap', render: (row) => <Badge tone={row.link_method === 'manual' ? 'violet' : 'sky'}>{row.link_method}</Badge> },
    { key: 'flag', header: 'Flag', render: (row) => (row.is_privileged ? <Badge tone="rose">Privileged</Badge> : <span className="text-xs text-slate-500">No</span>) },
    { key: 'confidence', header: 'Confidence', sortValue: (row) => row.confidence, render: (row) => `${Math.round(row.confidence * 100)}%` },
    {
      key: 'actions',
      header: '',
      render: (row) =>
        canWrite ? (
          <Button variant="ghost" className="!px-2 !py-1 text-xs text-rose-600 dark:text-rose-400" onClick={() => void onUnlink(row.id)}>
            Unlink
          </Button>
        ) : null,
    },
  ];

  return (
    <Drawer
      open={roleId !== null}
      title={role?.name ?? 'Role'}
      subtitle={role ? `${role.vendor ?? role.vendor_code}${role.product ? ` · ${role.product}` : ''} · ${role.category}` : undefined}
      onClose={onClose}
      width="max-w-2xl"
    >
      {detail.loading && !role ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : role ? (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            {role.privileged ? <PrivilegedExplained detail={role.privileged_detail} basis={role.privileged_basis} /> : <Badge tone="slate">Not privileged</Badge>}
            {role.is_default ? <Badge tone="indigo">Default role</Badge> : null}
            {role.tier !== 'none' && role.tier !== 'other' ? <Badge tone="amber">{TIER_LABELS[role.tier] ?? `Tier ${role.tier}`}</Badge> : null}
            {role.retired ? <Badge tone="amber">Retired by vendor</Badge> : null}
            {role.origin === 'custom' ? <Badge tone="violet" testId="origin-badge">Custom role</Badge> : null}
            {canWrite && role.origin === 'custom' ? (
              <>
                <Button variant="ghost" className="!px-2 !py-1 text-xs" onClick={() => setEditing(true)} data-testid="custom-role-edit">
                  Edit
                </Button>
                <Button variant="ghost" className="!px-2 !py-1 text-xs text-rose-600 dark:text-rose-400" onClick={() => setConfirmingDelete(true)} data-testid="custom-role-delete">
                  Delete
                </Button>
              </>
            ) : null}
          </div>
          {role.origin === 'custom' ? (
            <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="custom-role-meta">
              Custom role defined by {role.created_by ?? 'your organisation'}
              {role.created_at ? ` on ${formatDate(role.created_at)}` : ''}
              {role.updated_at && role.updated_at !== role.created_at ? ` · updated ${formatDate(role.updated_at)}` : ''}
              {' · '}You can edit or delete it; the shipped catalog is never modified.
            </p>
          ) : (
            <p className="text-xs text-slate-500 dark:text-slate-400" data-testid="native-role-meta">
              Shipped with the app — only the privileged override is editable.
            </p>
          )}
          {role.privileged && role.privileged_detail ? (
            <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-200">
              <p className="font-medium">Why this is privileged</p>
              <p className="mt-1">{role.privileged_detail}</p>
              {role.rationale ? <p className="mt-1 text-xs opacity-90">Rationale: {role.rationale}</p> : null}
            </div>
          ) : null}
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Vendor description</h4>
            <p className="mt-1 text-sm text-slate-700 dark:text-slate-200">{role.description}</p>
            {role.summary && role.summary !== role.description ? <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{role.summary}</p> : null}
            <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-slate-500 dark:text-slate-400">
              {role.reviewed_at ? <span>Reviewed {role.reviewed_at}</span> : null}
              {role.source_url ? (
                <a href={role.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400">
                  Source <ExternalLink className="h-3 w-3" />
                </a>
              ) : null}
              {role.docs_url && role.docs_url !== role.source_url ? (
                <a href={role.docs_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400">
                  Vendor docs <ExternalLink className="h-3 w-3" />
                </a>
              ) : null}
            </div>
          </div>
          {role.actions.length > 0 ? (
            <div>
              <button
                type="button"
                onClick={() => setActionsOpen((open) => !open)}
                aria-expanded={actionsOpen}
                className="flex items-center gap-1 text-xs font-semibold uppercase tracking-wider text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
              >
                {actionsOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />} Sensitive actions ({role.actions.length})
              </button>
              {actionsOpen ? (
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {role.actions.map((action) => (
                    <Badge key={action} tone="slate">
                      {action}
                    </Badge>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
          {canWrite ? (
            <OverrideControl role={role} onChanged={() => void detail.reload()} />
          ) : role.override ? (
            <p className="text-xs text-amber-800 dark:text-amber-300">
              Tenant override: {role.override.privileged ? 'privileged' : 'not privileged'}
              {role.override.notes ? ` — ${role.override.notes}` : ''}
            </p>
          ) : null}
          <Card title={`Linked entitlements (${role.linked_count})`} padded={false}>
            <DataTable
              columns={linkedColumns}
              rows={role.linked}
              rowKey={(row) => row.id}
              pageSize={10}
              emptyTitle="No linked entitlements"
              emptyDescription="Entitlements link automatically on sync when their name or catalog_key matches, or manually from the suggestions queue."
            />
          </Card>
        </div>
      ) : (
        <EmptyState title="Role not found" />
      )}
      <CustomRoleModal
        open={editing}
        vendorCode={role?.vendor_code ?? ''}
        vendorLabel={role?.vendor ?? role?.vendor_code ?? ''}
        vendorName={role?.vendor ?? role?.vendor_code ?? ''}
        existing={role && editing ? role : undefined}
        onClose={() => setEditing(false)}
        onSaved={() => {
          setEditing(false);
          void detail.reload();
          onChanged?.();
        }}
      />
      {role && confirmingDelete ? (
        <Modal
          open
          title={`Delete the custom role "${role.name}"?`}
          onClose={() => (deleting ? null : setConfirmingDelete(false))}
          footer={
            <>
              <Button variant="ghost" onClick={() => setConfirmingDelete(false)} disabled={deleting}>
                Cancel
              </Button>
              <Button variant="danger" onClick={() => void remove()} loading={deleting} data-testid="custom-role-delete-confirm">
                Delete role
              </Button>
            </>
          }
        >
          <p className="text-sm text-slate-600 dark:text-slate-300" data-testid="custom-role-delete-count">
            {role.linked_count > 0
              ? `${role.linked_count} linked entitlement${role.linked_count === 1 ? '' : 's'} lose${role.linked_count === 1 ? 's' : ''} the link; the privileged flag of each is kept.`
              : 'It has no linked entitlements.'}
          </p>
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            This removes the role from {role.vendor ?? role.vendor_code} and writes an audit entry. Shipped roles cannot be deleted.
          </p>
        </Modal>
      ) : null}
    </Drawer>
  );
}
