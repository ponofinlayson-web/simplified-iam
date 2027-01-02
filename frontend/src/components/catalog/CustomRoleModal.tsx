import { useEffect, useState } from 'react';
import { catalogApi } from '../../api';
import type { CatalogCustomRoleIn, CatalogRoleDetail } from '../../api/types';
import { Button, Field, Input, Modal, Select, Textarea, Toggle, useToast } from '../ui';

/** Stored tiers are the shipped vocabulary (owner | admin | member | other); labels name the tier level. */
const TIERS: { value: string; label: string }[] = [
  { value: 'owner', label: 'Tier 0 · owner of the whole tenant' },
  { value: 'admin', label: 'Tier 1 · administrative' },
  { value: 'member', label: 'Tier 2 · member / everyday' },
  { value: 'other', label: 'Other / no tier' },
];

type Form = {
  name: string;
  key: string;
  description: string;
  summary: string;
  category: string;
  tier: string;
  privileged: boolean;
  privilegedDetail: string;
  isDefault: boolean;
  sourceUrl: string;
};

const DEFAULTS: Form = {
  name: '',
  key: '',
  description: '',
  summary: '',
  category: 'Other',
  tier: 'other',
  privileged: false,
  privilegedDetail: '',
  isDefault: false,
  sourceUrl: '',
};

/** Key/value rows for the attributes editor; one blank row is always shown. */
type Pair = { key: string; value: string };

function toPairs(attributes: Record<string, unknown> | undefined): Pair[] {
  const entries = Object.entries(attributes ?? {});
  return entries.length ? entries.map(([key, value]) => ({ key, value: String(value) })) : [{ key: '', value: '' }];
}

function fromPairs(pairs: Pair[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const pair of pairs) {
    const key = pair.key.trim();
    if (key) out[key] = pair.value;
  }
  return out;
}

