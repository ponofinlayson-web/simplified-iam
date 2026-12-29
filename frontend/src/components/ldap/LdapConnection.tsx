import { useRef } from 'react';
import { AlertTriangle, Lock, Upload } from 'lucide-react';
import type { LdapConfig, LdapEncryption } from '../../api/types';
import { Field, Input, Select, Textarea, Toggle } from '../../components/ui';

/**
 * Connection step for an LDAP / Active Directory source.
 *
 * The encryption choice is load-bearing: `ldaps://` and `use_tls` mean the same thing to the
 * backend, and StartTLS is mutually exclusive with both. Keeping a single select as the source
 * of truth (and deriving the URL from it) means the wizard and the API validator always agree.
 */

export const AD_DEFAULT_FILTER = '(&(objectClass=person)(objectCategory=person))';
export const OPENLDAP_DEFAULT_FILTER = '(objectClass=person)';

const ACCOUNT_ATTRS = ['sAMAccountName', 'uid', 'userPrincipalName', 'mail', 'cn'];
const SCOPES: { value: 'subtree' | 'one' | 'base'; label: string }[] = [
  { value: 'subtree', label: 'Subtree' },
  { value: 'one', label: 'One level' },
  { value: 'base', label: 'Base object' },
];

export interface LdapConnectionState {
  encryption: LdapEncryption;
  host: string;
  port: string;
  bindDn: string;
  bindPassword: string;
  baseDn: string;
  scope: 'subtree' | 'one' | 'base';
  filter: string;
  isAd: boolean;
  accountAttr: string;
  entitlementsAttr: string;
  groupBaseDn: string;
  groupFilter: string;
  groupMemberAttr: string;
  ignoreBindAccount: boolean;
  tlsCaPem: string;
  tlsVerify: boolean;
  pageSize: string;
  deltaEnabled: boolean;
}

export const initialLdapState: LdapConnectionState = {
  encryption: 'none',
  host: '',
  port: '389',
  bindDn: '',
  bindPassword: '',
  baseDn: '',
  scope: 'subtree',
  filter: AD_DEFAULT_FILTER,
  isAd: true,
  accountAttr: 'sAMAccountName',
  entitlementsAttr: 'memberOf',
  groupBaseDn: '',
  groupFilter: '(objectClass=group)',
  groupMemberAttr: 'member',
  ignoreBindAccount: true,
  tlsCaPem: '',
  tlsVerify: true,
  pageSize: '1000',
  deltaEnabled: false,
};

export const DEFAULT_PORT: Record<LdapEncryption, string> = { none: '389', start_tls: '389', ldaps: '636' };

/** Build the backend `connector_config` for an LDAP source (secret is sent separately). */
export function buildLdapConfig(state: LdapConnectionState): LdapConfig {
  const config: LdapConfig = {
    url: `${state.encryption === 'ldaps' ? 'ldaps' : 'ldap'}://${state.host.trim()}:${state.port.trim() || DEFAULT_PORT[state.encryption]}`,
    bind_dn: state.bindDn.trim(),
    base_dn: state.baseDn.trim(),
    scope: state.scope,
    filter: state.filter.trim(),
    page_size: Number(state.pageSize) || 1000,
    account_attr: state.accountAttr,
    entitlements_attr: state.entitlementsAttr,
    group_member_attr: state.groupMemberAttr,
    ignore_bind_account: state.ignoreBindAccount,
    tls_verify: state.tlsVerify,
    delta_enabled: state.deltaEnabled,
  };
  if (state.encryption === 'start_tls') config.start_tls = true;
  if (state.groupBaseDn.trim()) config.group_base_dn = state.groupBaseDn.trim();
  if (state.groupFilter.trim()) config.group_filter = state.groupFilter.trim();
  if (state.tlsCaPem.trim()) config.tls_ca_pem = state.tlsCaPem.trim();
  return config;
}

/** Derive the form state from a stored connector config (used by the detail view). */
export function ldapStateFromConfig(config: Record<string, unknown>): LdapConnectionState {
  const url = typeof config.url === 'string' ? config.url : '';
  const match = url.match(/^(ldaps?):\/\/([^:/]+)(?::(\d+))?/);
  const encryption: LdapEncryption = match?.[1] === 'ldaps' ? 'ldaps' : config.start_tls ? 'start_tls' : 'none';
  const str = (key: string, fallback: string) => (typeof config[key] === 'string' ? (config[key] as string) : fallback);
  return {
    encryption,
    host: match?.[2] ?? str('host', ''),
    port: match?.[3] ?? str('port', DEFAULT_PORT[encryption]),
    bindDn: str('bind_dn', ''),
    bindPassword: '',
    baseDn: str('base_dn', ''),
    scope: config.scope === 'one' || config.scope === 'base' ? config.scope : 'subtree',
    filter: str('filter', OPENLDAP_DEFAULT_FILTER),
    isAd: str('filter', '').includes('objectCategory'),
    accountAttr: str('account_attr', 'sAMAccountName'),
    entitlementsAttr: str('entitlements_attr', 'memberOf'),
    groupBaseDn: str('group_base_dn', ''),
    groupFilter: str('group_filter', '(objectClass=group)'),
    groupMemberAttr: str('group_member_attr', 'member'),
    ignoreBindAccount: config.ignore_bind_account !== false,
    tlsCaPem: str('tls_ca_pem', ''),
    tlsVerify: config.tls_verify !== false,
    pageSize: String(config.page_size ?? 1000),
    deltaEnabled: config.delta_enabled === true,
  };
}

