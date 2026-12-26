import { useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import type { WebApiAuth, WebApiConfig } from '../../api/types';
import { Button, Field, Input, Select, Textarea } from '../../components/ui';

/**
 * Connection step for a generic Web API source.
 *
 * The shape mirrors `WebApiConfig` on the backend exactly; nothing is transformed on
 * submit. Secrets stay in component state and are only sent in the create/validate
 * payload — the API never returns them, so there is nothing to prefill on edit.
 */

export const WEB_API_AUTH_TYPES = [
  { value: 'none', label: 'None (public API)' },
  { value: 'basic', label: 'Basic (username + password)' },
  { value: 'bearer', label: 'Bearer token' },
  { value: 'api_key', label: 'API key header' },
  { value: 'oauth2_client_credentials', label: 'OAuth2 client credentials' },
] as const;

export const WEB_API_PAGINATION_TYPES = [
  { value: 'none', label: 'None (single page)' },
  { value: 'limit_offset', label: 'Limit + offset' },
  { value: 'cursor', label: 'Cursor' },
  { value: 'next_link', label: 'Next link' },
  { value: 'odata_next_link', label: 'OData next link' },
] as const;

export interface WebApiConnectionState {
  baseUrl: string;
  authType: WebApiAuth['type'];
  username: string;
  password: string;
  token: string;
  apiKeyHeader: string;
  apiKey: string;
  tokenUrl: string;
  clientId: string;
  clientSecret: string;
  scope: string;
  headersText: string;
  accountsEndpoint: string;
  accountsMethod: 'GET' | 'POST';
  requestBodyText: string;
  paginationType: 'none' | 'limit_offset' | 'cursor' | 'next_link' | 'odata_next_link';
  pageSize: string;
  limitParam: string;
  offsetParam: string;
  offsetUnit: 'records' | 'pages';
  offsetStart: string;
  cursorParam: string;
  cursorPath: string;
  nextLinkPath: string;
  timeoutSeconds: string;
  maxPages: string;
  recordPath: string;
  fieldMap: Record<string, string>;
  entitlementsMode: 'account_field' | 'endpoint';
  entitlementsField: string;
  entitlementsSeparator: string;
  entitlementsEndpoint: string;
  entitlementsRecordPath: string;
  entitlementsNameField: string;
  entitlementsDescriptionField: string;
  entitlementsTypeField: string;
  entitlementsType: string;
}

export const initialWebApiState: WebApiConnectionState = {
  baseUrl: '',
  authType: 'none',
  username: '',
  password: '',
  token: '',
  apiKeyHeader: 'X-API-Key',
  apiKey: '',
  tokenUrl: '',
  clientId: '',
  clientSecret: '',
  scope: '',
  headersText: '',
  accountsEndpoint: '/api/users',
  accountsMethod: 'GET',
  requestBodyText: '',
  paginationType: 'none',
  pageSize: '100',
  limitParam: 'limit',
  offsetParam: 'offset',
  offsetUnit: 'records',
  offsetStart: '0',
  cursorParam: 'cursor',
  cursorPath: 'meta.next_cursor',
  nextLinkPath: 'meta.next',
  timeoutSeconds: '30',
  maxPages: '100',
  recordPath: '',
  fieldMap: {},
  entitlementsMode: 'account_field',
  entitlementsField: 'roles',
  entitlementsSeparator: '|',
  entitlementsEndpoint: '',
  entitlementsRecordPath: '',
  entitlementsNameField: 'name',
  entitlementsDescriptionField: 'description',
  entitlementsTypeField: 'type',
  entitlementsType: 'role',
};

export interface WebApiHeader {
  name: string;
  value: string;
}

/** Parse the one-per-line `Name: value` header editor. */
export function parseHeaders(text: string): WebApiHeader[] | { error: string } {
  const headers: WebApiHeader[] = [];
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const index = line.indexOf(':');
    if (index <= 0) return { error: `Header "${line}" must be written as "Name: value"` };
    const name = line.slice(0, index).trim();
    const value = line.slice(index + 1).trim();
    if (!name) return { error: 'A header name cannot be empty' };
    headers.push({ name, value });
  }
  return headers;
}

