import { useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { Badge, Field, Input, Textarea, Toggle } from '../ui';

export interface GoogleState {
  serviceAccountJson: string;
  subjectEmail: string;
  domain: string;
  customerId: string;
  includeSuspended: boolean;
  includeArchived: boolean;
  fetchRoles: boolean;
  pageSize: string;
}

export const initialGoogleState: GoogleState = {
  serviceAccountJson: '',
  subjectEmail: '',
  domain: '',
  customerId: 'my_customer',
  includeSuspended: true,
  includeArchived: false,
  fetchRoles: true,
  pageSize: '500',
};

/** The connector_config the backend expects (the key file travels separately, write-only). */
export function buildGoogleConfig(state: GoogleState): Record<string, unknown> {
  return {
    subject_email: state.subjectEmail.trim(),
    domain: state.domain.trim() || null,
    customer_id: state.customerId.trim() || 'my_customer',
    include_suspended: state.includeSuspended,
    include_archived: state.includeArchived,
    fetch_roles: state.fetchRoles,
    page_size: Number(state.pageSize) || 500,
  };
}

export function validateGoogleConnection(state: GoogleState): Record<string, string> {
  const errors: Record<string, string> = {};
  const json = state.serviceAccountJson.trim();
  if (!json) {
    errors.serviceAccountJson = 'Service account key file is required';
  } else {
    try {
      const parsed = JSON.parse(json) as Record<string, unknown>;
      if (typeof parsed.client_email !== 'string' || !parsed.client_email.includes('@')) {
        errors.serviceAccountJson = 'The key file has no client_email (is this a service account key?)';
      } else if (typeof parsed.private_key !== 'string' || !parsed.private_key.includes('BEGIN PRIVATE KEY')) {
        errors.serviceAccountJson = 'The key file has no private_key';
      }
    } catch {
      errors.serviceAccountJson = 'The key file must be valid JSON';
    }
  }
  if (!state.subjectEmail.trim()) errors.subjectEmail = 'Subject email is required';
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(state.subjectEmail.trim()) && !state.subjectEmail.includes('@')) {
    errors.subjectEmail = 'Enter the admin address the key impersonates';
  }
  if (state.domain.trim() && /\s/.test(state.domain.trim())) errors.domain = 'Domain must not contain whitespace';
  if (!state.customerId.trim()) errors.customerId = 'Customer ID is required';
  const pageSize = Number(state.pageSize);
  if (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > 1000) {
    errors.pageSize = 'Page size must be between 1 and 1000';
  }
  return errors;
}

