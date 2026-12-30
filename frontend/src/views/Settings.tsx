import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { authApi, settingsApi, uiSettingsApi } from '../api';
import type { AppSettings, UiSettings } from '../api/types';
import { TimezoneSelect } from '../components/TimezoneSelect';
import { SUPPORTED_LANGUAGES } from '../i18n';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import { Badge, Button, Card, Field, Input, PageSkeleton, Skeleton, Toggle, useToast } from '../components/ui';
import { EmailSettingsModal } from '../components/email/EmailSettingsModal';
import { RoutingCard } from '../components/governance/RoutingCard';
import { emailApi } from '../api';
import type { EmailSettings } from '../api/types';
import { formatDate, formatTime } from '../utils/format';
import { useShortcuts } from '../shortcuts/ShortcutsContext';

function SSOStatus() {
  const { data, loading, error } = useAsync(() => authApi.options(), []);
  if (loading && !data) return <Skeleton className="h-16" />;
  if (error || !data) return <p className="text-sm text-slate-500 dark:text-slate-400">Sign-in options are unavailable.</p>;
  const enabled = Boolean(data.entra_enabled);
  return (
    <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Microsoft Entra ID</dt>
        <dd className="mt-1">
          <Badge tone={enabled ? 'emerald' : 'slate'} dot>
            {enabled ? 'Enabled' : 'Not configured'}
          </Badge>
        </dd>
      </div>
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Auto-provision</dt>
        <dd className="mt-1 text-slate-700 dark:text-slate-300">{enabled && data.auto_provision ? 'On' : enabled ? 'Off' : '—'}</dd>
      </div>
      <div>
        <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Configuration</dt>
        <dd className="mt-1 text-slate-700 dark:text-slate-300">
          {enabled ? 'SIA_ENTRA_OIDC_* environment variables' : 'Set SIA_ENTRA_OIDC_CLIENT_ID, _CLIENT_SECRET and _TENANT_ID'}
        </dd>
      </div>
    </dl>
  );
}

