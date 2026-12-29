import { useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { Badge, Field, Input, Toggle } from '../ui';

export type EntraState = {
  tenantId: string;
  clientId: string;
  clientSecret: string;
  domain: string;
  graphBase: string;
  authority: string;
  pageSize: string;
  includeGroups: boolean;
  includeAppRoles: boolean;
  deltaEnabled: boolean;
  groupTypes: string[];
};

export const initialEntraState: EntraState = {
  tenantId: '',
  clientId: '',
  clientSecret: '',
  domain: '',
  graphBase: 'https://graph.microsoft.com/v1.0',
  authority: '',
  pageSize: '100',
  includeGroups: true,
  includeAppRoles: true,
  deltaEnabled: true,
  groupTypes: [],
};

export const ENTRA_GROUP_TYPES = ['Security', 'Microsoft365', 'Unified', 'DynamicMembership', 'MailEnabledSecurity'];

/** Build the connector_config the backend expects (the secret is sent separately). */
export function buildEntraConfig(state: EntraState): Record<string, unknown> {
  return {
    tenant_id: state.tenantId.trim(),
    client_id: state.clientId.trim(),
    domain: state.domain.trim() || null,
    graph_base: state.graphBase.trim() || 'https://graph.microsoft.com/v1.0',
    authority: state.authority.trim() || null,
    page_size: state.pageSize ? Number(state.pageSize) : 100,
    include_groups: state.includeGroups,
    include_app_roles: state.includeAppRoles,
    delta_enabled: state.deltaEnabled,
    group_types: state.groupTypes,
  };
}

export function EntraConnectionFields({
  state,
  errors,
  onChange,
}: {
  state: EntraState;
  errors: Record<string, string>;
  onChange: (patch: Partial<EntraState>) => void;
}) {
  const [showSecret, setShowSecret] = useState(false);
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Tenant ID" hint="Directory (tenant) ID of the Microsoft Entra tenant" error={errors.tenantId}>
          <Input
            value={state.tenantId}
            onChange={(event) => onChange({ tenantId: event.target.value })}
            placeholder="00000000-0000-0000-0000-000000000000"
            autoComplete="off"
          />
        </Field>
        <Field label="Application (client) ID" error={errors.clientId}>
          <Input
            value={state.clientId}
            onChange={(event) => onChange({ clientId: event.target.value })}
            placeholder="00000000-0000-0000-0000-000000000000"
            autoComplete="off"
          />
        </Field>
        <Field
          label="Client secret"
          hint="Write-only. Stored encrypted; never shown again."
          error={errors.clientSecret}
          className="sm:col-span-2"
        >
          <div className="relative">
            <Input
              type={showSecret ? 'text' : 'password'}
              value={state.clientSecret}
              onChange={(event) => onChange({ clientSecret: event.target.value })}
              placeholder="Value of the app registration secret"
              autoComplete="new-password"
            />
            <button
              type="button"
              onClick={() => setShowSecret((current) => !current)}
              className="absolute inset-y-0 right-2 flex items-center px-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
              aria-label={showSecret ? 'Hide client secret' : 'Show client secret'}
            >
              {showSecret ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </Field>
        <Field label="Verified domain" hint="Optional, e.g. contoso.onmicrosoft.com">
          <Input value={state.domain} onChange={(event) => onChange({ domain: event.target.value })} placeholder="contoso.onmicrosoft.com" />
        </Field>
        <Field label="Graph base URL" hint="Override for a mock tenant or national cloud">
          <Input
            value={state.graphBase}
            onChange={(event) => onChange({ graphBase: event.target.value })}
            placeholder="https://graph.microsoft.com/v1.0"
          />
        </Field>
        <Field label="Authority URL" hint="Optional; defaults to login.microsoftonline.com/{tenant}/v2.0">
          <Input
            value={state.authority}
            onChange={(event) => onChange({ authority: event.target.value })}
            placeholder="https://login.microsoftonline.com/{tenant}/v2.0"
          />
        </Field>
        <Field label="Page size" hint="Graph $top (1–999)">
          <Input
            type="number"
            min={1}
            max={999}
            value={state.pageSize}
            onChange={(event) => onChange({ pageSize: event.target.value })}
          />
        </Field>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Sync groups</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Reads security, Microsoft 365 and unified groups plus their members.
            </p>
          </div>
          <Toggle checked={state.includeGroups} onChange={(value) => onChange({ includeGroups: value })} label="Sync groups" />
        </div>
        {state.includeGroups ? (
          <div className="mt-4">
            <p className="label">Group types</p>
            <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">None selected means every group type.</p>
            <div className="flex flex-wrap gap-2">
              {ENTRA_GROUP_TYPES.map((groupType) => {
                const selected = state.groupTypes.includes(groupType);
                return (
                  <button
                    key={groupType}
                    type="button"
                    onClick={() =>
                      onChange({
                        groupTypes: selected
                          ? state.groupTypes.filter((item) => item !== groupType)
                          : [...state.groupTypes, groupType],
                      })
                    }
                    className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                      selected
                        ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:border-indigo-400 dark:bg-indigo-500/10 dark:text-indigo-300'
                        : 'border-slate-300 text-slate-600 hover:border-slate-400 dark:border-slate-700 dark:text-slate-400'
                    }`}
                  >
                    {groupType}
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Sync app roles</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Reads <code className="font-mono text-[11px]">appRoleAssignments</code> per user and resolves them to application role names.
            </p>
          </div>
          <Toggle checked={state.includeAppRoles} onChange={(value) => onChange({ includeAppRoles: value })} label="Sync app roles" />
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Delta aggregation</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Re-syncs fetch only changed, added and removed objects via the Graph <code className="font-mono text-[11px]">/delta</code> endpoints instead of a full snapshot.
            </p>
          </div>
          <Toggle checked={state.deltaEnabled} onChange={(value) => onChange({ deltaEnabled: value })} label="Delta aggregation" />
        </div>
      </div>

      <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-900 dark:text-slate-400">
        <p className="font-medium text-slate-700 dark:text-slate-300">Required application permissions</p>
        <p className="mt-1">
          Grant <span className="font-medium">User.Read.All</span>, <span className="font-medium">Group.Read.All</span> and{' '}
          <span className="font-medium">Directory.Read.All</span> (application) with admin consent.
        </p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          <Badge>client credentials</Badge>
          <Badge>write-only secret</Badge>
        </div>
      </div>
    </div>
  );
}

export function EntraBadge({ source }: { source: { connector_config?: unknown } }) {
  const config = (source.connector_config ?? {}) as Record<string, unknown>;
  const tenant = typeof config.tenant_id === 'string' ? config.tenant_id : null;
  const domain = typeof config.domain === 'string' ? config.domain : null;
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
      <span className="h-1.5 w-1.5 rounded-full bg-sky-500" />
      {domain || tenant || 'Entra ID'}
    </span>
  );
}