export function GoogleConnectionFields({
  state,
  errors,
  onChange,
}: {
  state: GoogleState;
  errors: Record<string, string>;
  onChange: (patch: Partial<GoogleState>) => void;
}) {
  const [showKey, setShowKey] = useState(false);
  return (
    <div className="space-y-5">
      <Field
        label="Service account key file (JSON)"
        hint="Write-only. The whole key file including private_key; stored encrypted and never shown again."
        error={errors.serviceAccountJson}
      >
        {!showKey && state.serviceAccountJson.trim() ? (
          <div className="relative">
            <pre
              className="overflow-hidden rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 font-mono text-xs leading-5 text-slate-500 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-400"
              aria-label="Service account key (hidden)"
            >
              {'•'.repeat(48)}{'\n'}
              {'•'.repeat(48)}{'\n'}
              {'•'.repeat(32)} · {state.serviceAccountJson.trim().length.toLocaleString()} characters loaded
            </pre>
            <button
              type="button"
              onClick={() => setShowKey(true)}
              className="absolute right-2 top-2 flex items-center rounded px-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
              aria-label="Show service account key"
            >
              <Eye className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <div className="relative">
            <Textarea
              rows={5}
              value={state.serviceAccountJson}
              onChange={(event) => onChange({ serviceAccountJson: event.target.value })}
              placeholder={'{\n  "type": "service_account",\n  "client_email": "sa@project.iam.gserviceaccount.com",\n  "private_key": "-----BEGIN PRIVATE KEY-----\\n…"\n}'}
              autoComplete="off"
              spellCheck={false}
              className="pr-10 font-mono text-xs"
              aria-label="Service account key file"
            />
            {state.serviceAccountJson.trim() ? (
              <button
                type="button"
                onClick={() => setShowKey(false)}
                className="absolute right-2 top-2 flex items-center rounded px-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
                aria-label="Hide service account key"
              >
                <EyeOff className="h-4 w-4" />
              </button>
            ) : null}
          </div>
        )}
      </Field>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Subject email" hint="The super admin account the key impersonates (domain-wide delegation)" error={errors.subjectEmail}>
          <Input
            value={state.subjectEmail}
            onChange={(event) => onChange({ subjectEmail: event.target.value })}
            placeholder="admin@example.com"
            autoComplete="off"
          />
        </Field>
        <Field label="Domain" hint="Optional; limits users and groups to one domain" error={errors.domain}>
          <Input value={state.domain} onChange={(event) => onChange({ domain: event.target.value })} placeholder="example.com" autoComplete="off" />
        </Field>
        <Field label="Customer ID" hint="my_customer for your own workspace" error={errors.customerId}>
          <Input value={state.customerId} onChange={(event) => onChange({ customerId: event.target.value })} autoComplete="off" />
        </Field>
        <Field label="Page size" hint="maxResults per request (1–1000)" error={errors.pageSize}>
          <Input type="number" min={1} max={1000} value={state.pageSize} onChange={(event) => onChange({ pageSize: event.target.value })} />
        </Field>
      </div>

      <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Include suspended users</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">Suspended users are aggregated with the inactive flag.</p>
          </div>
          <Toggle checked={state.includeSuspended} onChange={(value) => onChange({ includeSuspended: value })} label="Include suspended users" />
        </div>
        <div className="mt-4 flex items-start justify-between gap-4 border-t border-slate-200 pt-4 dark:border-slate-800">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Include archived users</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">Archived (formerly suspended-then-archived) users are skipped by default.</p>
          </div>
          <Toggle checked={state.includeArchived} onChange={(value) => onChange({ includeArchived: value })} label="Include archived users" />
        </div>
        <div className="mt-4 flex items-start justify-between gap-4 border-t border-slate-200 pt-4 dark:border-slate-800">
          <div>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Sync admin roles</p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Reads role assignments; <span className="font-medium">_SUPER_ADMIN_ROLE_</span> and delegated admin roles become privileged entitlements.
            </p>
          </div>
          <Toggle checked={state.fetchRoles} onChange={(value) => onChange({ fetchRoles: value })} label="Sync admin roles" />
        </div>
      </div>

      <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-900 dark:text-slate-400">
        <p className="font-medium text-slate-700 dark:text-slate-300">Setup in Google Cloud</p>
        <p className="mt-1">
          Create a service account, enable the Admin SDK API, grant it these read-only scopes via{' '}
          <span className="font-medium">domain-wide delegation of authority</span>, and impersonate a super admin:
        </p>
        <ul className="mt-2 space-y-1 font-mono text-[11px] text-slate-600 dark:text-slate-400">
          <li>auth/admin.directory.user.readonly</li>
          <li>auth/admin.directory.group.readonly</li>
          <li>auth/admin.directory.rolemanagement.readonly</li>
        </ul>
        <div className="mt-2 flex flex-wrap gap-1.5">
          <Badge>service account JWT</Badge>
          <Badge>read-only</Badge>
          <Badge>write-only key</Badge>
        </div>
      </div>
    </div>
  );
}

export function googleStateFromConfig(config: Record<string, unknown>): GoogleState {
  return {
    ...initialGoogleState,
    subjectEmail: typeof config.subject_email === 'string' ? config.subject_email : '',
    domain: typeof config.domain === 'string' ? config.domain : '',
    customerId: typeof config.customer_id === 'string' ? config.customer_id : 'my_customer',
    includeSuspended: config.include_suspended !== false,
    includeArchived: config.include_archived === true,
    fetchRoles: config.fetch_roles !== false,
    pageSize: config.page_size != null ? String(config.page_size) : '500',
  };
}