function LocalizationCard() {
  const { data, loading, error } = useAsync(() => uiSettingsApi.get(), []);
  const { toast } = useToast();
  const [form, setForm] = useState<UiSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setForm(data);
  }, [data]);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    try {
      const updated = await uiSettingsApi.update({
        default_timezone: form.default_timezone,
        default_language: form.default_language,
      });
      setForm(updated);
      toast('success', 'Localization saved');
    } catch (err) {
      toast('error', 'Could not save localization', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Localization" description="Default language and time zone for users who have not chosen their own.">
      {loading && !data ? (
        <Skeleton className="h-24" />
      ) : error ? (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      ) : form ? (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Default language">
              <select
                value={form.default_language}
                onChange={(event) => setForm({ ...form, default_language: event.target.value })}
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
                data-testid="default-language-select"
              >
                {SUPPORTED_LANGUAGES.map((lang) => (
                  <option key={lang.code} value={lang.code}>
                    {lang.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Default time zone" hint="Applied when a user has not chosen their own time zone.">
              <TimezoneSelect value={form.default_timezone} onChange={(value) => setForm({ ...form, default_timezone: value })} />
            </Field>
          </div>
          <div className="flex justify-end">
            <Button loading={saving} onClick={() => void save()}>
              Save
            </Button>
          </div>
        </div>
      ) : null}
    </Card>
  );
}

function ShortcutsToggle() {
  const { enabled, setEnabled } = useShortcuts();
  return (
    <div className="flex h-[38px] items-center gap-2">
      <Toggle
        checked={enabled}
        onChange={(checked) => setEnabled(checked)}
        label="Keyboard shortcuts enabled"
      />
      <span className="text-sm text-slate-600 dark:text-slate-300">{enabled ? 'Enabled' : 'Disabled'}</span>
    </div>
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
    <div className="max-w-5xl space-y-6 animate-fade-in">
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

      <Card title="Keyboard shortcuts" description="Global search, navigation and the shortcuts overlay.">
        <ShortcutsToggle />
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

      <Card title="Security" description="Encryption and hardening for this instance. See the admin guide for production hardening.">
        <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Secret key</dt>
            <dd className="mt-1 text-slate-700 dark:text-slate-300">
              {form.secret_key_source === 'environment'
                ? 'SIA_SECRET_KEY'
                : form.secret_key_source === 'install-file'
                  ? 'Install secret.key file'
                  : 'Not set'}
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Encrypted columns</dt>
            <dd className="mt-1 text-slate-700 dark:text-slate-300">Connector secrets · SMTP · OAuth2</dd>
          </div>
        </dl>
      </Card>

      <LocalizationCard />

      <Card title="Single sign-on" description="Microsoft Entra ID OIDC settings are read from the environment">
        <SSOStatus />
      </Card>

      <EmailCard />

      <RoutingCard />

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

      <SchedulerCard />

      {isAdmin && <ReadinessCard />}

      <Card title="Instance">
        <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Environment</dt>
            <dd className="mt-1"><Badge tone={form.env === 'production' ? 'rose' : 'emerald'}>{form.env}</Badge></dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Database</dt>
            <dd className="mt-1 break-all font-mono text-xs text-slate-700 dark:text-slate-300">{form.database_url_masked}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Version</dt>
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

function SchedulerCard() {
  const { data, loading, error, reload } = useAsync(() => settingsApi.scheduler(), []);
  return (
    <Card
      title="Scheduler"
      description="Background job health. A leased job runs on one worker at a time."
      actions={
        <Button variant="secondary" onClick={() => void reload()} icon={<span className="text-xs">↻</span>}>
          Refresh
        </Button>
      }
    >
      {loading && !data ? (
        <Skeleton className="h-16" />
      ) : error ? (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      ) : data ? (
        <div className="space-y-3">
          <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
            <div>
              <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Status</dt>
              <dd className="mt-1">
                <Badge tone={data.enabled ? 'emerald' : 'slate'} dot testId="scheduler-status">
                  {data.enabled ? 'Enabled' : 'Disabled'}
                </Badge>
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Tick interval</dt>
              <dd className="mt-1 text-slate-700 dark:text-slate-300">{data.tick_seconds}s</dd>
            </div>
          </dl>
          <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800" role="region" aria-label="Scheduler jobs" tabIndex={0}>
            <table className="table-base">
              <thead>
                <tr>
                  <th>Job</th>
                  <th>Last run</th>
                  <th>Duration</th>
                  <th>Holder</th>
                </tr>
              </thead>
              <tbody>
                {data.jobs.map((job) => (
                  <tr key={job.name}>
                    <td className="font-mono text-xs">{job.name}</td>
                    <td>{job.last_run_at ? formatTime(job.last_run_at) : '—'}</td>
                    <td>{job.duration != null ? `${(job.duration * 1000).toFixed(0)}ms` : '—'}</td>
                    <td>{job.holder ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </Card>
  );
}

const READINESS_TONE: Record<string, 'emerald' | 'amber' | 'rose'> = {
  pass: 'emerald',
  warn: 'amber',
  fail: 'rose',
};

function ReadinessCard() {
  const { data, loading, error, reload } = useAsync(() => settingsApi.readiness(), []);
  const counts = (data ?? []).reduce(
    (acc, item) => ({ ...acc, [item.status]: (acc[item.status] ?? 0) + 1 }),
    {} as Record<string, number>,
  );
  return (
    <Card
      title="Production readiness"
      description="Checks for deploying this instance for real. See the admin guide for how to fix each one."
      actions={
        <Button variant="secondary" onClick={() => void reload()} icon={<span className="text-xs">↻</span>}>
          Refresh
        </Button>
      }
    >
      {loading && !data ? (
        <Skeleton className="h-16" />
      ) : error ? (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {(['pass', 'warn', 'fail'] as const).map((status) =>
              counts[status] ? (
                <Badge key={status} tone={READINESS_TONE[status]} dot testId={`readiness-${status}`}>
                  {counts[status]} {status}
                </Badge>
              ) : null,
            )}
          </div>
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {(data ?? []).map((item) => (
              <li key={item.key} className="flex items-start justify-between gap-4 py-2.5">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-slate-900 dark:text-slate-100">{item.label}</p>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{item.detail}</p>
                </div>
                <Badge tone={READINESS_TONE[item.status]} dot>
                  {item.status}
                </Badge>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

const EMAIL_STATUS_LABELS: Record<string, string> = {
  not_configured: 'Not configured',
  disabled: 'Disabled',
  unverified: 'Configured — not verified',
  verified: 'Verified',
  env: 'Configured by environment',
};

function EmailCard() {
  const navigate = useNavigate();
  const [settings, setSettings] = useState<EmailSettings | null>(null);
  const [open, setOpen] = useState(false);
  const { data, loading, error, reload } = useAsync(() => emailApi.settings(), []);
  useEffect(() => {
    if (data) setSettings(data);
  }, [data]);

  const status = settings?.status ?? 'not_configured';
  const tone =
    status === 'verified'
      ? 'emerald'
      : status === 'env'
        ? 'sky'
        : status === 'disabled' || status === 'unverified'
          ? 'amber'
          : 'slate';

  return (
    <Card
      title="Email"
      description="SMTP settings and notification preferences. Certification notifications are delivered by mail."
    >
      {loading && !data ? (
        <Skeleton className="h-16" />
      ) : error ? (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-4">
          <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
            <div>
              <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Status</dt>
              <dd className="mt-1">
                <Badge tone={tone} dot testId="email-status">
                  {EMAIL_STATUS_LABELS[status] ?? status}
                  {status === 'verified' && settings?.verified_at
                    ? ` ${formatDate(settings.verified_at)}`
                    : ''}
                </Badge>
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">From</dt>
              <dd className="mt-1 text-slate-700 dark:text-slate-300">
                {settings?.from_email ?? '—'}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400">Preset</dt>
              <dd className="mt-1 text-slate-700 dark:text-slate-300">{settings?.preset ?? '—'}</dd>
            </div>
          </dl>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setOpen(true)} data-testid="email-configure">
              Configure
            </Button>
            <Button variant="ghost" onClick={() => navigate('/email/log')} data-testid="email-log">
              Delivery log
            </Button>
          </div>
        </div>
      )}
      <EmailSettingsModal
        open={open}
        onClose={() => setOpen(false)}
        onSaved={(saved) => {
          setSettings(saved);
          void reload();
        }}
        onOpenLog={() => {
          setOpen(false);
          navigate('/email/log');
        }}
      />
    </Card>
  );
}
