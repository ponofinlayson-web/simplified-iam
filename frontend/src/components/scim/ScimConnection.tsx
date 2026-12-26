import { useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import type { WebApiAuth } from '../../api/types';
import { Badge, Field, Input, Select, Toggle } from '../ui';

export type ScimAuthType = 'bearer' | 'basic' | 'oauth2_client_credentials';
export type ScimMembershipMode = 'user_groups' | 'group_members';

export interface ScimState {
  baseUrl: string;
  authType: ScimAuthType;
  username: string;
  token: string;
  password: string;
  tokenUrl: string;
  clientId: string;
  clientSecret: string;
  scope: string;
  pageSize: string;
  userFilter: string;
  membershipMode: ScimMembershipMode;
  entitlementPrefix: string;
  includeInactive: boolean;
}

export const initialScimState: ScimState = {
  baseUrl: '',
  authType: 'bearer',
  username: '',
  token: '',
  password: '',
  tokenUrl: '',
  clientId: '',
  clientSecret: '',
  scope: '',
  pageSize: '100',
  userFilter: '',
  membershipMode: 'user_groups',
  entitlementPrefix: 'scim:group:',
  includeInactive: true,
};

export const SCIM_AUTH_TYPES: { value: ScimAuthType; label: string }[] = [
  { value: 'bearer', label: 'Bearer token' },
  { value: 'basic', label: 'Basic (user + password)' },
  { value: 'oauth2_client_credentials', label: 'OAuth2 client credentials' },
];

export const SCIM_MEMBERSHIP_MODES: { value: ScimMembershipMode; label: string; hint: string }[] = [
  { value: 'user_groups', label: "User's groups[] attribute", hint: 'Memberships come from each user resource' },
  { value: 'group_members', label: 'Group members', hint: 'Memberships are resolved from GET /Groups members' },
];

/** The connector_config the backend expects (the secret travels separately, write-only). */
export function buildScimConfig(state: ScimState): Record<string, unknown> {
  const auth: WebApiAuth = { type: state.authType };
  if (state.authType === 'basic') auth.username = state.username.trim();
  if (state.authType === 'oauth2_client_credentials') {
    auth.token_url = state.tokenUrl.trim();
    auth.client_id = state.clientId.trim();
    if (state.scope.trim()) auth.scope = state.scope.trim();
  }
  return {
    base_url: state.baseUrl.trim().replace(/\/+$/, ''),
    auth,
    page_size: Number(state.pageSize) || 100,
    ...(state.userFilter.trim() ? { user_filter: state.userFilter.trim() } : {}),
    group_membership: state.membershipMode,
    entitlement_prefix: state.entitlementPrefix.trim() || 'scim:group:',
    include_inactive: state.includeInactive,
  };
}

/** The write-only secret for the chosen auth type, sent in `connector_secret`. */
export function scimSecret(state: ScimState): string | undefined {
  switch (state.authType) {
    case 'bearer':
      return state.token || undefined;
    case 'basic':
      return state.password || undefined;
    case 'oauth2_client_credentials':
      return state.clientSecret || undefined;
    default:
      return undefined;
  }
}

export function validateScimConnection(state: ScimState): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!state.baseUrl.trim()) errors.baseUrl = 'Base URL is required';
  else if (!/^https?:\/\//i.test(state.baseUrl.trim())) errors.baseUrl = 'Base URL must start with http:// or https://';
  if (state.authType === 'basic') {
    if (!state.username.trim()) errors.username = 'Username is required';
    if (!state.password) errors.password = 'Password is required';
  } else if (state.authType === 'bearer') {
    if (!state.token) errors.token = 'Bearer token is required';
  } else if (state.authType === 'oauth2_client_credentials') {
    if (!state.tokenUrl.trim()) errors.tokenUrl = 'Token URL is required';
    else if (!/^https?:\/\//i.test(state.tokenUrl.trim())) errors.tokenUrl = 'Token URL must start with http:// or https://';
    if (!state.clientId.trim()) errors.clientId = 'Client ID is required';
    if (!state.clientSecret) errors.clientSecret = 'Client secret is required';
  }
  const pageSize = Number(state.pageSize);
  if (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > 1000) {
    errors.pageSize = 'Page size must be between 1 and 1000';
  }
  if (state.membershipMode === 'group_members' && state.userFilter.trim()) {
    errors.userFilter = 'A user filter cannot be combined with group members (membership would be incomplete)';
  }
  return errors;
}

function SecretInput({
  value,
  onChange,
  showLabel,
  hideLabel,
}: {
  value: string;
  onChange: (value: string) => void;
  showLabel: string;
  hideLabel: string;
}) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative">
      <Input
        type={show ? 'text' : 'password'}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        autoComplete="new-password"
        className="pr-10"
      />
      <button
        type="button"
        onClick={() => setShow((current) => !current)}
        className="absolute inset-y-0 right-2 flex items-center px-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
        aria-label={show ? hideLabel : showLabel}
      >
        {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  );
}

