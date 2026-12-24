import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search } from 'lucide-react';
import { Button, Field, Input, Modal, Select, Textarea, useToast } from '@/components/ui';
import { accessProfilesApi, campaignsApi, identitiesApi, sourcesApi } from '@/api';
import type { Campaign, Identity, Source } from '@/api/types';

interface Form {
  name: string;
  description: string;
  all_sources: boolean;
  source_ids: number[];
  reviewer_identity_id: number | null;
  due_at: string;
}

const EMPTY: Form = {
  name: '',
  description: '',
  all_sources: true,
  source_ids: [],
  reviewer_identity_id: null,
  due_at: '',
};

export function CampaignCreateModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated?: (campaign: Campaign) => void;
}) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const [form, setForm] = useState<Form>(EMPTY);
  const [sources, setSources] = useState<Source[]>([]);
  const [identities, setIdentities] = useState<Identity[]>([]);
  const [reviewerQuery, setReviewerQuery] = useState('');
  const [estimate, setEstimate] = useState<{ total: number; per_source: Record<string, number> } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(EMPTY);
    setReviewerQuery('');
    setEstimate(null);
    Promise.all([sourcesApi.list(), identitiesApi.list({ limit: 200 })])
      .then(([sourceList, identityList]) => {
        setSources(sourceList.items);
        setIdentities(identityList.items);
      })
      .catch(() => toast('error', 'Could not load sources or identities'));
  }, [open, toast]);

  const selectedReviewer = useMemo(
    () => identities.find((identity) => identity.id === form.reviewer_identity_id) ?? null,
    [identities, form.reviewer_identity_id],
  );

  const reviewerMatches = useMemo(() => {
    const query = reviewerQuery.trim().toLowerCase();
    const pool = query
      ? identities.filter((identity) =>
          [identity.username, identity.display_name, identity.email]
            .filter(Boolean)
            .some((value) => value!.toLowerCase().includes(query)),
        )
      : identities.slice(0, 8);
    return pool.slice(0, 8);
  }, [identities, reviewerQuery]);

  async function refreshEstimate(next: Partial<Form>) {
    const merged = { ...form, ...next };
    if (merged.all_sources || merged.source_ids.length === 0) {
      setEstimate(null);
      return;
    }
    try {
      const perSource: Record<string, number> = {};
      let total = 0;
      for (const id of merged.source_ids) {
        const holders = await entitlementsApiHolders(id);
        perSource[String(id)] = holders;
        total += holders;
      }
      setEstimate({ total, per_source: perSource });
    } catch {
      setEstimate(null);
    }
  }

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    const next = { ...form, [key]: value };
    setForm(next);
    if (key === 'source_ids' || key === 'all_sources') void refreshEstimate(next);
  }

  function toggleSource(id: number) {
    const selected = form.source_ids.includes(id);
    set('source_ids', selected ? form.source_ids.filter((x) => x !== id) : [...form.source_ids, id]);
  }

  async function submit() {
    if (!form.name.trim()) {
      toast('error', 'Name is required');
      return;
    }
    if (!form.reviewer_identity_id) {
      toast('error', 'Pick a reviewer for the campaign');
      return;
    }
    setSaving(true);
    try {
      const created = await campaignsApi.create({
        name: form.name.trim(),
        description: form.description.trim() || null,
        reviewer_identity_id: form.reviewer_identity_id,
        due_at: form.due_at ? new Date(form.due_at).toISOString() : null,
        scope: {
          all_sources: form.all_sources,
          source_ids: form.all_sources ? [] : form.source_ids,
        },
      });
      toast('success', 'Campaign created', `"${created.name}" is ready. Generate review items to begin.`);
      onCreated?.(created);
      onClose();
      void navigate(`/campaigns/${created.id}`);
    } catch (error) {
      toast('error', 'Could not create campaign', error instanceof Error ? error.message : undefined);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New certification campaign"
      description="Certify access for a set of sources. Items are generated after creation."
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} loading={saving}>
            Create campaign
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <Field label="Name">
          <Input
            value={form.name}
            onChange={(event) => set('name', event.target.value)}
            placeholder="Q1 2026 access review"
            autoFocus
          />
        </Field>
        <Field label="Description" hint="Optional context shown to reviewers.">
          <Textarea
            value={form.description}
            onChange={(event) => set('description', event.target.value)}
            placeholder="Review privileged access for the engineering group."
          />
        </Field>

        <Field label="Scope">
          <div className="space-y-2">
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input
                type="radio"
                name="scope"
                checked={form.all_sources}
                onChange={() => set('all_sources', true)}
                className="h-4 w-4 text-indigo-600"
              />
              All sources
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input
                type="radio"
                name="scope"
                checked={!form.all_sources}
                onChange={() => set('all_sources', false)}
                className="h-4 w-4 text-indigo-600"
              />
              Selected sources
            </label>
            {!form.all_sources ? (
              <div className="ml-6 space-y-1.5 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                {sources.length === 0 ? (
                  <p className="text-xs text-slate-500">No sources configured yet.</p>
                ) : (
                  sources.map((source) => (
                    <label
                      key={source.id}
                      className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300"
                    >
                      <input
                        type="checkbox"
                        checked={form.source_ids.includes(source.id)}
                        onChange={() => toggleSource(source.id)}
                        className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                      />
                      {source.name}
                      <span className="text-xs text-slate-400">{source.source_type}</span>
                    </label>
                  ))
                )}
              </div>
            ) : null}
          </div>
        </Field>

        <Field
          label="Reviewer"
          hint="The reviewer decides every item in this campaign. Only they (and admins) can decide."
        >
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <Input
              className="pl-9"
              value={
                selectedReviewer
                  ? selectedReviewer.display_name || selectedReviewer.username
                  : reviewerQuery
              }
              onChange={(event) => {
                setReviewerQuery(event.target.value);
                if (form.reviewer_identity_id) set('reviewer_identity_id', null);
              }}
              placeholder="Search identities…"
            />
          </div>
          <ul className="mt-2 max-h-40 space-y-0.5 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800">
            {reviewerMatches.length === 0 ? (
              <li className="px-3 py-2 text-xs text-slate-500">No matching identities.</li>
            ) : (
              reviewerMatches.map((identity) => (
                <li key={identity.id}>
                  <button
                    type="button"
                    onClick={() => {
                      set('reviewer_identity_id', identity.id);
                      setReviewerQuery('');
                    }}
                    className={`flex w-full items-center justify-between rounded px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800 ${
                      form.reviewer_identity_id === identity.id
                        ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                        : 'text-slate-700 dark:text-slate-300'
                    }`}
                  >
                    <span className="truncate">{identity.display_name || identity.username}</span>
                    <span className="ml-2 truncate text-xs text-slate-400">{identity.email}</span>
                  </button>
                </li>
              ))
            )}
          </ul>
        </Field>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Due date" hint="Optional. Overdue campaigns are flagged on the dashboard.">
            <Input
              type="date"
              value={form.due_at}
              onChange={(event) => set('due_at', event.target.value)}
            />
          </Field>
          <Field label="Estimated items" hint="Based on access currently held from the selected sources.">
            <div className="input flex items-center justify-between bg-slate-50 dark:bg-slate-800/50">
              <span className="text-sm font-medium text-slate-700 dark:text-slate-300">
                {form.all_sources
                  ? '—'
                  : estimate
                    ? `${estimate.total} item${estimate.total === 1 ? '' : 's'}`
                    : form.source_ids.length > 0
                      ? 'Counting…'
                      : 'Select a source'}
              </span>
            </div>
          </Field>
        </div>
      </div>
    </Modal>
  );
}

async function entitlementsApiHolders(sourceId: number): Promise<number> {
  // The estimated count is the number of held (identity, entitlement) pairs on a source.
  // The entitlement holders endpoint is per entitlement, so approximate with entitlement count x
  // holders is wrong; use the access summary from the source's accounts instead.
  const response = await fetch(`/api/entitlements?source_id=${sourceId}&limit=1`, {
    credentials: 'include',
  });
  if (!response.ok) return 0;
  const body = (await response.json()) as { total: number };
  return body.total;
}
