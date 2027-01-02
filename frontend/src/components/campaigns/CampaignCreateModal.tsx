import { useEffect, useMemo, useState } from 'react';
import type { ChangeEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowDown, ArrowUp, Search, Trash2 } from 'lucide-react';
import { Button, Field, Input, Modal, Select, Textarea, Toggle, useToast } from '../ui';
import { campaignsApi, identitiesApi, routingApi, sourcesApi } from '../../api';
import type { Campaign, Identity, RoutingSettings, Source } from '../../api/types';
import { IdentitySelect, ROLE_LABEL, ROUTE_ROLES } from '../governance/RoutingCard';

interface Form {
  name: string;
  description: string;
  all_sources: boolean;
  source_ids: number[];
  reviewer_identity_id: number | null;
  due_at: string;
  revoke_route: string[] | null;
  route_other_identity_id: number | null;
  allow_self_review: boolean;
  stages: string[];
}

const EMPTY: Form = {
  name: '',
  description: '',
  all_sources: true,
  source_ids: [],
  reviewer_identity_id: null,
  due_at: '',
  revoke_route: null,
  route_other_identity_id: null,
  allow_self_review: false,
  stages: [],
};

const STAGE_KINDS = ['manager', 'entitlement_owner', 'source_owner'] as const;
type StageKind = (typeof STAGE_KINDS)[number];

const STAGE_LABEL: Record<StageKind, string> = {
  manager: 'Manager',
  entitlement_owner: 'Entitlement owner',
  source_owner: 'Source owner',
};