export function LdapEncryptionBadge({ encryption, className }: { encryption: LdapEncryption; className?: string }) {
  if (encryption === 'ldaps') {
    return (
      <span className={`inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300 ${className ?? ''}`}>
        <Lock className="h-3 w-3" /> LDAPS
      </span>
    );
  }
  if (encryption === 'start_tls') {
    return (
      <span className={`inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300 ${className ?? ''}`}>
        <Lock className="h-3 w-3" /> StartTLS
      </span>
    );
  }
  return (
    <span className={`inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-500/10 dark:text-amber-300 ${className ?? ''}`}>
      <AlertTriangle className="h-3 w-3" /> Plain
    </span>
  );
}

export function LdapConnectionFields({
  state,
  onChange,
  errors,
}: {
  state: LdapConnectionState;
  onChange: (patch: Partial<LdapConnectionState>) => void;
  errors: Record<string, string>;
}) {
  const fileInput = useRef<HTMLInputElement>(null);

  const readCertificate = async (file: File) => {
    onChange({ tlsCaPem: (await file.text()).trim() });
  };

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div>
          <Field label="Encryption" hint={state.encryption === 'none' ? 'Blocked in production' : 'TLS before any password is sent'}>
            <Select
              value={state.encryption}
              data-testid="ldap-encryption"
              onChange={(event) => {
                const encryption = event.target.value as LdapEncryption;
                const defaults = DEFAULT_PORT[encryption];
                onChange({ encryption, port: state.port === DEFAULT_PORT[state.encryption] ? defaults : state.port });
              }}
            >
              <option value="none">None (plain)</option>
              <option value="start_tls">StartTLS</option>
              <option value="ldaps">LDAPS</option>
            </Select>
          </Field>
          {errors.encryption ? (
            <p className="mt-1 text-xs text-rose-600 dark:text-rose-400" role="alert">
              {errors.encryption}
            </p>
          ) : null}
        </div>
        <Field label="Directory host">
          <Input
            value={state.host}
            onChange={(event) => onChange({ host: event.target.value })}
            placeholder={state.encryption === 'ldaps' ? 'dc01.corp.example' : 'directory'}
          />
          {errors.host ? <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.host}</p> : null}
        </Field>
        <Field label="Port">
          <Input type="number" min={1} max={65535} value={state.port} onChange={(event) => onChange({ port: event.target.value })} />
        </Field>
      </div>

      {state.encryption !== 'none' ? (
        <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-medium text-slate-900 dark:text-slate-100">CA certificate (PEM)</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">Leave empty to use the system trust store. Active Directory usually needs an internal CA.</p>
            </div>
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-sm font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
              onClick={() => fileInput.current?.click()}
            >
              <Upload className="h-4 w-4" /> Choose file
            </button>
            <input
              ref={fileInput}
              type="file"
              accept=".pem,.crt,.cer,.ca"
              className="hidden"
              data-testid="ldap-ca-file"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void readCertificate(file);
                event.target.value = '';
              }}
            />
          </div>
          <Textarea
            className="mt-3 font-mono text-xs"
            rows={4}
            value={state.tlsCaPem}
            onChange={(event) => onChange({ tlsCaPem: event.target.value })}
            placeholder="-----BEGIN CERTIFICATE-----"
            data-testid="ldap-ca-pem"
          />
          <label className="mt-3 flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
            <Toggle checked={state.tlsVerify} onChange={(checked) => onChange({ tlsVerify: checked })} label="Verify certificate" />
            Verify certificate and hostname
          </label>
          {!state.tlsVerify ? (
            <p className="mt-2 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200" role="alert">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              TLS certificate verification is disabled. Anyone on the network path can capture the bind password. Demo only.
            </p>
          ) : null}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Service account DN" hint="Read-only account used for the bind and the search">
          <Input
            value={state.bindDn}
            onChange={(event) => onChange({ bindDn: event.target.value })}
            placeholder="cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com"
            data-testid="ldap-bind-dn"
          />
          {errors.bindDn ? <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.bindDn}</p> : null}
        </Field>
        <Field label="Bind password" hint="Write-only; never shown again">
          <Input
            type="password"
            autoComplete="new-password"
            value={state.bindPassword}
            onChange={(event) => onChange({ bindPassword: event.target.value })}
            placeholder="••••••••"
            data-testid="ldap-bind-password"
          />
          {errors.bindPassword ? <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.bindPassword}</p> : null}
        </Field>
        <Field label="Base DN" hint="Search starts here">
          <Input
            value={state.baseDn}
            onChange={(event) => onChange({ baseDn: event.target.value })}
            placeholder="dc=corp,dc=example,dc=com"
            data-testid="ldap-base-dn"
          />
          {errors.baseDn ? <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.baseDn}</p> : null}
        </Field>
        <Field label="Scope">
          <Select value={state.scope} onChange={(event) => onChange({ scope: event.target.value as LdapConnectionState['scope'] })}>
            {SCOPES.map((scope) => (
              <option key={scope.value} value={scope.value}>{scope.label}</option>
            ))}
          </Select>
        </Field>
        <Field label="Directory flavour" hint="objectCategory only exists on Active Directory">
          <Select
            value={state.isAd ? 'ad' : 'openldap'}
            data-testid="ldap-flavour"
            onChange={(event) => {
              const isAd = event.target.value === 'ad';
              onChange({ isAd, filter: isAd ? AD_DEFAULT_FILTER : OPENLDAP_DEFAULT_FILTER });
            }}
          >
            <option value="ad">Active Directory</option>
            <option value="openldap">OpenLDAP / other</option>
          </Select>
        </Field>
        <Field label="Page size">
          <Input type="number" min={1} max={10000} value={state.pageSize} onChange={(event) => onChange({ pageSize: event.target.value })} />
        </Field>
      </div>

      <Field label="Search filter">
        <Input value={state.filter} onChange={(event) => onChange({ filter: event.target.value })} className="font-mono text-sm" />
        {errors.filter ? <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.filter}</p> : null}
      </Field>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Delta aggregation</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Re-syncs filter on <code className="font-mono text-[11px]">modifyTimestamp</code> (or <code className="font-mono text-[11px]">uSNChanged</code> on Active Directory) so only changed entries are fetched.
            </p>
          </div>
          <Toggle checked={state.deltaEnabled} onChange={(value) => onChange({ deltaEnabled: value })} label="Delta aggregation" />
        </div>
      </div>
    </div>
  );
}