export function headersToText(headers: Record<string, string> | undefined): string {
  return Object.entries(headers ?? {})
    .map(([name, value]) => `${name}: ${value}`)
    .join('\n');
}

/** Build the backend `connector_config` for a Web API source (secret is sent separately). */
export function buildWebApiConfig(state: WebApiConnectionState): WebApiConfig {
  const headers = parseHeaders(state.headersText);
  const headerMap: Record<string, string> = {};
  if (Array.isArray(headers)) {
    for (const header of headers) headerMap[header.name] = header.value;
  }

  const auth: WebApiAuth = { type: state.authType };
  if (state.authType === 'basic') {
    auth.username = state.username.trim();
  } else if (state.authType === 'api_key') {
    auth.header_name = state.apiKeyHeader.trim() || 'X-API-Key';
  } else if (state.authType === 'oauth2_client_credentials') {
    auth.token_url = state.tokenUrl.trim();
    auth.client_id = state.clientId.trim();
    if (state.scope.trim()) auth.scope = state.scope.trim();
  }

  const pagination: NonNullable<WebApiConfig['pagination']> = { type: 'none' };
  if (state.paginationType === 'limit_offset') {
    pagination.type = 'limit_offset';
    pagination.page_size = Number(state.pageSize) || 100;
    pagination.limit_param = state.limitParam.trim() || 'limit';
    pagination.offset_param = state.offsetParam.trim() || 'offset';
    pagination.offset_unit = state.offsetUnit;
    pagination.offset_start = Number(state.offsetStart) || 0;
  } else if (state.paginationType === 'cursor') {
    pagination.type = 'cursor';
    pagination.page_size = Number(state.pageSize) || 100;
    pagination.limit_param = state.limitParam.trim() || 'limit';
    pagination.cursor_param = state.cursorParam.trim() || 'cursor';
    pagination.cursor_path = state.cursorPath.trim();
  } else if (state.paginationType === 'next_link') {
    pagination.type = 'next_link';
    pagination.page_size = Number(state.pageSize) || 100;
    pagination.limit_param = state.limitParam.trim() || 'limit';
    pagination.next_link_path = state.nextLinkPath.trim();
  } else if (state.paginationType === 'odata_next_link') {
    pagination.type = 'odata_next_link';
    pagination.page_size = Number(state.pageSize) || 100;
  }

  let requestBody: unknown = undefined;
  if (state.requestBodyText.trim()) {
    try {
      requestBody = JSON.parse(state.requestBodyText);
    } catch {
      // The wizard validates this before submit; leave it out of the config here.
    }
  }

  const fieldMap: Record<string, string> = {};
  for (const [target, path] of Object.entries(state.fieldMap)) {
    const targetText = target.trim();
    const pathText = path.trim();
    if (targetText && pathText) fieldMap[targetText] = pathText;
  }

  const entitlements: WebApiConfig['entitlements'] = {
    mode: state.entitlementsMode,
    field: state.entitlementsField.trim(),
    separator: state.entitlementsSeparator,
    ...(state.entitlementsMode === 'endpoint' ? { endpoint: state.entitlementsEndpoint.trim() } : {}),
    ...(state.entitlementsRecordPath.trim() ? { record_path: state.entitlementsRecordPath.trim() } : {}),
    name_field: state.entitlementsNameField.trim() || 'name',
    ...(state.entitlementsDescriptionField.trim()
      ? { description_field: state.entitlementsDescriptionField.trim() }
      : {}),
    ...(state.entitlementsTypeField.trim() ? { type_field: state.entitlementsTypeField.trim() } : {}),
    type: state.entitlementsType.trim() || 'role',
  };

  return {
    base_url: state.baseUrl.trim(),
    auth,
    ...(Object.keys(headerMap).length ? { headers: headerMap } : {}),
    accounts: {
      endpoint: state.accountsEndpoint.trim(),
      method: state.accountsMethod,
      ...(requestBody !== undefined ? { request_body: requestBody } : {}),
      ...(state.recordPath.trim() ? { record_path: state.recordPath.trim() } : {}),
      field_map: fieldMap,
    },
    pagination,
    entitlements,
    timeout_seconds: Number(state.timeoutSeconds) || 30,
    max_pages: Number(state.maxPages) || 100,
  };
}