/** Create or edit a tenant-defined role inside a vendor. Native roles never go through here. */
export function CustomRoleModal({
  open,
  vendorCode,
  vendorLabel,
  vendorName,
  existing,
  onClose,
  onSaved,
}: {
  open: boolean;
  vendorCode: string;
  /** Vendor name for the title ("Add custom role to {Vendor}"). */
  vendorLabel?: string;
  vendorName: string;
  /** When set the modal edits this role instead of creating one. */
  existing?: CatalogRoleDetail;
  onClose: () => void;
  onSaved: (role: CatalogRoleDetail) => void;
}) {
  const { toast } = useToast();
  const [form, setForm] = useState(DEFAULTS);
  const [pairs, setPairs] = useState<Pair[]>([{ key: '', value: '' }]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setErrors({});
    setForm(
      existing
        ? {
            name: existing.name,
            key: existing.key,
            description: existing.description ?? '',
            summary: existing.summary ?? '',
            category: existing.category ?? 'Other',
            tier: existing.tier || 'other',
            privileged: existing.privileged,
            privilegedDetail: existing.privileged_detail ?? '',
            isDefault: existing.is_default,
            sourceUrl: existing.source_url ?? '',
          }
        : DEFAULTS,
    );
    setPairs(toPairs(existing?.attributes));
  }, [open, existing]);

  const set = <K extends keyof Form>(field: K, value: Form[K]) => setForm((prev) => ({ ...prev, [field]: value }));

  const validate = (): boolean => {
    const next: Record<string, string> = {};
    if (!form.name.trim()) next.name = 'A role name is required.';
    if (!form.description.trim()) next.description = 'Describe what the role grants, in your own words.';
    if (form.privileged && !form.privilegedDetail.trim()) next.privilegedDetail = 'Explain why this role is privileged; it is shown next to the flag.';
    if (form.key && !/^[a-z0-9][a-z0-9-]*$/.test(form.key.trim())) next.key = 'Lower-case letters, digits and dashes only.';
    if (form.sourceUrl && !/^https?:\/\//i.test(form.sourceUrl.trim())) next.sourceUrl = 'Enter an http(s) URL.';
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const submit = async () => {
    if (!validate()) return;
    const body: CatalogCustomRoleIn = {
      name: form.name.trim(),
      description: form.description.trim(),
      summary: form.summary.trim() || null,
      category: form.category.trim() || 'Other',
      tier: form.tier as CatalogCustomRoleIn['tier'],
      privileged: form.privileged,
      privileged_detail: form.privileged ? form.privilegedDetail.trim() : null,
      is_default: form.isDefault,
      source_url: form.sourceUrl.trim() || null,
      attributes: fromPairs(pairs),
    };
    if (form.key.trim()) body.key = form.key.trim();
    setBusy(true);
    try {
      const saved = existing
        ? await catalogApi.updateCustomRole(existing.id, body)
        : await catalogApi.createCustomRole(vendorCode, body);
      toast('success', existing ? 'Custom role updated' : 'Custom role created', `${saved.name} is now part of ${vendorName}.`);
      onSaved(saved);
      if (!existing) onClose(); // a created role closes; an edited one stays open
    } catch (err) {
      toast('error', existing ? 'Update failed' : 'Create failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  const editing = Boolean(existing);

  return (
    <Modal
      open={open}
      title={editing ? 'Edit custom role' : `Add custom role to ${vendorLabel ?? vendorName}`}
      description={
        editing
          ? 'Tenant-defined role. The shipped catalog is never modified.'
          : 'Describe a role your organisation uses that the vendor does not document. It behaves like a native role: it can be linked to entitlements and flagged privileged.'
      }
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => void submit()} disabled={busy} data-testid="custom-role-save">
            {editing ? 'Save changes' : 'Create role'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Role name" error={errors.name} className="sm:col-span-2">
            <Input
              value={form.name}
              onChange={(event) => set('name', event.target.value)}
              placeholder="e.g. Release Manager"
              autoFocus
              data-testid="custom-role-name"
            />
          </Field>
          <Field label="Key" hint="Stable identifier, unique inside the vendor. Derived from the name when left empty." error={errors.key}>
            <Input value={form.key} onChange={(event) => set('key', event.target.value)} placeholder="release-manager" data-testid="custom-role-key" />
          </Field>
          <Field label="Category" hint="Free text; used for grouping and filters.">
            <Input value={form.category} onChange={(event) => set('category', event.target.value)} data-testid="custom-role-category" />
          </Field>
          <Field label="Description" hint="In your own words. Required." error={errors.description} className="sm:col-span-2">
            <Textarea value={form.description} onChange={(event) => set('description', event.target.value)} rows={3} data-testid="custom-role-description" />
          </Field>
          <Field label="Summary" hint="Optional one-liner shown under the description." className="sm:col-span-2">
            <Input value={form.summary} onChange={(event) => set('summary', event.target.value)} data-testid="custom-role-summary" />
          </Field>
          <Field label="Tier" hint="Where the role sits in the vendor's own model.">
            <Select value={form.tier} onChange={(event) => set('tier', event.target.value)} className="w-full" data-testid="custom-role-tier">
              {TIERS.map((tier) => (
                <option key={tier.value} value={tier.value}>
                  {tier.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Default role" hint="On when every user of the vendor gets this role.">
            <div className="flex h-10 items-center">
              <Toggle checked={form.isDefault} onChange={(checked) => set('isDefault', checked)} label="Default role" />
            </div>
          </Field>
          <Field label="Source URL" hint="Optional link to an internal document describing the role." error={errors.sourceUrl}>
            <Input value={form.sourceUrl} onChange={(event) => set('sourceUrl', event.target.value)} placeholder="https://wiki.example.com/roles/release-manager" data-testid="custom-role-source-url" />
          </Field>
        </div>

        <section className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Privileged</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">Flag this role as privileged in access reviews, campaigns and the dashboard.</p>
            </div>
            <Toggle checked={form.privileged} onChange={(checked) => set('privileged', checked)} label="Privileged" />
          </div>
          {form.privileged ? (
            <Field label="Why privileged" hint="Required. Shown next to the flag and stored in the audit trail." error={errors.privilegedDetail} className="mt-3">
              <Textarea value={form.privilegedDetail} onChange={(event) => set('privilegedDetail', event.target.value)} rows={2} placeholder="e.g. Can deploy to production and approve releases." data-testid="custom-role-reason" />
            </Field>
          ) : null}
        </section>

        <section className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
          <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Attributes</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">Optional key/value pairs kept on the role (e.g. scope = group).</p>
          <div className="mt-2 space-y-2">
            {pairs.map((pair, index) => (
              <div key={index} className="flex gap-2">
                <Input
                  value={pair.key}
                  onChange={(event) => setPairs((prev) => prev.map((item, i) => (i === index ? { ...item, key: event.target.value } : item)))}
                  placeholder="key"
                  aria-label={`Attribute ${index + 1} key`}
                  className="w-40"
                />
                <Input
                  value={pair.value}
                  onChange={(event) => setPairs((prev) => prev.map((item, i) => (i === index ? { ...item, value: event.target.value } : item)))}
                  placeholder="value"
                  aria-label={`Attribute ${index + 1} value`}
                />
                <Button variant="ghost" className="!px-2" onClick={() => setPairs((prev) => (prev.length > 1 ? prev.filter((_, i) => i !== index) : [{ key: '', value: '' }]))} aria-label={`Remove attribute ${index + 1}`}>
                  ✕
                </Button>
              </div>
            ))}
          </div>
          <Button variant="ghost" className="mt-2 !px-2 text-xs" onClick={() => setPairs((prev) => [...prev, { key: '', value: '' }])} data-testid="custom-role-add-attribute">
            + Add attribute
          </Button>
        </section>

      </div>
    </Modal>
  );
}
