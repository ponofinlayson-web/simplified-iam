import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, GripVertical, RefreshCw } from 'lucide-react';
import { precedenceApi } from '../../api';
import type {
  PrecedenceImpact,
  PrecedenceManagerChange,
  PrecedenceOut,
  PrecedenceSource,
} from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Modal, Skeleton, useToast } from '../ui';

interface Props {
  open: boolean;
  onClose: () => void;
  onApplied?: () => void;
}

const SOURCE_TYPE_LABEL: Record<string, string> = {
  delimited_file: 'File',
  ldap: 'LDAP',
  entra: 'Entra ID',
  web_api: 'Web API',
  database: 'Database',
  manual: 'Manual',
};

/**
 * Authoritative precedence: drag to reorder, see the impact immediately, apply in one step.
 * Strict top-wins: the first source that has an identity supplies its attributes; lower
 * sources never fill gaps that the winner leaves empty.
 */
export function PrecedenceModal({ open, onClose, onApplied }: Props) {
  const { toast } = useToast();
  const [data, setData] = useState<PrecedenceOut | null>(null);
  const [order, setOrder] = useState<PrecedenceSource[]>([]);
  const [draft, setDraft] = useState<number[] | null>(null);
  const [impact, setImpact] = useState<PrecedenceImpact | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [busy, setBusy] = useState<'apply' | 'recompute' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PrecedenceImpact | null>(null);

  useEffect(() => {
    if (!open) return;
    setData(null);
    setImpact(null);
    setDraft(null);
    setResult(null);
    setError(null);
    precedenceApi
      .get()
      .then((loaded) => {
        setData(loaded);
        setOrder(loaded.order);
      })
      .catch((err) => setError(errorMessage(err)));
  }, [open]);

  const dirty = useMemo(() => {
    if (!data) return false;
    const current = draft ?? data.source_ids;
    return current.length !== data.source_ids.length || current.some((id, index) => id !== data.source_ids[index]);
  }, [data, draft]);

  // Preview whenever the draft order changes (debounced): the impact panel is always current.
  useEffect(() => {
    if (!open || !data) return;
    const ids = draft ?? data.source_ids;
    if (ids.length < 2) return;
    let cancelled = false;
    setPreviewing(true);
    const timer = window.setTimeout(() => {
      precedenceApi
        .preview(ids)
        .then((res) => {
          if (!cancelled) setImpact(res);
        })
        .catch((err) => {
          if (!cancelled) setError(errorMessage(err));
        })
        .finally(() => {
          if (!cancelled) setPreviewing(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, data, draft]);

  const ordered = useMemo(() => {
    const ids = draft ?? order.map((source) => source.id);
    const byId = new Map(order.map((source) => [source.id, source]));
    return ids.map((id) => byId.get(id)).filter((source): source is PrecedenceSource => Boolean(source));
  }, [order, draft]);

  const move = (from: number, to: number) => {
    if (to < 0 || to >= ordered.length || from === to) return;
    const ids = ordered.map((source) => source.id);
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    setDraft(ids);
  };

  const onDrop = (index: number) => {
    if (dragIndex === null) return;
    move(dragIndex, index);
    setDragIndex(null);
  };

  const apply = async () => {
    setBusy('apply');
    setError(null);
    try {
      const applied = await precedenceApi.apply(draft ?? data?.source_ids ?? []);
      setDraft(null);
      setData(applied);
      setOrder(applied.order);
      setResult({ ...(impact ?? emptyImpact(applied.source_ids)), ...applied.recompute });
      toast('success', 'Precedence applied', `${applied.recompute.identities} identities recomputed`);
      onApplied?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const recompute = async () => {
    setBusy('recompute');
    setError(null);
    try {
      const res = await precedenceApi.recompute();
      toast('success', 'Recomputed', `${res.identities} identities checked, ${res.value_changes} value changes`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const names = new Map(ordered.map((source) => [source.id, source.name]));
  const panel = result ?? impact;

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="xl"
      title="Authoritative precedence"
      description="Drag to reorder. The first source that has an identity supplies all of its attributes (strict top-wins)."
      footer={
        <>
          <span className="mr-auto text-xs text-slate-500 dark:text-slate-400">
            {dirty ? 'Unsaved order — preview below' : 'Order saved'}
          </span>
          <Button variant="ghost" onClick={() => void recompute()} loading={busy === 'recompute'} icon={<RefreshCw className="h-4 w-4" />}>
            Recompute all
          </Button>
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button onClick={() => void apply()} loading={busy === 'apply'} disabled={!dirty || !data} data-testid="precedence-apply">
            Apply order
          </Button>
        </>
      }
    >
      {error ? (
        <p className="mb-4 text-sm text-rose-600 dark:text-rose-400" data-testid="precedence-error">
          {error}
        </p>
      ) : null}
      {!data ? (
        <Skeleton className="h-64" />
      ) : ordered.length === 0 ? (
        <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          No authoritative sources yet. Mark a source authoritative on the Sources page to include it here.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">Order (top wins)</p>
            <ol className="space-y-2" data-testid="precedence-list">
              {ordered.map((source, index) => (
                <li
                  key={source.id}
                  draggable
                  onDragStart={() => setDragIndex(index)}
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={() => onDrop(index)}
                  className={`flex items-center gap-3 rounded-lg border bg-white px-3 py-2.5 shadow-card transition dark:bg-slate-900 ${
                    dragIndex === index ? 'border-indigo-400 ring-2 ring-indigo-200' : 'border-slate-200 dark:border-slate-800'
                  }`}
                  data-testid="precedence-row"
                >
                  <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-slate-400" aria-hidden />
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-indigo-50 text-xs font-semibold text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300">
                    {index + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-sm font-medium text-slate-900 dark:text-slate-100" data-testid="precedence-source-name">
                        {source.name}
                      </p>
                      {source.has_profile ? null : (
                        <span
                          className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:bg-amber-500/10 dark:text-amber-300"
                          title={`${source.name} is authoritative but has no identity profile`}
                          data-testid="precedence-no-profile"
                        >
                          <AlertTriangle className="h-3 w-3" aria-hidden />
                          no profile
                        </span>
                      )}
                    </div>
                    <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                      {SOURCE_TYPE_LABEL[source.source_type] ?? source.source_type} · {source.account_count} accounts ·{' '}
                      {source.identities} identities
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30 dark:hover:bg-slate-800"
                      onClick={() => move(index, index - 1)}
                      disabled={index === 0}
                      aria-label={`Move ${source.name} up`}
                    >
                      <ArrowUp className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30 dark:hover:bg-slate-800"
                      onClick={() => move(index, index + 1)}
                      disabled={index === ordered.length - 1}
                      aria-label={`Move ${source.name} down`}
                    >
                      <ArrowDown className="h-4 w-4" />
                    </button>
                  </div>
                </li>
              ))}
            </ol>
            {data.authoritative_missing_profile.length > 0 ? (
              <p className="mt-3 flex items-start gap-2 text-xs text-amber-700 dark:text-amber-300">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  {data.authoritative_missing_profile.map((source) => source.name).join(', ')}{' '}
                  {data.authoritative_missing_profile.length === 1 ? 'is' : 'are'} authoritative but{' '}
                  {data.authoritative_missing_profile.length === 1 ? 'has' : 'have'} no identity profile, so no identity is built
                  from {data.authoritative_missing_profile.length === 1 ? 'it' : 'them'}.
                </span>
              </p>
            ) : null}
            {data.non_authoritative.length > 0 ? (
              <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                Not in the order (not authoritative): {data.non_authoritative.map((source) => source.name).join(', ')}
              </p>
            ) : null}
            <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              {data.total_identities} identities · {data.unclaimed_identities} not claimed by any authoritative source
            </p>
          </div>

          <div className="space-y-3" data-testid="precedence-impact">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                {result ? 'Applied' : 'Impact preview'}
              </p>
              {previewing ? <span className="text-xs text-slate-400">Recalculating…</span> : null}
            </div>
            {!panel ? (
              <Skeleton className="h-40" />
            ) : (
              <>
                <div className="grid grid-cols-3 gap-2">
                  <Stat label="Attribute source" value={panel.attribute_source_changed} />
                  <Stat label="Manager changed" value={panel.manager_changed} />
                  <Stat label="Value changes" value={panel.value_changes} />
                </div>
                {panel.unchanged ? (
                  <p className="text-sm text-slate-500 dark:text-slate-400">The new order changes nothing.</p>
                ) : (
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    {panel.identities_affected} {panel.identities_affected === 1 ? 'identity' : 'identities'} will be recomputed.
                  </p>
                )}
                <div>
                  <p className="mb-1 text-xs font-medium text-slate-500 dark:text-slate-400">Sample</p>
                  {panel.sample.length === 0 ? (
                    <p className="text-xs text-slate-400">No identities are affected.</p>
                  ) : (
                    <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                      {panel.sample.slice(0, 6).map((row) => (
                        <li key={row.identity_id} className="px-3 py-2 text-xs">
                          <p className="font-medium text-slate-800 dark:text-slate-100">
                            {row.display_name ?? row.username}{' '}
                            <span className="font-normal text-slate-400">({row.username})</span>
                          </p>
                          <p className="text-slate-500 dark:text-slate-400">
                            {names.get(row.from_source_id ?? -1) ?? '—'} → {names.get(row.to_source_id ?? -1) ?? '—'}
                            {row.fields && row.fields.length > 0 ? ` · ${row.fields.join(', ')}` : ''}
                            {row.manager ? ` · manager → ${managerLabel(row.manager)}` : ''}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

/** The manager an identity moves to; "none" when the new order clears the manager. */
function managerLabel(change: PrecedenceManagerChange): string {
  if (change.after === null) return 'none';
  return change.after_name ?? `identity #${change.after}`;
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-800">
      <p className="text-lg font-semibold text-slate-900 dark:text-slate-50">{value}</p>
      <p className="text-[11px] uppercase tracking-wider text-slate-400">{label}</p>
    </div>
  );
}

function emptyImpact(ids: number[]): PrecedenceImpact {
  return {
    order: ids,
    source_ids: ids,
    attribute_source_changed: 0,
    manager_changed: 0,
    value_changes: 0,
    identities_affected: 0,
    unchanged: true,
    sample: [],
  };
}

export function PrecedenceBadges({ data }: { data: PrecedenceOut | null }) {
  if (!data) return null;
  return (
    <div className="flex flex-wrap gap-2">
      <Badge tone="indigo">{data.order.length} authoritative</Badge>
      <Badge tone={data.authoritative_missing_profile.length ? 'amber' : 'slate'}>
        {data.authoritative_missing_profile.length} without profile
      </Badge>
    </div>
  );
}