export function ScimConnectionFields({
  state,
  errors,
  onChange,
}: {
  state: ScimState;
  errors: Record<string, string>;
  onChange: (patch: Partial<ScimState>) => void;
}) {
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field
          label="SCIM base URL"
          hint="Service root; /Users and /Groups are appended"
          error={errors.baseUrl}
          className="sm:col-span-2"
        >
          <Input
            value={state.baseUrl}
            onChange={(event) => onChange({ baseUrl: event.target.value })}
            placeholder="https://apps.example.com/scim/v2"
            autoComplete="off"
          />
        </Field>
        <Field label="Authentication">
          <Select value={state.authType} onChange={(event) => onChange({ authType: event.target.value as ScimAuthType })}>
            {SCIM_AUTH_TYPES.map((type) => (
              <option key={type.value} value={type.value}>
                {type.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Page size" hint="count per request (1–1000); the server may cap it" error={errors.pageSize}>
          <Input type="number" min={1} max={1000} value={state.pageSize} onChange={(event) => onChange({ pageSize: event.target.value })} />
        </Field>

        {state.authType === 'bearer' ? (
          <Field label="Bearer token" hint="Write-only. Stored encrypted; never shown again." error={errors.token} className="sm:col-span-2">
            <SecretInput value={state.token} onChange={(token) => onChange({ token })} showLabel="Show bearer token" hideLabel="Hide bearer token" />
          </Field>
        ) : null}
        {state.authType === 'basic' ? (
          <>
            <Field label="Username" error={errors.username}>
              <Input value={state.username} onChange={(event) => onChange({ username: event.target.value })} autoComplete="off" />
            </Field>
            <Field label="Password" hint="Write-only. Stored encrypted; never shown again." error={errors.password}>
              <SecretInput value={state.password} onChange={(password) => onChange({ password })} showLabel="Show password" hideLabel="Hide password" />
            </Field>
          </>
        ) : null}
        {state.authType === 'oauth2_client_credentials' ? (
          <>
            <Field label="Token URL" error={errors.tokenUrl}>
              <Input value={state.tokenUrl} onChange={(event) => onChange({ tokenUrl: event.target.value })} placeholder="https://login.example.com/oauth2/token" autoComplete="off" />
            </Field>
            <Field label="Client ID" error={errors.clientId}>
              <Input value={state.clientId} onChange={(event) => onChange({ clientId: event.target.value })} autoComplete="off" />
            </Field>
            <Field label="Scope" hint="Optional; some providers require a SCIM scope">
              <Input value={state.scope} onChange={(event) => onChange({ scope: event.target.value })} placeholder="scim" autoComplete="off" />
            </Field>
            <Field label="Client secret" hint="Write-only. Stored encrypted; never shown again." error={errors.clientSecret}>
              <SecretInput value={state.clientSecret} onChange={(clientSecret) => onChange({ clientSecret })} showLabel="Show client secret" hideLabel="Hide client secret" />
            </Field>
          </>
        ) : null}
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Group membership</p>
        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
          How account → group memberships are established. Groups always become <span className="font-mono">scim:group:</span> entitlements.
        </p>
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          {SCIM_MEMBERSHIP_MODES.map((mode) => {
            const selected = state.membershipMode === mode.value;
            return (
              <button
                key={mode.value}
                type="button"
                role="radio"
                aria-checked={selected}
                onClick={() => onChange({ membershipMode: mode.value })}
                className={`rounded-lg border p-3 text-left transition-colors ${
                  selected
                    ? 'border-indigo-500 bg-indigo-50 ring-2 ring-indigo-500/20 dark:border-indigo-400 dark:bg-indigo-500/10'
                    : 'border-slate-200 hover:border-slate-300 dark:border-slate-800 dark:hover:border-slate-700'
                }`}
              >
                <p className="text-sm font-medium text-slate-900 dark:text-slate-100">{mode.label}</p>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{mode.hint}</p>
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="User filter" hint='Optional SCIM filter, e.g. userType eq "Employee"' error={errors.userFilter}>
          <Input value={state.userFilter} onChange={(event) => onChange({ userFilter: event.target.value })} placeholder='userType eq "Employee"' autoComplete="off" />
        </Field>
        <Field label="Entitlement prefix" hint="Prepended to each group display name">
          <Input value={state.entitlementPrefix} onChange={(event) => onChange({ entitlementPrefix: event.target.value })} />
        </Field>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Include inactive users</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Users with <span className="font-mono text-[11px]">active=false</span> are aggregated with the inactive flag. Turn off to skip them entirely.
            </p>
          </div>
          <Toggle checked={state.includeInactive} onChange={(value) => onChange({ includeInactive: value })} label="Include inactive users" />
        </div>
      </div>

      <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-900 dark:text-slate-400">
        <p className="font-medium text-slate-700 dark:text-slate-300">What the sync reads</p>
        <p className="mt-1">
          <span className="font-mono">GET /Users</span> with <span className="font-mono">startIndex</span> / <span className="font-mono">count</span> paging and{' '}
          <span className="font-mono">GET /Groups</span>. Enterprise extension attributes (department, employee number, manager) are kept on the account.
          Read-only: nothing is ever written back to the identity provider.
        </p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          <Badge>RFC 7644</Badge>
          <Badge>read-only</Badge>
          <Badge>write-only secret</Badge>
        </div>
      </div>
    </div>
  );
}

export function scimStateFromConfig(config: Record<string, unknown>): ScimState {
  const auth = (config.auth ?? {}) as Partial<WebApiAuth>;
  return {
    ...initialScimState,
    baseUrl: typeof config.base_url === 'string' ? config.base_url : '',
    authType: (auth.type as ScimAuthType) ?? 'bearer',
    username: auth.username ?? '',
    tokenUrl: auth.token_url ?? '',
    clientId: auth.client_id ?? '',
    scope: auth.scope ?? '',
    pageSize: config.page_size != null ? String(config.page_size) : '100',
    userFilter: typeof config.user_filter === 'string' ? config.user_filter : '',
    membershipMode: config.group_membership === 'group_members' ? 'group_members' : 'user_groups',
    entitlementPrefix: typeof config.entitlement_prefix === 'string' ? config.entitlement_prefix : 'scim:group:',
    includeInactive: config.include_inactive !== false,
  };
}