/** Accounts & entitlements step: which attributes become accounts, groups and entitlements. */
export function LdapSchemaFields({
  state,
  onChange,
}: {
  state: LdapConnectionState;
  onChange: (patch: Partial<LdapConnectionState>) => void;
}) {
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Account attribute" hint="Which LDAP attribute holds the login name">
          <Input
            list="ldap-account-attrs"
            value={state.accountAttr}
            onChange={(event) => onChange({ accountAttr: event.target.value })}
          />
          <datalist id="ldap-account-attrs">
            {ACCOUNT_ATTRS.map((attr) => (
              <option key={attr} value={attr} />
            ))}
          </datalist>
        </Field>
        <Field label="Entitlement attribute" hint="Group memberships on the user entry">
          <Input value={state.entitlementsAttr} onChange={(event) => onChange({ entitlementsAttr: event.target.value })} />
        </Field>
        <Field label="Group base DN" hint="Optional: also read the group catalog directly">
          <Input value={state.groupBaseDn} onChange={(event) => onChange({ groupBaseDn: event.target.value })} placeholder="ou=groups,dc=corp,dc=example,dc=com" />
        </Field>
        <Field label="Group filter">
          <Input value={state.groupFilter} onChange={(event) => onChange({ groupFilter: event.target.value })} className="font-mono text-sm" />
        </Field>
        <Field label="Group member attribute">
          <Input value={state.groupMemberAttr} onChange={(event) => onChange({ groupMemberAttr: event.target.value })} />
        </Field>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 text-sm text-slate-600 dark:border-slate-800 dark:text-slate-300">
        <p className="font-medium text-slate-900 dark:text-slate-100">What gets aggregated</p>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          <li>
            Every entry matching the filter under <span className="font-mono text-xs">{state.baseDn || 'the base DN'}</span> becomes an account.
          </li>
          <li>
            Each <span className="font-mono text-xs">{state.entitlementsAttr}</span> value becomes an entitlement, named after its CN.
          </li>
          {state.groupBaseDn ? (
            <li>
              Groups under <span className="font-mono text-xs">{state.groupBaseDn}</span> are listed even when they have no members.
            </li>
          ) : (
            <li>Only groups with at least one member are listed (set a group base DN to include empty groups).</li>
          )}
        </ul>
      </div>

      <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
        <Toggle
          checked={state.ignoreBindAccount}
          onChange={(checked) => onChange({ ignoreBindAccount: checked })}
          label="Exclude the service account"
        />
        Exclude the service account from aggregation
      </label>
    </div>
  );
}
