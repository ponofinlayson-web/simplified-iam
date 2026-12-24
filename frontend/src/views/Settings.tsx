import { useEffect, useState } from 'react';
import { authApi, settingsApi } from '../api';
import type { AppSettings } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Button, Card, Field, Input, PageSkeleton, Skeleton, Toggle, useToast } from '../components/ui';

function SSOStatus() {
  const { data, loading, error } = useAsync(() => authApi.options(), []);
  if (loading && !data) return <Skeleton className="h-16" />;
  if (error || !data) return <p className="text-sm text-slate-500 dark:text-slate-400">Sign-in options are unavailable.</p>;
  const enabled = Boolean(data.entra_enabled);
  return (
    <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-400">Microsoft Entra ID</dt>
        <dd className="mt-1">
          <Badge tone={enabled ? 'emerald' : 'slate'} dot>
            {enabled ? 'Enabled' : 'Not configured'}
          </Badge>
        </dd>
      </div>
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-400">Auto-provision</dt>
        <dd className="mt-1 text-slate-700 dark:text-slate-300">{enabled && data.auto_provision ? 'On' : enabled ? 'Off' : '—'}</dd>
      </div>
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-400">Configuration</dt>
        <dd className="mt-1 text-slate-700 dark:text-slate-300">
          {enabled ? 'SIA_ENTRA_OIDC_* environment variables' : 'Set SIA_ENTRA_OIDC_CLIENT_ID, _CLIENT_SECRET and _TENANT_ID'}
        </dd>
      </div>
    </dl>
  );
}

export function Settings() {
  const { user } = useAuth();
  const { toast } = useToast();
  const isAdmin = user?.role === 'admin';
  const { data, loading, error } = useAsync(() => settingsApi.get(), []);
  const [form, setForm] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setForm(data);
  }, [data]);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await settingsApi.update({
        app_name: form.app_name,
        session_lifetime_minutes: form.session_lifetime_minutes,
        scheduler_enabled: form.scheduler_enabled,
        delete_guard_percent: form.delete_guard_percent,
        max_login_attempts: form.max_login_attempts,
        lockout_duration_minutes: form.lockout_duration_minutes,
      });
      setForm(updated);
      toast('success', 'Settings saved', 'The change was recorded in the audit log.');
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  if (loading && !data) return <PageSkeleton />;
  if (error) {
    return (
      <Card>
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      </Card>
    );
  }
  if (!form) return <Skeleton className="h-96" />;

  return (
    <div className="max-w-3xl space-y-6 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Settings</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">Runtime configuration for this Simplified-IAM instance.</p>
      </div>

      <Card title="General">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Application name">
            <Input value={form.app_name} onChange={(event) => setForm({ ...form, app_name: event.target.value })} disabled={!isAdmin} />
          </Field>
          <Field label="Session lifetime (minutes)" hint="How long a sign-in lasts">
            <Input type="number" min={5} value={form.session_lifetime_minutes} onChange={(event) => setForm({ ...form, session_lifetime_minutes: Number(event.target.value) })} disabled={!isAdmin} />
          </Field>
        </div>
      </Card>

      <Card title="Authentication">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Max login attempts" hint="Failed attempts before lockout">
            <Input type="number" min={1} value={form.max_login_attempts} onChange={(event) => setForm({ ...form, max_login_attempts: Number(event.target.value) })} disabled={!isAdmin} />
          </Field>
          <Field label="Lockout duration (minutes)">
            <Input type="number" min={1} value={form.lockout_duration_minutes} onChange={(event) => setForm({ ...form, lockout_duration_minutes: Number(event.target.value) })} disabled={!isAdmin} />
          </Field>
        </div>
      </Card>

      <Card title="Single sign-on" description="Microsoft Entra ID OIDC settings are read from the environment">
        <SSOStatus />
      </Card>

      <Card title="Aggregation">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Default delete guard (%)" hint="Abort a run when more accounts than this disappear">
            <Input type="number" min={0} max={100} value={form.delete_guard_percent} onChange={(event) => setForm({ ...form, delete_guard_percent: Number(event.target.value) })} disabled={!isAdmin} />
          </Field>
          <Field label="Background scheduler" hint="Pick up sources whose next sync is due">
            <div className="flex h-[38px] items-center gap-2">
              <Toggle checked={form.scheduler_enabled} onChange={(checked) => setForm({ ...form, scheduler_enabled: checked })} disabled={!isAdmin} label="Scheduler enabled" />
              <span className="text-sm text-slate-600 dark:text-slate-300">{form.scheduler_enabled ? 'Enabled' : 'Disabled'}</span>
            </div>
          </Field>
        </div>
      </Card>

      <Card title="Instance">
        <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Environment</dt>
            <dd className="mt-1"><Badge tone={form.env === 'production' ? 'rose' : 'emerald'}>{form.env}</Badge></dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Database</dt>
            <dd className="mt-1 font-mono text-xs text-slate-700 dark:text-slate-300">{form.database_url_masked}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Version</dt>
            <dd className="mt-1 font-medium text-slate-900 dark:text-slate-100">{form.version}</dd>
          </div>
        </dl>
      </Card>

      <div className="flex items-center justify-end gap-3">
        {saveError ? <p className="text-sm text-rose-600 dark:text-rose-400">{saveError}</p> : null}
        <Button loading={saving} onClick={() => void save()} disabled={!isAdmin}>
          Save settings
        </Button>
      </div>
    </div>
  );
}
