import { useState } from 'react';
import { FileCheck, RefreshCw } from 'lucide-react';
import { sourcesApi } from '../api';
import type { ExportSchema, ExportSchemaColumn } from '../api/types';
import { useAsync, errorMessage } from '../hooks/useAsync';
import { Badge, Button, DataTable, Input, Modal, PageSkeleton, Toggle, useToast } from '../components/ui';
import type { Column } from '../components/ui';

const CONFIDENCE_TONE = { verified: 'emerald', partial: 'indigo', inferred: 'slate' } as const;

export function ExportSchemas() {
  const { toast } = useToast();
  const [editing, setEditing] = useState<ExportSchema | null>(null);
  const list = useAsync(() => sourcesApi.exportSchemas(), []);
  const [reloading, setReloading] = useState(false);

  const reload = async () => {
    setReloading(true);
    try {
      const result = await sourcesApi.reloadExportSchemas();
      toast('success', `Verified data refreshed (${result.created} new, ${result.updated} updated, ${result.unchanged} unchanged)`);
      await list.reload();
    } catch (err) {
      toast('error', 'Reload failed', errorMessage(err));
    } finally {
      setReloading(false);
    }
  };

  const columns: Column<ExportSchema>[] = [
    {
      key: 'vendor',
      header: 'Vendor',
      sortValue: (row) => row.vendor,
      render: (row) => (
        <button type="button" className="text-left" onClick={() => setEditing(row)}>
          <p className="font-medium text-slate-900 hover:text-indigo-600 dark:text-slate-100 dark:hover:text-indigo-400">
            {row.vendor}
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400">{row.product}</p>
        </button>
      ),
    },
    {
      key: 'export_name',
      header: 'Verified export',
      render: (row) => (
        <div>
          <p className="text-sm text-slate-700 dark:text-slate-300">{row.export_name}</p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <Badge tone={CONFIDENCE_TONE[row.confidence]}>{row.confidence}</Badge>
            <span className="text-xs text-slate-400">reviewed {row.reviewed_at}</span>
            {row.docs_url ? (
              <a
                href={row.docs_url}
                target="_blank"
                rel="noreferrer"
                onClick={(event) => event.stopPropagation()}
                className="text-xs text-indigo-600 hover:underline dark:text-indigo-400"
              >
                documentation
              </a>
            ) : null}
          </div>
        </div>
      ),
    },
    {
      key: 'format',
      header: 'Format',
      sortValue: (row) => row.format,
      render: (row) => (
        <span className="font-mono text-xs text-slate-600 dark:text-slate-300">
          {row.format === 'api_only' ? 'api_only' : `${row.format} · "${row.delimiter}"`}
        </span>
      ),
    },
    {
      key: 'columns',
      header: 'Columns',
      sortValue: (row) => row.columns.length,
      render: (row) => {
        const entitlements = row.columns.filter((column) => column.is_entitlement).length;
        const privileged = row.columns.filter((column) => column.is_privileged).length;
        return (
          <span className="text-sm text-slate-600 dark:text-slate-300">
            {row.columns.length} · <span className="text-indigo-600 dark:text-indigo-400">{entitlements} entitlement</span> ·{' '}
            <span className="text-rose-600 dark:text-rose-400">{privileged} privileged</span>
          </span>
        );
      },
    },
    {
      key: 'status',
      header: 'Status',
      render: (row) =>
        row.edited ? (
          <Badge tone="amber">Edited by {row.updated_by}</Badge>
        ) : (
          <Badge tone="slate">As verified</Badge>
        ),
    },
  ];

  if (list.loading && !list.data) return <PageSkeleton />;

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900 dark:text-slate-100">
            <FileCheck className="h-5 w-5 text-indigo-500" /> Verified export schemas
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-500 dark:text-slate-400">
            For every role-catalog vendor: the exact shape of the vendor's own user access export
            (CSV/XLSX download or the API output an operator saves to file). Administrators edit the
            staged copy — column descriptions, which columns are entitlement columns (they load into
            Entitlements) and which of those are privileged. Privileged entitlements are flagged
            through certifications and risk. The source wizard's mapping step starts from these.
          </p>
        </div>
        <Button variant="secondary" loading={reloading} onClick={() => void reload()}>
          <RefreshCw className="mr-2 h-4 w-4" /> Reload verified data
        </Button>
      </div>
      <DataTable
        columns={columns}
        rows={list.data?.items ?? []}
        rowKey={(row) => row.code}
        emptyTitle="No schemas staged"
        emptyDescription="Reload the verified data to stage the shipped schemas."
      />
      {editing ? (
        <SchemaEditor
          schema={editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await list.reload();
          }}
        />
      ) : null}
    </div>
  );
}