/** The secret for the chosen auth type, or undefined when the API needs none. */
export function webApiSecret(state: WebApiConnectionState): string | undefined {
  switch (state.authType) {
    case 'basic':
      return state.password || undefined;
    case 'bearer':
      return state.token || undefined;
    case 'api_key':
      return state.apiKey || undefined;
    case 'oauth2_client_credentials':
      return state.clientSecret || undefined;
    default:
      return undefined;
  }
}

/** Fields a validation error can attach to, keyed for `Field` components. */
export function validateWebApiConnection(state: WebApiConnectionState): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!state.baseUrl.trim()) errors.baseUrl = 'Base URL is required';
  else if (!/^https?:\/\//i.test(state.baseUrl.trim())) errors.baseUrl = 'Base URL must start with http:// or https://';
  if (!state.accountsEndpoint.trim()) errors.accountsEndpoint = 'Accounts endpoint is required';
  else if (!/^\//.test(state.accountsEndpoint.trim())) errors.accountsEndpoint = 'Endpoint must be a path starting with /';
  if (state.authType === 'basic') {
    if (!state.username.trim()) errors.username = 'Username is required';
    if (!state.password) errors.password = 'Password is required';
  } else if (state.authType === 'bearer') {
    if (!state.token) errors.token = 'Bearer token is required';
  } else if (state.authType === 'api_key') {
    if (!state.apiKey) errors.apiKey = 'API key is required';
  } else if (state.authType === 'oauth2_client_credentials') {
    if (!state.tokenUrl.trim()) errors.tokenUrl = 'Token URL is required';
    if (!state.clientId.trim()) errors.clientId = 'Client ID is required';
    if (!state.clientSecret) errors.clientSecret = 'Client secret is required';
  }
  if (state.headersText.trim()) {
    const parsed = parseHeaders(state.headersText);
    if (!Array.isArray(parsed)) errors.headersText = parsed.error;
  }
  if (state.accountsMethod === 'POST' && state.requestBodyText.trim()) {
    try {
      JSON.parse(state.requestBodyText);
    } catch {
      errors.requestBodyText = 'Request body must be valid JSON';
    }
  }
  if (state.paginationType === 'cursor' && !state.cursorPath.trim()) {
    errors.cursorPath = 'Next-cursor path is required';
  }
  if (state.paginationType === 'next_link' && !state.nextLinkPath.trim()) {
    errors.nextLinkPath = 'Next-link path is required';
  }
  const timeout = Number(state.timeoutSeconds);
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 120) {
    errors.timeoutSeconds = 'Timeout must be between 1 and 120 seconds';
  }
  const maxPages = Number(state.maxPages);
  if (!Number.isInteger(maxPages) || maxPages < 1 || maxPages > 10_000) {
    errors.maxPages = 'Max pages must be between 1 and 10000';
  }
  return errors;
}

function SecretInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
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
        className="absolute inset-y-0 right-0 flex items-center pr-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
        aria-label={show ? 'Hide secret' : 'Show secret'}
      >
        {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  );
}

