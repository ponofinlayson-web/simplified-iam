import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { catalogApi, sourcesApi } from '../../api';
import type { CatalogPendingSuggestion, CatalogSettings } from '../../api/types';
import { useAsync } from '../../hooks/useAsync';
import { Badge, Button, Card, DataTable, Field, Input, Select, Toggle, useToast } from '../ui';
import type { Column } from '../ui';

const CONNECTOR_TYPES: { value: string; label: string }[] = [
  { value: 'delimited_file', label: 'Delimited file' },
  { value: 'ldap', label: 'LDAP' },
  { value: 'entra', label: 'Entra ID' },
  { value: 'web_api', label: 'Web API' },
];
const PATTERN_HINT = 'Python regex, case-insensitive. The first capture group is the catalog role name, e.g. ^Entra-(.+)$ maps an LDAP group "Entra-Global Reader" to the Global Reader role. One pattern per line; matches become suggestions, never automatic links.';

/** Admin-only: auto-link settings, catalog reload, pending pattern suggestions. */
export function CatalogAdminPanel({ onChanged }: { onChanged: () => void }) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const settings = useAsync(() => catalogApi.settings(), []);
  const pending = useAsync(() => catalogApi.suggestions({ limit: 100 }), []);
  const sources = useAsync(() => sourcesApi.list({ limit: 100 }), []);
  const [sourceId, setSourceId] = useState('');

  const save = async (patch: Partial<CatalogSettings>) => {
    setBusy(true);
    try {
      await catalogApi.updateSettings(patch);
      await settings.reload();
      toast('success', 'Catalog settings saved');
    } catch (err) {
      toast('error', 'Save failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  const reload = async () => {
    setBusy(true);
    try {
      const diff = await catalogApi.reload();
      await pending.reload();
      toast('success', 'Catalog reloaded', `${diff.role_count} roles · ${diff.created} new · ${diff.updated} updated · ${diff.retired} retired`);
    } catch (err) {
      toast('error', 'Reload failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  const accept = async (item: CatalogPendingSuggestion) => {
    try {
      await catalogApi.accept(item.entitlement_id);
      await pending.reload();
      onChanged();
      toast('success', 'Suggestion accepted', `${item.entitlement_name} → ${item.role_name}`);
    } catch (err) {
      toast('error', 'Accept failed', err instanceof Error ? err.message : 'Unexpected error');
    }
  };

  const runAutoLink = async (dryRun: boolean) => {
    if (!sourceId) return;
    setBusy(true);
    try {
      const out = await catalogApi.autoLink(Number(sourceId), dryRun);
      toast('success', dryRun ? 'Preview ready' : 'Auto-link applied', `${out.linked} linked · ${out.flagged} flagged · ${out.suggested} suggested`);
      if (!dryRun) {
        await pending.reload();
        onChanged();
      }
    } catch (err) {
      toast('error', 'Auto-link failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  const columns: Column<CatalogPendingSuggestion>[] = [
    { key: 'entitlement', header: 'Entitlement', render: (row) => <span className="font-mono text-xs">{row.entitlement_name}</span> },
    { key: 'source', header: 'Source', render: (row) => row.source_name ?? '—' },
    { key: 'role', header: 'Suggested catalog role', render: (row) => <span>{row.role_name} <span className="text-xs text-slate-500">({row.vendor_code})</span></span> },
    { key: 'privileged', header: 'Privileged', render: (row) => (row.privileged ? <Badge tone="rose">Privileged</Badge> : <span className="text-xs text-slate-500">No</span>) },
    { key: 'confidence', header: 'Confidence', sortValue: (row) => row.confidence, render: (row) => `${Math.round(row.confidence * 100)}%` },
    {
      key: 'accept',
      header: '',
      render: (row) => (
        <Button variant="secondary" className="!px-2 !py-1 text-xs" onClick={() => void accept(row)}>
          Accept
        </Button>
      ),
    },
  ];

  const current = settings.data;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Linking behaviour" description="How tenant entitlements are matched to catalog roles.">
          {current ? (
            <div className="space-y-4">
              <label className="flex items-start gap-3 text-sm">
                <Toggle checked={current.auto_link_enabled} onChange={(v) => void save({ auto_link_enabled: v })} label="Auto-link on sync" disabled={busy} />
                <span>
                  <span className="font-medium text-slate-800 dark:text-slate-100">Auto-link on sync</span>
                  <span className="block text-xs text-slate-500 dark:text-slate-400">Exact catalog_key and vendor-preferred name matches are linked automatically; pattern matches only become suggestions.</span>
                </span>
              </label>
              <label className="flex items-start gap-3 text-sm">
                <Toggle checked={current.sync_privileged} onChange={(v) => void save({ sync_privileged: v })} label="Sync privileged flag" disabled={busy} />
                <span>
                  <span className="font-medium text-slate-800 dark:text-slate-100">Sync the privileged flag</span>
                  <span className="block text-xs text-slate-500 dark:text-slate-400">A linked privileged catalog role raises the entitlement's privileged flag (never lowers it).</span>
                </span>
              </label>
            </div>
          ) : (
            <p className="text-sm text-slate-500">Loading…</p>
          )}
        </Card>
        <Card
          title="Catalog data"
          description="Reload the shipped role catalog after an upgrade."
          actions={
            <Button variant="secondary" icon={<RefreshCw className="h-4 w-4" />} loading={busy} onClick={() => void reload()}>
              Reload catalog
            </Button>
          }
        >
          <div className="space-y-4">
            <div>
              <label className="label">Auto-link a source</label>
              <Select value={sourceId} onChange={(event) => setSourceId(event.target.value)} className="w-full">
                <option value="">Choose a source…</option>
                {(sources.data?.items ?? []).map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </Select>
              <div className="mt-2 flex gap-2">
                <Button variant="secondary" disabled={!sourceId || busy} onClick={() => void runAutoLink(true)}>
                  Preview
                </Button>
                <Button disabled={!sourceId || busy} onClick={() => void runAutoLink(false)}>
                  Apply
                </Button>
              </div>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">Naming patterns: {Object.keys(current?.naming_patterns ?? {}).length} connector types configured.</p>
          </div>
        </Card>
      </div>
      <PatternEditor
        patterns={current?.naming_patterns ?? {}}
        busy={busy}
        onSave={(naming_patterns) => void save({ naming_patterns })}
      />
      <Card title={`Pending suggestions (${pending.data?.total ?? 0})`} description="Pattern matches waiting for an admin decision. Accepting links the entitlement and applies the catalog flag." padded={false}>
        <DataTable
          columns={columns}
          rows={pending.data?.items ?? []}
          loading={pending.loading}
          rowKey={(row) => `${row.entitlement_id}:${row.catalog_role_id}`}
          pageSize={10}
          emptyTitle="No pending suggestions"
          emptyDescription="Sync a source; admin-naming patterns produce suggestions here."
        />
      </Card>
    </div>
  );
}


/** Per-connector naming patterns: tenant-defined, suggestions only (confidence 0.6). */
function PatternEditor({
  patterns,
  busy,
  onSave,
}: {
  patterns: Record<string, string[]>;
  busy: boolean;
  onSave: (patterns: Record<string, string[]>) => void;
}) {
  const toDraft = (value: Record<string, string[]>) =>
    Object.fromEntries(CONNECTOR_TYPES.map((type) => [type.value, (value[type.value] ?? []).join('\n')]));
  const [draft, setDraft] = useState<Record<string, string>>(() => toDraft(patterns));
  useEffect(() => setDraft(toDraft(patterns)), [patterns]);
  const dirty = CONNECTOR_TYPES.some((type) => (draft[type.value] ?? '') !== (patterns[type.value] ?? []).join('\n'));

  const save = () => {
    const next: Record<string, string[]> = {};
    for (const type of CONNECTOR_TYPES) {
      const lines = (draft[type.value] ?? '')
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean);
      if (lines.length > 0) next[type.value] = lines;
    }
    onSave(next);
  };

  return (
    <Card
      title="Naming patterns"
      description="Map tenant group names to catalog roles when names do not match exactly."
      actions={
        <Button variant="secondary" disabled={!dirty || busy} onClick={save}>
          Save patterns
        </Button>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        {CONNECTOR_TYPES.map((type) => (
          <Field key={type.value} label={type.label} hint={type.value === 'ldap' ? PATTERN_HINT : undefined}>
            <Input
              value={draft[type.value] ?? ''}
              onChange={(event) => setDraft((current) => ({ ...current, [type.value]: event.target.value }))}
              placeholder="^Entra-(.+)$"
              className="font-mono text-xs"
              aria-label={`${type.label} naming patterns`}
            />
          </Field>
        ))}
      </div>
    </Card>
  );
}