function SchemaEditor({
  schema,
  onClose,
  onSaved,
}: {
  schema: ExportSchema;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const { toast } = useToast();
  const [columns, setColumns] = useState<ExportSchemaColumn[]>(
    schema.columns.map((column) => ({ ...column })),
  );
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);

  const update = (index: number, patch: Partial<ExportSchemaColumn>) =>
    setColumns((current) => current.map((column, i) => (i === index ? { ...column, ...patch } : column)));

  const save = async () => {
    setSaving(true);
    try {
      await sourcesApi.updateExportSchema(schema.code, columns);
      toast('success', `Saved edits to ${schema.vendor}`);
      await onSaved();
    } catch (err) {
      toast('error', 'Save failed', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const reset = async () => {
    setResetting(true);
    try {
      const restored = await sourcesApi.resetExportSchema(schema.code);
      setColumns(restored.columns.map((column) => ({ ...column })));
      toast('success', `${schema.vendor} restored to the verified copy`);
      await onSaved();
    } catch (err) {
      toast('error', 'Reset failed', errorMessage(err));
    } finally {
      setResetting(false);
    }
  };

  return (
    <Modal
      open
      title={`${schema.vendor} · export schema`}
      description={`${schema.export_name}${schema.docs_url ? ' — see the vendor documentation for how the export is produced.' : ''}`}
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Button variant="ghost" loading={resetting} onClick={() => void reset()} disabled={!schema.edited}>
            Reset to verified
          </Button>
          <div className="flex-1" />
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={saving} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-2">
        <p className="text-xs text-slate-500 dark:text-slate-400">
          A privileged column must be an entitlement column: entitlement columns load their values
          into Entitlements; privileged flags those values as privileged access.
        </p>
        {columns.map((column, index) => (
          <div
            key={column.name}
            data-testid={`schema-column-${column.name}`}
            className="flex flex-col gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800 sm:flex-row sm:items-center"
          >
            <div className="min-w-0 flex-1">
              <Input
                value={column.description}
                onChange={(event) => update(index, { description: event.target.value })}
                placeholder={`Describe what ${column.name} holds`}
                aria-label={`Description for ${column.name}`}
              />
              <p className="mt-1 flex items-center gap-2 font-mono text-xs text-slate-500 dark:text-slate-400">
                {column.name}
                {column.attribute ? (
                  <Badge tone="indigo">maps to {column.attribute}</Badge>
                ) : null}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-4">
              <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                <Toggle
                  checked={column.is_entitlement}
                  onChange={(checked) => {
                    if (!checked) update(index, { is_entitlement: false, is_privileged: false });
                    else update(index, { is_entitlement: true });
                  }}
                  label={`Entitlement column ${column.name}`}
                />
                Entitlement
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                <Toggle
                  checked={column.is_privileged}
                  disabled={!column.is_entitlement}
                  onChange={(checked) => update(index, { is_privileged: checked, is_entitlement: true })}
                  label={`Privileged column ${column.name}`}
                />
                Privileged
              </label>
            </div>
          </div>
        ))}
      </div>
    </Modal>
  );
}
