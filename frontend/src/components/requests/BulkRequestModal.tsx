import { useEffect, useMemo, useState } from 'react';
import { Layers } from 'lucide-react';
import { accessProfilesApi, requestsApi } from '../../api';
import type { AccessProfile, BulkRequestFailed } from '../../api/types';
import { errorMessage, useAsync } from '../../hooks/useAsync';
import { Badge, Button, Field, Input, Modal, Textarea, useToast } from '../ui';

export function BulkRequestModal({
  open,
  onClose,
  onSubmitted,
}: {
  open: boolean;
  onClose: () => void;
  onSubmitted?: (created: number, failed: number) => void;
}) {
  const { toast } = useToast();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [query, setQuery] = useState('');
  const [justification, setJustification] = useState('');
  const [startsAt, setStartsAt] = useState('');
  const [expiresAt, setExpiresAt] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<{ created: number; failed: BulkRequestFailed[] } | null>(null);

  const profiles = useAsync(() => accessProfilesApi.list(), [open], { enabled: open });

  useEffect(() => {
    if (!open) return;
    setSelected(new Set());
    setQuery('');
    setJustification('');
    setStartsAt('');
    setExpiresAt('');
    setResult(null);
  }, [open]);

  const requestable = useMemo(() => (profiles.data ?? []).filter((row) => row.requestable !== false && row.is_active), [profiles.data]);
  const needle = query.trim().toLowerCase();
  const matches = (needle ? requestable.filter((row) => `${row.name} ${row.description ?? ''}`.toLowerCase().includes(needle)) : requestable).slice(0, 50);

  const windowInvalid = Boolean(startsAt && expiresAt && expiresAt <= startsAt);
  const canSubmit = selected.size > 0 && !windowInvalid && !submitting;

  function toggle(id: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function submit() {
    if (!canSubmit) return;
    setSubmitting(true);
    setResult(null);
    try {
      const items = [...selected].map((id) => ({
        access_profile_id: id,
        justification: justification.trim() || null,
        starts_at: startsAt ? new Date(startsAt).toISOString() : null,
        expires_at: expiresAt ? new Date(expiresAt).toISOString() : null,
      }));
      const res = await requestsApi.bulk({ items });
      setResult({ created: res.created.length, failed: res.failed });
      toast(
        res.failed.length === 0 ? 'success' : 'warning',
        `${res.created.length} request${res.created.length === 1 ? '' : 's'} submitted`,
        res.failed.length ? `${res.failed.length} failed — see the list below.` : undefined,
      );
      onSubmitted?.(res.created.length, res.failed.length);
    } catch (err) {
      toast('error', 'Could not submit', errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Bulk request access"
      description="Request several access profiles at once. Each item becomes its own access request."
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button loading={submitting} disabled={!canSubmit} onClick={() => void submit()} data-testid="bulk-submit">
            Submit {selected.size} request{selected.size === 1 ? '' : 's'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Access profiles" hint={`${selected.size} selected. Only active, requestable profiles are listed.`}>
          <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Filter profiles…" data-testid="bulk-filter" />
          <ul className="mt-2 max-h-72 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800" data-testid="bulk-profile-list">
            {matches.length === 0 ? (
              <li className="px-3 py-2 text-xs text-slate-500">No requestable profiles match.</li>
            ) : (
              matches.map((row: AccessProfile) => {
                const checked = selected.has(row.id);
                return (
                  <li key={row.id}>
                    <label className="flex cursor-pointer items-start gap-3 px-3 py-2 text-left hover:bg-slate-100 dark:hover:bg-slate-800">
                      <input
                        type="checkbox"
                        className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                        checked={checked}
                        onChange={() => toggle(row.id)}
                        data-testid="bulk-profile-checkbox"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-slate-800 dark:text-slate-200">{row.name}</span>
                        <span className="block truncate text-xs text-slate-500">
                          {row.description ?? `Source #${row.source_id}`} · {row.entitlements.length} entitlement{row.entitlements.length === 1 ? '' : 's'}
                        </span>
                      </span>
                      {row.entitlements.some((item) => item.is_privileged) ? <Badge tone="rose">Privileged</Badge> : null}
                    </label>
                  </li>
                );
              })
            )}
          </ul>
        </Field>

        <Field label="Justification (optional)" hint="Applies to every item in this batch.">
          <Textarea value={justification} onChange={(event) => setJustification(event.target.value)} placeholder="Why is this access needed?" rows={2} data-testid="bulk-justification" />
        </Field>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Start (optional)" hint="When the access becomes active. Times are UTC.">
            <Input type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} data-testid="bulk-starts-at" />
          </Field>
          <Field label="Expiry (optional)" hint="When the access is revoked automatically. Times are UTC.">
            <Input type="datetime-local" value={expiresAt} onChange={(event) => setExpiresAt(event.target.value)} aria-invalid={windowInvalid} data-testid="bulk-expires-at" />
          </Field>
        </div>
        {windowInvalid ? (
          <p role="alert" className="text-xs text-rose-600 dark:text-rose-400">
            Expiry must be after the start time.
          </p>
        ) : null}

        {result ? (
          <div className="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800" data-testid="bulk-result">
            <p className="text-sm text-slate-700 dark:text-slate-300">
              <Layers className="mr-1 inline h-4 w-4" />
              {result.created} created, {result.failed.length} failed.
            </p>
            {result.failed.length > 0 ? (
              <ul className="space-y-1 text-xs text-rose-600 dark:text-rose-400">
                {result.failed.map((item) => (
                  <li key={item.index} data-testid="bulk-failed-item">
                    Item {item.index + 1}: {item.detail}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </div>
    </Modal>
  );
}