export function WebApiConnectionFields({
  state,
  errors,
  onChange,
}: {
  state: WebApiConnectionState;
  errors: Record<string, string>;
  onChange: (patch: Partial<WebApiConnectionState>) => void;
}) {
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field
          label="Base URL"
          error={errors.baseUrl}
          className="sm:col-span-2"
          hint="Absolute URL; the endpoints below are appended to it"
        >
          <Input
            value={state.baseUrl}
            onChange={(event) => onChange({ baseUrl: event.target.value })}
            placeholder="https://api.example.com"
            autoComplete="off"
          />
        </Field>

        <Field label="Authentication" error={errors.authType}>
          <Select
            value={state.authType}
            onChange={(event) => onChange({ authType: event.target.value as WebApiConnectionState['authType'] })}
          >
            {WEB_API_AUTH_TYPES.map((type) => (
              <option key={type.value} value={type.value}>
                {type.label}
              </option>
            ))}
          </Select>
        </Field>

        <Field label="Accounts endpoint" error={errors.accountsEndpoint}>
          <Input
            value={state.accountsEndpoint}
            onChange={(event) => onChange({ accountsEndpoint: event.target.value })}
            placeholder="/api/v1/users"
          />
        </Field>

        {state.authType === 'basic' ? (
          <>
            <Field label="Username" error={errors.username}>
              <Input
                value={state.username}
                onChange={(event) => onChange({ username: event.target.value })}
                autoComplete="off"
              />
            </Field>
            <Field label="Password" error={errors.password}>
              <SecretInput value={state.password} onChange={(value) => onChange({ password: value })} />
            </Field>
          </>
        ) : null}

        {state.authType === 'bearer' ? (
          <Field label="Bearer token" error={errors.token} className="sm:col-span-2">
            <SecretInput value={state.token} onChange={(value) => onChange({ token: value })} />
          </Field>
        ) : null}

        {state.authType === 'api_key' ? (
          <>
            <Field label="Header name">
              <Input
                value={state.apiKeyHeader}
                onChange={(event) => onChange({ apiKeyHeader: event.target.value })}
              />
            </Field>
            <Field label="API key" error={errors.apiKey}>
              <SecretInput value={state.apiKey} onChange={(value) => onChange({ apiKey: value })} />
            </Field>
          </>
        ) : null}

        {state.authType === 'oauth2_client_credentials' ? (
          <>
            <Field label="Token URL" error={errors.tokenUrl} className="sm:col-span-2">
              <Input
                value={state.tokenUrl}
                onChange={(event) => onChange({ tokenUrl: event.target.value })}
                placeholder="https://login.example.com/oauth/token"
                autoComplete="off"
              />
            </Field>
            <Field label="Client ID" error={errors.clientId}>
              <Input
                value={state.clientId}
                onChange={(event) => onChange({ clientId: event.target.value })}
                autoComplete="off"
              />
            </Field>
            <Field label="Client secret" error={errors.clientSecret}>
              <SecretInput
                value={state.clientSecret}
                onChange={(value) => onChange({ clientSecret: value })}
              />
            </Field>
            <Field label="Scope" hint="Optional; space-separated" className="sm:col-span-2">
              <Input
                value={state.scope}
                onChange={(event) => onChange({ scope: event.target.value })}
                placeholder="read:users"
                autoComplete="off"
              />
            </Field>
          </>
        ) : null}
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Static headers</p>
        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
          Sent with every request, one per line as{' '}
          <code className="font-mono">Name: value</code>. Never put the credential here — use the
          auth fields above.
        </p>
        <Textarea
          value={state.headersText}
          onChange={(event) => onChange({ headersText: event.target.value })}
          rows={3}
          placeholder={'X-Client: simplified-iam\nAccept-Language: en'}
          className="mt-3 font-mono text-xs"
          aria-label="Static headers"
        />
        {errors.headersText ? (
          <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{errors.headersText}</p>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="HTTP method">
          <Select
            value={state.accountsMethod}
            onChange={(event) => onChange({ accountsMethod: event.target.value as 'GET' | 'POST' })}
          >
            <option value="GET">GET</option>
            <option value="POST">POST (JSON body)</option>
          </Select>
        </Field>
        {state.accountsMethod === 'POST' ? (
          <Field label="Request body" error={errors.requestBodyText} hint="JSON sent with every page request">
            <Textarea
              value={state.requestBodyText}
              onChange={(event) => onChange({ requestBodyText: event.target.value })}
              rows={2}
              placeholder='{"includeInactive": false}'
              className="font-mono text-xs"
            />
          </Field>
        ) : null}
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Pagination</p>
        <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Strategy">
            <Select
              value={state.paginationType}
              onChange={(event) =>
                onChange({ paginationType: event.target.value as WebApiConnectionState['paginationType'] })
              }
            >
              {WEB_API_PAGINATION_TYPES.map((type) => (
                <option key={type.value} value={type.value}>
                  {type.label}
                </option>
              ))}
            </Select>
          </Field>

          {state.paginationType !== 'none' ? (
            <Field label="Page size" hint="Records requested per page">
              <Input
                type="number"
                min={1}
                value={state.pageSize}
                onChange={(event) => onChange({ pageSize: event.target.value })}
              />
            </Field>
          ) : null}

          {state.paginationType === 'limit_offset' ? (
            <>
              <Field label="Limit query param">
                <Input
                  value={state.limitParam}
                  onChange={(event) => onChange({ limitParam: event.target.value })}
                />
              </Field>
              <Field label="Offset query param">
                <Input
                  value={state.offsetParam}
                  onChange={(event) => onChange({ offsetParam: event.target.value })}
                />
              </Field>
              <Field label="Offset unit" hint="Pages multiply by page size; records are sent as-is">
                <Select
                  value={state.offsetUnit}
                  onChange={(event) => onChange({ offsetUnit: event.target.value as 'records' | 'pages' })}
                >
                  <option value="records">Records (skip N records)</option>
                  <option value="pages">Pages (1, 2, 3 …)</option>
                </Select>
              </Field>
              <Field label="First offset" hint="0 for record offsets, 1 for page numbers">
                <Input
                  type="number"
                  min={0}
                  value={state.offsetStart}
                  onChange={(event) => onChange({ offsetStart: event.target.value })}
                />
              </Field>
            </>
          ) : null}

          {state.paginationType === 'cursor' ? (
            <>
              <Field label="Cursor query param">
                <Input
                  value={state.cursorParam}
                  onChange={(event) => onChange({ cursorParam: event.target.value })}
                />
              </Field>
              <Field
                label="Next-cursor path"
                error={errors.cursorPath}
                hint='JSONPath-lite inside the response, or "" for the whole payload'
              >
                <Input
                  value={state.cursorPath}
                  onChange={(event) => onChange({ cursorPath: event.target.value })}
                />
              </Field>
              <Field label="Limit query param" hint="Optional; leave empty to omit">
                <Input
                  value={state.limitParam}
                  onChange={(event) => onChange({ limitParam: event.target.value })}
                />
              </Field>
            </>
          ) : null}

          {state.paginationType === 'odata_next_link' ? (
            <Field label="How it pages" hint="Follows d.__next / @odata.nextLink (OData v2 / v4) as-is; no params are sent">
              <Input value="Server-driven next links" readOnly className="text-slate-500 dark:text-slate-400" />
            </Field>
          ) : null}

          {state.paginationType === 'next_link' ? (
            <>
              <Field
                label="Next-link path"
                error={errors.nextLinkPath}
                hint="Where the next page URL lives in the response"
              >
                <Input
                  value={state.nextLinkPath}
                  onChange={(event) => onChange({ nextLinkPath: event.target.value })}
                />
              </Field>
              <Field label="Limit query param" hint="Optional; leave empty to omit">
                <Input
                  value={state.limitParam}
                  onChange={(event) => onChange({ limitParam: event.target.value })}
                />
              </Field>
            </>
          ) : null}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Timeout (seconds)" error={errors.timeoutSeconds}>
          <Input
            type="number"
            min={1}
            max={120}
            value={state.timeoutSeconds}
            onChange={(event) => onChange({ timeoutSeconds: event.target.value })}
          />
        </Field>
        <Field label="Max pages" error={errors.maxPages} hint="Safety stop per sync">
          <Input
            type="number"
            min={1}
            max={1000}
            value={state.maxPages}
            onChange={(event) => onChange({ maxPages: event.target.value })}
          />
        </Field>
      </div>

      <p className="text-xs text-slate-500 dark:text-slate-400">
        Secrets are write-only: sent once with the configuration and stored encrypted; the API
        never returns them.
      </p>
    </div>
  );
}

const WEB_API_FIELD_MAP_TARGETS: { value: string; label: string; required?: boolean }[] = [
  { value: 'native_id', label: 'Native ID', required: true },
  { value: 'account_name', label: 'Account name' },
  { value: 'display_name', label: 'Display name' },
  { value: 'email', label: 'Email' },
  { value: 'manager', label: 'Manager' },
  { value: 'department', label: 'Department' },
  { value: 'title', label: 'Title' },
  { value: 'location', label: 'Location' },
  { value: 'first_name', label: 'First name' },
  { value: 'last_name', label: 'Last name' },
  { value: 'is_active', label: 'Active flag' },
];

/** Mapping step for a Web API source: record extraction, field map and entitlements. */
export function WebApiSchemaFields({
  state,
  errors,
  onChange,
}: {
  state: WebApiConnectionState;
  errors: Record<string, string>;
  onChange: (patch: Partial<WebApiConnectionState>) => void;
}) {
  return (
    <div className="space-y-6">
      <div className="rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-900">
        <p className="font-medium text-slate-700 dark:text-slate-300">How records are read</p>
        <p className="mt-1">
          The response is read as JSON. <span className="font-medium">Record path</span> selects
          the array of accounts inside it — dotted segments, numeric indexes and bracket segments
          all work (<code className="font-mono">data.items</code>,{' '}
          <code className="font-mono">result.0.users</code>). Leave it empty when the whole payload
          is the array.
        </p>
      </div>

      <Field
        label="Record path"
        error={errors.recordPath}
        hint='JSONPath-lite inside each response, or "" for the whole payload'
      >
        <Input
          value={state.recordPath}
          onChange={(event) => onChange({ recordPath: event.target.value })}
          placeholder="data.items"
          className="font-mono text-xs"
        />
      </Field>

      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="label">Field map</p>
          <Button type="button" variant="secondary" onClick={() => onChange({ fieldMap: autoMapCommonFields() })}>
            Auto-map common fields
          </Button>
        </div>
        <p className="mb-3 text-xs text-slate-500 dark:text-slate-400">
          Map each account field to a path inside one record. Native ID is required.
        </p>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {WEB_API_FIELD_MAP_TARGETS.map((target) => (
            <Field
              key={target.value}
              label={target.label}
              error={target.value === 'native_id' ? errors.native_id : undefined}
              hint={target.required ? 'Required' : undefined}
            >
              <Input
                value={state.fieldMap[target.value] ?? ''}
                onChange={(event) =>
                  onChange({ fieldMap: { ...state.fieldMap, [target.value]: event.target.value } })
                }
                placeholder={target.value === 'native_id' ? 'id' : undefined}
                className="font-mono text-xs"
              />
            </Field>
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Entitlements</p>
        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
          Memberships always come from a field on each account record. Optionally also read a
          catalog endpoint to give each entitlement a display name and description.
        </p>
        <div className="mt-3 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Entitlement source">
            <Select
              value={state.entitlementsMode}
              onChange={(event) =>
                onChange({ entitlementsMode: event.target.value as 'account_field' | 'endpoint' })
              }
            >
              <option value="account_field">Account field only</option>
              <option value="endpoint">Account field + catalog endpoint</option>
            </Select>
          </Field>
          <Field
            label="Account-record path"
            error={errors.entitlementsField}
            hint="A list, or a string split on the separator"
          >
            <Input
              value={state.entitlementsField}
              onChange={(event) => onChange({ entitlementsField: event.target.value })}
              placeholder="roles"
              className="font-mono text-xs"
            />
          </Field>
          {state.entitlementsMode === 'endpoint' ? (
            <>
              <Field label="Catalog endpoint" error={errors.entitlementsEndpoint} className="sm:col-span-2">
                <Input
                  value={state.entitlementsEndpoint}
                  onChange={(event) => onChange({ entitlementsEndpoint: event.target.value })}
                  placeholder="/api/v1/roles"
                />
              </Field>
              <Field label="Catalog record path">
                <Input
                  value={state.entitlementsRecordPath}
                  onChange={(event) => onChange({ entitlementsRecordPath: event.target.value })}
                  placeholder="data"
                  className="font-mono text-xs"
                />
              </Field>
              <Field label="Name field">
                <Input
                  value={state.entitlementsNameField}
                  onChange={(event) => onChange({ entitlementsNameField: event.target.value })}
                  className="font-mono text-xs"
                />
              </Field>
              <Field label="Description field" hint="Optional">
                <Input
                  value={state.entitlementsDescriptionField}
                  onChange={(event) => onChange({ entitlementsDescriptionField: event.target.value })}
                  className="font-mono text-xs"
                />
              </Field>
              <Field label="Type field" hint="Optional; falls back to the type below">
                <Input
                  value={state.entitlementsTypeField}
                  onChange={(event) => onChange({ entitlementsTypeField: event.target.value })}
                  className="font-mono text-xs"
                />
              </Field>
            </>
          ) : null}
          <Field label="Separator" hint="Only used when the account field is a string">
            <Input
              value={state.entitlementsSeparator}
              maxLength={8}
              onChange={(event) => onChange({ entitlementsSeparator: event.target.value })}
            />
          </Field>
          <Field label="Entitlement type">
            <Input
              value={state.entitlementsType}
              onChange={(event) => onChange({ entitlementsType: event.target.value })}
              placeholder="role"
            />
          </Field>
        </div>
      </div>
    </div>
  );
}

/** Step-2 checks: record extraction, field map and entitlements. */
export function validateWebApiSchema(state: WebApiConnectionState): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!state.fieldMap.native_id?.trim()) errors.native_id = 'Map a response field to Native ID';
  if (!state.entitlementsField.trim()) {
    errors.entitlementsField = 'Entitlement field is required (memberships come from accounts)';
  } else if (state.entitlementsMode === 'endpoint' && !state.entitlementsEndpoint.trim()) {
    errors.entitlementsEndpoint = 'Entitlement catalog endpoint is required for endpoint mode';
  }
  return errors;
}

/** The common field names most JSON user APIs use, for the auto-map shortcut. */
export function autoMapCommonFields(): Record<string, string> {
  return {
    native_id: 'id',
    account_name: 'login',
    email: 'email',
    display_name: 'name',
    is_active: 'enabled',
  };
}

/** Rebuild the wizard state from a stored or preset `connector_config` (no secret: it is write-only). */
export function webApiStateFromConfig(config: WebApiConfig): WebApiConnectionState {
  const pagination = config.pagination;
  const entitlements = config.entitlements;
  const accounts = config.accounts;
  const auth = config.auth;
  const state: WebApiConnectionState = {
    ...initialWebApiState,
    baseUrl: config.base_url ?? '',
    authType: auth?.type ?? 'none',
    username: auth?.username ?? '',
    apiKeyHeader: auth?.header_name ?? 'X-API-Key',
    tokenUrl: auth?.token_url ?? '',
    clientId: auth?.client_id ?? '',
    scope: auth?.scope ?? '',
    headersText: headersToText(config.headers),
    accountsEndpoint: accounts?.endpoint ?? '/api/users',
    accountsMethod: accounts?.method ?? 'GET',
    requestBodyText: accounts?.request_body ? JSON.stringify(accounts.request_body, null, 2) : '',
    pageSize: pagination?.page_size != null ? String(pagination.page_size) : '100',
    limitParam: pagination?.limit_param ?? 'limit',
    offsetParam: pagination?.offset_param ?? 'offset',
    offsetUnit: pagination?.offset_unit ?? 'records',
    offsetStart: pagination?.offset_start != null ? String(pagination.offset_start) : '0',
    cursorParam: pagination?.cursor_param ?? 'cursor',
    cursorPath: pagination?.cursor_path ?? 'meta.next_cursor',
    nextLinkPath: pagination?.next_link_path ?? 'meta.next',
    paginationType: pagination?.type ?? 'none',
    timeoutSeconds: String(config.timeout_seconds ?? 30),
    maxPages: String(config.max_pages ?? 100),
    recordPath: accounts?.record_path ?? '',
    fieldMap: Object.fromEntries(
      Object.entries(accounts?.field_map ?? {}).filter((entry): entry is [string, string] => typeof entry[1] === 'string'),
    ),
    entitlementsMode: entitlements?.mode ?? 'account_field',
    entitlementsField: entitlements?.field ?? 'roles',
    entitlementsSeparator: entitlements?.separator ?? '|',
    entitlementsEndpoint: entitlements?.endpoint ?? '',
    entitlementsRecordPath: entitlements?.record_path ?? '',
    entitlementsNameField: entitlements?.name_field ?? 'name',
    entitlementsDescriptionField: entitlements?.description_field ?? 'description',
    entitlementsTypeField: entitlements?.type_field ?? 'type',
    entitlementsType: entitlements?.type ?? 'role',
  };
  return state;
}