interface Estimate {
  total: number;
  per_source: Record<string, number>;
}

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
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [saving, setSaving] = useState(false);
  const [defaultRoute, setDefaultRoute] = useState<string[]>([]);

  useEffect(() => {
    if (!open) return;
    setForm(EMPTY);
    setReviewerQuery('');
    setEstimate(null);
    routingApi
      .get()
      .then((settings: RoutingSettings) => {
        setDefaultRoute(settings.default_revoke_route);
        setForm((current) => ({
          ...current,
          allow_self_review: settings.allow_self_review,
        }));
      })
      .catch(() => setDefaultRoute([]));
    Promise.all([sourcesApi.list(), identitiesApi.list({ limit: 200 })])
      .then(([sourceList, identityList]) => {
        setSources(sourceList.items);
        setIdentities(identityList.items);
      })
      .catch(() => toast('error', 'Could not load sources or identities'));
  }, [open, toast]);

  const revokeRoute = form.revoke_route ?? defaultRoute;

  function updateRevokeRoute(next: string[]) {
    setForm((current) => ({ ...current, revoke_route: next }));
  }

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
    if (next.all_sources || (next.source_ids ?? []).length === 0) {
      setEstimate(null);
      return;
    }
    try {
      const result = await campaignsApi.estimate({
        all_sources: false,
        source_ids: next.source_ids,
      });
      setEstimate({ total: result.total, per_source: {} });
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
        revoke_route: form.revoke_route ?? revokeRoute,
        route_other_identity_id: form.route_other_identity_id,
        allow_self_review: form.allow_self_review,
        stages: form.stages.length > 0 ? form.stages : undefined,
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
            onChange={(event: ChangeEvent<HTMLTextAreaElement>) =>
              set('description', event.target.value)
            }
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
              onChange={(event: ChangeEvent<HTMLInputElement>) => {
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
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                set('due_at', event.target.value)
              }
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

        <Field
          label="Revokes go to"
          hint="Who is asked to remove revoked access in this campaign. The default comes from Settings → Routing."
        >
          <ol className="flex flex-wrap items-center gap-2">
            {revokeRoute.length === 0 ? (
              <li className="text-xs text-slate-400">Empty — administrators</li>
            ) : (
              revokeRoute.map((role, index) => (
                <li key={`${role}-${index}`} className="flex items-center gap-1.5">
                  <span className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                    {ROLE_LABEL[role] ?? role}
                    <button
                      type="button"
                      className="ml-1 rounded p-0.5 text-slate-400 hover:text-rose-600"
                      aria-label={`Remove ${role}`}
                      onClick={() => updateRevokeRoute(revokeRoute.filter((_, i) => i !== index))}
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                    {index > 0 ? (
                      <button
                        type="button"
                        className="rounded p-0.5 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                        aria-label={`Move ${role} up`}
                        onClick={() => {
                          const next = [...revokeRoute];
                          [next[index - 1], next[index]] = [next[index], next[index - 1]];
                          updateRevokeRoute(next);
                        }}
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                    ) : null}
                    {index < revokeRoute.length - 1 ? (
                      <button
                        type="button"
                        className="rounded p-0.5 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                        aria-label={`Move ${role} down`}
                        onClick={() => {
                          const next = [...revokeRoute];
                          [next[index + 1], next[index]] = [next[index], next[index + 1]];
                          updateRevokeRoute(next);
                        }}
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                    ) : null}
                  </span>
                  {index < revokeRoute.length - 1 ? <span className="text-slate-400">→</span> : null}
                </li>
              ))
            )}
            <Select
              value=""
              onChange={(event) => {
                const role = event.target.value;
                if (!role) return;
                updateRevokeRoute([...revokeRoute, role]);
              }}
              className="w-44"
              aria-label="Add role to revokes"
            >
              <option value="">Add role…</option>
              {ROUTE_ROLES.filter((role) => !revokeRoute.includes(role)).map((role) => (
                <option key={role} value={role}>
                  {ROLE_LABEL[role]}
                </option>
              ))}
            </Select>
          </ol>
          {revokeRoute.includes('other') ? (
            <div className="mt-2" data-testid="campaign-route-other">
              <IdentitySelect
                value={form.route_other_identity_id}
                onChange={(id) => setForm((current) => ({ ...current, route_other_identity_id: id }))}
                placeholder="Pick the identity for “Other”"
                testId="campaign-route-other-select"
              />
            </div>
          ) : null}
        </Field>

        <Field
          label="Review stages"
          hint="Leave empty for a single-stage campaign. Each stage certifies before the item moves on; a revoke at any stage wins immediately."
        >
          <ol className="space-y-2" data-testid="stage-builder">
            {form.stages.map((kind, index) => (
              <li key={`${kind}-${index}`} className="flex items-center gap-2" data-testid={`stage-row-${index}`}>
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-indigo-100 text-xs font-semibold text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-300">
                  {index + 1}
                </span>
                <span className="flex-1 text-sm text-slate-700 dark:text-slate-300">{STAGE_LABEL[kind as StageKind]}</span>
                <Button
                  variant="ghost"
                  className="px-2 py-1"
                  disabled={index === 0}
                  aria-label={`Move stage ${index + 1} up`}
                  onClick={() => {
                    const next = [...form.stages];
                    [next[index - 1], next[index]] = [next[index], next[index - 1]];
                    setForm((current) => ({ ...current, stages: next }));
                  }}
                >
                  <ArrowUp className="h-4 w-4" />
                </Button>
                <Button
                  variant="ghost"
                  className="px-2 py-1"
                  disabled={index === form.stages.length - 1}
                  aria-label={`Move stage ${index + 1} down`}
                  onClick={() => {
                    const next = [...form.stages];
                    [next[index + 1], next[index]] = [next[index], next[index + 1]];
                    setForm((current) => ({ ...current, stages: next }));
                  }}
                >
                  <ArrowDown className="h-4 w-4" />
                </Button>
                <Button
                  variant="ghost"
                  className="px-2 py-1"
                  aria-label={`Remove stage ${index + 1}`}
                  onClick={() =>
                    setForm((current) => ({
                      ...current,
                      stages: current.stages.filter((_, position) => position !== index),
                    }))
                  }
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </li>
            ))}
            <Select
              value=""
              onChange={(event) => {
                const kind = event.target.value;
                if (!kind) return;
                setForm((current) => ({ ...current, stages: [...current.stages, kind] }));
              }}
              className="w-56"
              aria-label="Add review stage"
              data-testid="stage-add"
            >
              <option value="">Add stage…</option>
              {STAGE_KINDS.map((kind) => (
                <option key={kind} value={kind} disabled={form.stages.includes(kind)}>
                  {STAGE_LABEL[kind]}
                </option>
              ))}
            </Select>
          </ol>
        </Field>

        <div className="flex items-start justify-between gap-4 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
          <div>
            <p className="text-sm font-medium text-slate-800 dark:text-slate-100">Allow self-review</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Reviewers cannot certify their own access unless an administrator approves an override.
              Turn this on only for this campaign.
            </p>
          </div>
          <Toggle
            checked={form.allow_self_review}
            onChange={(checked) => setForm((current) => ({ ...current, allow_self_review: checked }))}
            label="Allow self-review"
          />
        </div>
      </div>
    </Modal>
  );
}
