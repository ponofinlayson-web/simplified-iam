import { useEffect, useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { settingsApi } from '../../api';
import type {
  AuthSettings,
  AuthSettingsPayload,
  AuthTestConnectionResult,
} from '../../api/types';
import { useAsync } from '../../hooks/useAsync';
import { errorMessage } from '../../hooks/useAsync';
import { formatDateTime } from '../../utils/format';
import { Badge, Button, Field, Input, Select, Skeleton, Toggle, useToast } from '../ui';

const STATUS_LABELS: Record<string, string> = {
  not_configured: 'Not configured',
  disabled: 'Disabled',
  unverified: 'Configured — not verified',
  verified: 'Verified',
  env: 'Configured by environment',
};

function statusTone(status: string): 'slate' | 'emerald' | 'amber' | 'sky' {
  if (status === 'verified') return 'emerald';
  if (status === 'env') return 'sky';
  if (status === 'disabled' || status === 'unverified') return 'amber';
  return 'slate';
}

function emptyPayload(settings: AuthSettings | null): AuthSettingsPayload {
  return {
    enabled: settings?.enabled ?? false,
    tenant_id: settings?.tenant_id ?? null,
    client_id: settings?.client_id ?? null,
    client_secret: null,
    authority: settings?.authority ?? null,
    redirect_url: settings?.redirect_url ?? null,
    auto_provision: settings?.auto_provision ?? true,
    default_role: settings?.default_role ?? 'reviewer',
  };
}

export function AuthSettingsCard() {
  const { data, loading, error, reload } = useAsync(() => settingsApi.auth(), []);
  const { toast } = useToast();
  const [form, setForm] = useState<AuthSettingsPayload | null>(null);
  const [showSecret, setShowSecret] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<AuthTestConnectionResult | null>(null);

  useEffect(() => {
    if (data) {
      setForm(emptyPayload(data));
      setTestResult(null);
    }
  }, [data]);

  const canEdit = data?.can_edit ?? false;

  const save = async () => {
    if (!form) return;
    setSaving(true);
    try {
      const payload: AuthSettingsPayload = {
        ...form,
        client_secret: form.client_secret?.trim() ? form.client_secret : null,
      };
      const updated = await settingsApi.saveAuth(payload);
      setForm(emptyPayload(updated));
      setTestResult(null);
      await reload();
      toast('success', 'Sign-in settings saved', 'The change was recorded in the audit log.');
    } catch (err) {
      toast('error', 'Could not save sign-in settings', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const test = async () => {
    if (!form) return;
    setTesting(true);
    setTestResult(null);
    try {
      const payload: AuthSettingsPayload = {
        ...form,
        client_secret: form.client_secret?.trim() ? form.client_secret : null,
      };
      const result = await settingsApi.testAuth(payload);
      setTestResult(result);
      await reload();
    } catch (err) {
      toast('error', 'Connection test failed', errorMessage(err));
    } finally {
      setTesting(false);
    }
  };

  if (loading && !data) return <Skeleton className="h-24" />;
  if (error || !data || !form) {
    return (
      <p className="text-sm text-rose-600 dark:text-rose-400">
        {error ?? 'Sign-in settings are unavailable.'}
      </p>
    );
  }

  const status = data.status;
  const badge = STATUS_LABELS[status] ?? status;

  return (
    <div className="space-y-4" data-testid="auth-settings-card">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Badge tone={statusTone(status)} dot testId="entra-status">
            {badge}
            {status === 'verified' && data.verified_at
              ? ` ${formatDateTime(new Date(data.verified_at))}`
              : ''}
          </Badge>
          {data.configured ? null : (
            <span className="text-xs text-slate-500 dark:text-slate-400">
              Microsoft sign-in is not shown on the login page until this is configured.
            </span>
          )}
        </div>
      </div>

      {!canEdit ? (
        <p className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-300">
          Configured by the deployment (SIA_ENTRA_OIDC_* environment variables). Change the
          deployment to edit, or run without those variables and save a configuration here.
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Tenant ID" hint="Directory (tenant) ID of the Microsoft Entra tenant">
          <Input
            value={form.tenant_id ?? ''}
            onChange={(event) => setForm({ ...form, tenant_id: event.target.value || null })}
            placeholder="00000000-0000-0000-0000-000000000000"
            disabled={!canEdit}
            autoComplete="off"
            data-testid="entra-tenant-id"
          />
        </Field>
        <Field label="Application (client) ID">
          <Input
            value={form.client_id ?? ''}
            onChange={(event) => setForm({ ...form, client_id: event.target.value || null })}
            placeholder="00000000-0000-0000-0000-000000000000"
            disabled={!canEdit}
            autoComplete="off"
            data-testid="entra-client-id"
          />
        </Field>
        <Field
          label="Client secret"
          hint={
            data.has_client_secret && !form.client_secret
              ? 'A secret is stored. Enter a new one to replace it.'
              : 'Write-only. Stored encrypted; never shown again.'
          }
          className="sm:col-span-2"
        >
          <div className="relative">
            <Input
              type={showSecret ? 'text' : 'password'}
              value={form.client_secret ?? ''}
              onChange={(event) => setForm({ ...form, client_secret: event.target.value || null })}
              placeholder="Value of the app registration secret"
              disabled={!canEdit}
              autoComplete="new-password"
              data-testid="entra-client-secret"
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
        <Field
          label="Authority URL"
          hint="Optional; defaults to login.microsoftonline.com/{tenant}/v2.0"
        >
          <Input
            value={form.authority ?? ''}
            onChange={(event) => setForm({ ...form, authority: event.target.value || null })}
            placeholder="https://login.microsoftonline.com/{tenant}/v2.0"
            disabled={!canEdit}
            autoComplete="off"
          />
        </Field>
        <Field
          label="Redirect URL"
          hint="Optional; defaults to the callback URL below"
        >
          <Input
            value={form.redirect_url ?? ''}
            onChange={(event) => setForm({ ...form, redirect_url: event.target.value || null })}
            placeholder={data.redirect_uri}
            disabled={!canEdit}
            autoComplete="off"
          />
        </Field>
      </div>

      <div className="rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-600 dark:border-slate-800 dark:text-slate-300">
        <p>
          <span className="font-medium">Register this redirect URI in Entra:</span>{' '}
          <code className="font-mono">{data.redirect_uri}</code>
        </p>
        <p className="mt-1">
          <span className="font-medium">Effective authority:</span>{' '}
          <code className="font-mono">{data.authority_url}</code>
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="flex h-[38px] items-center gap-2">
          <Toggle
            checked={form.auto_provision}
            onChange={(checked) => setForm({ ...form, auto_provision: checked })}
            disabled={!canEdit}
            label="Auto-provision users"
          />
          <span className="text-sm text-slate-600 dark:text-slate-300">
            Auto-provision users {form.auto_provision ? 'on' : 'off'}
          </span>
        </div>
        <Field label="Default role for new SSO users">
          <Select
            value={form.default_role}
            onChange={(event) => setForm({ ...form, default_role: event.target.value })}
            disabled={!canEdit}
            data-testid="entra-default-role"
          >
            <option value="reviewer">Reviewer</option>
            <option value="auditor">Auditor</option>
            <option value="admin">Administrator</option>
          </Select>
        </Field>
      </div>

      <div className="flex h-[38px] items-center gap-2">
        <Toggle
          checked={form.enabled}
          onChange={(checked) => setForm({ ...form, enabled: checked })}
          disabled={!canEdit}
          label="Enable Microsoft Entra sign-in"
        />
        <span className="text-sm text-slate-600 dark:text-slate-300">
          {form.enabled ? 'Enabled' : 'Disabled'}
        </span>
      </div>

      {testResult ? (
        <div className="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
          <p
            className={`text-sm font-medium ${
              testResult.ok
                ? 'text-emerald-700 dark:text-emerald-400'
                : 'text-rose-700 dark:text-rose-400'
            }`}
          >
            {testResult.ok ? 'Connection verified' : 'Connection failed'}
            {testResult.message ? ` — ${testResult.message}` : ''}
          </p>
          <ul className="space-y-1">
            {testResult.steps.map((step) => (
              <li key={step.step} className="flex items-start gap-2 text-xs">
                <span className={step.ok ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400'}>
                  {step.ok ? '✓' : '✕'}
                </span>
                <span className="text-slate-600 dark:text-slate-300">
                  <span className="font-medium capitalize">{step.step}</span> — {step.detail}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button
          variant="secondary"
          onClick={() => void test()}
          loading={testing}
          disabled={!form.tenant_id || !form.client_id}
          data-testid="entra-test"
        >
          Test connection
        </Button>
        {canEdit ? (
          <Button onClick={() => void save()} loading={saving} data-testid="entra-save">
            Save
          </Button>
        ) : null}
      </div>
    </div>
  );
}
