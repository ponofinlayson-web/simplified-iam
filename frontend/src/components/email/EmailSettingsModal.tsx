import { useEffect, useMemo, useState } from 'react';
import { emailApi } from '../../api';
import type {
  EmailNotificationSettings,
  EmailPreset,
  EmailSettings,
  EmailSettingsPayload,
  EmailTestConnectionResult,
} from '../../api/types';
import { useAsync } from '../../hooks/useAsync';
import { errorMessage } from '../../hooks/useAsync';
import { ReminderPolicyPanel, TemplatePanel } from '../notifications/NotificationPolicyPanels';
import { NotificationRulesPanel } from '../notifications/NotificationRulesPanel';
import { BrandingPanel } from '../notifications/BrandingPanel';
import { formatDateTime } from '../../utils/format';
import {
  Badge,
  Button,
  Field,
  Input,
  Modal,
  Select,
  Skeleton,
  Tabs,
  Textarea,
  Toggle,
  useToast,
} from '../ui';

const SECURITY_OPTIONS: { value: string; label: string; help: string }[] = [
  {
    value: 'none',
    label: 'None (plain SMTP)',
    help: 'No encryption. Use only for a trusted relay on a private network or a local sink.',
  },
  {
    value: 'starttls',
    label: 'STARTTLS',
    help: 'Start in plain, then upgrade to TLS after connecting (port 587 usually).',
  },
  {
    value: 'ssl',
    label: 'SSL / TLS',
    help: 'TLS from the first byte (implicit TLS, port 465 usually).',
  },
];

const AUTH_OPTIONS: { value: string; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'password', label: 'Username and password' },
  { value: 'oauth2_client', label: 'OAuth2 client credentials' },
];

const STEP_LABELS: Record<string, string> = {
  resolve: 'DNS',
  connect: 'Connect',
  tls: 'TLS',
  starttls: 'STARTTLS',
  auth: 'Authenticate',
  quit: 'Close',
};

function formatDate(value: string | null) {
  if (!value) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : formatDateTime(parsed);
}

function initialForm(settings: EmailSettings | null): EmailSettingsPayload {
  return {
    enabled: settings?.enabled ?? false,
    preset: settings?.preset ?? 'custom',
    host: settings?.host ?? '',
    port: settings?.port ?? null,
    security: settings?.security ?? 'none',
    auth: settings?.auth ?? 'none',
    username: settings?.username ?? '',
    secret: null,
    oauth2_tenant: settings?.oauth2_tenant ?? '',
    oauth2_client_id: settings?.oauth2_client_id ?? '',
    oauth2_client_secret: null,
    oauth2_scope: settings?.oauth2_scope ?? '',
    oauth2_token_url: settings?.oauth2_token_url ?? '',
    from_email: settings?.from_email ?? '',
    from_name: settings?.from_name ?? '',
    reply_to: settings?.reply_to ?? '',
    envelope_from: settings?.envelope_from ?? '',
    helo_hostname: settings?.helo_hostname ?? '',
    timeout_seconds: settings?.timeout_seconds ?? 15,
    verify_tls: settings?.verify_tls ?? true,
    tls_ca_pem: null,
    headers: settings?.headers ?? {},
    dev_sink: settings?.dev_sink ?? 'none',
  };
}

interface Draft extends EmailSettingsPayload {
  headerRows: { key: string; value: string }[];
}

function toDraft(form: EmailSettingsPayload): Draft {
  const headerRows = Object.entries(form.headers ?? {}).map(([key, value]) => ({ key, value }));
  return { ...form, headerRows: headerRows.length ? headerRows : [{ key: '', value: '' }] };
}

function fromDraft(draft: Draft): EmailSettingsPayload {
  const headers: Record<string, string> = {};
  for (const row of draft.headerRows) {
    if (row.key.trim()) headers[row.key.trim()] = row.value;
  }
  const { headerRows: _rows, ...rest } = draft;
  return { ...rest, headers };
}

function isDirty(a: EmailSettingsPayload, b: EmailSettingsPayload) {
  const keys = Object.keys(a) as (keyof EmailSettingsPayload)[];
  return keys.some((key) => String(a[key] ?? '') !== String(b[key] ?? ''));
}

function statusTone(status: string): 'slate' | 'emerald' | 'amber' | 'sky' {
  if (status === 'verified') return 'emerald';
  if (status === 'env') return 'sky';
  if (status === 'disabled' || status === 'unverified') return 'amber';
  return 'slate';
}

function SecretField({
  label,
  stored,
  value,
  onChange,
  show,
  onToggle,
  disabled,
  testId,
}: {
  label: string;
  stored: boolean;
  value: string;
  onChange: (value: string) => void;
  show: boolean;
  onToggle: () => void;
  disabled?: boolean;
  testId?: string;
}) {
  return (
    <Field
      label={label}
      hint={stored && !value ? 'A secret is stored. Enter a new one to replace it.' : undefined}
    >
      <div className="flex gap-2">
        <Input
          type={show ? 'text' : 'password'}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          disabled={disabled}
          autoComplete="new-password"
          data-testid={testId}
        />
        <Button variant="ghost" onClick={onToggle} disabled={disabled}>
          {show ? 'Hide' : 'Show'}
        </Button>
      </div>
    </Field>
  );
}

export function EmailSettingsModal({
  open,
  onClose,
  onSaved,
  onTested,
  onOpenLog,
}: {
  open: boolean;
  onClose: () => void;
  onSaved?: (settings: EmailSettings | null) => void;
  onTested?: () => void;
  onOpenLog?: () => void;
}) {  const { toast } = useToast();
  const { data: presets } = useAsync(() => emailApi.presets(), [], { enabled: open });
  const [settings, setSettings] = useState<EmailSettings | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [baseline, setBaseline] = useState<EmailSettingsPayload | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showSecret, setShowSecret] = useState(false);
  const [showClientSecret, setShowClientSecret] = useState(false);
  const [testRecipient, setTestRecipient] = useState('');
  const [testResult, setTestResult] = useState<EmailTestConnectionResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [sending, setSending] = useState(false);
  const [sentMessage, setSentMessage] = useState<{ id: number; status: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyError, setBusyError] = useState<string | null>(null);
  const [tab, setTab] = useState<'connection' | 'notifications' | 'reminders' | 'templates' | 'rules' | 'branding'>(
    'connection',
  );
  const [notifications, setNotifications] = useState<EmailNotificationSettings | null>(null);
  const [savingNotifications, setSavingNotifications] = useState(false);

  const load = async () => {
    const [loaded, notificationSettings] = await Promise.all([
      emailApi.settings(),
      emailApi.notificationSettings(),
    ]);
    setSettings(loaded);
    setNotifications(notificationSettings);
    const form = initialForm(loaded);
    setDraft(toDraft(form));
    setBaseline(form);
  };

  const saveNotifications = async () => {
    if (!notifications) return;
    setSavingNotifications(true);
    setBusyError(null);
    try {
      const saved = await emailApi.saveNotificationSettings(notifications);
      setNotifications(saved);
      toast('success', 'Notification settings saved', 'The change was recorded in the audit log.');
    } catch (err) {
      setBusyError(errorMessage(err));
    } finally {
      setSavingNotifications(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    setTestResult(null);
    setSentMessage(null);
    setBusyError(null);
    setTestRecipient('');
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const dirty = useMemo(
    () => Boolean(draft && baseline && isDirty(baseline, fromDraft(draft))),
    [draft, baseline],
  );

  const requestClose = () => {
    if (dirty && !window.confirm('Discard unsaved email settings?')) return;
    onClose();
  };

  if (!draft) return null;

  const patch = (changes: Partial<Draft>) => setDraft({ ...draft, ...changes });

  const applyPreset = (code: string) => {
    const preset: EmailPreset | undefined = presets?.find((item) => item.code === code);
    setDraft({
      ...draft,
      preset: code,
      host: preset?.host ?? '',
      port: preset?.port ?? null,
      security: preset?.security ?? 'none',
      auth: preset?.auth ?? 'none',
      username: preset?.username_hint ?? '',
    });
  };

  const payload = fromDraft(draft);

  const runTest = async () => {
    setTesting(true);
    setBusyError(null);
    setTestResult(null);
    try {
      const result = await emailApi.testConnection(payload);
      setTestResult(result);
      // A passing test stamps verified_at on the stored config; refresh the card badge.
      if (result.ok) onTested?.();
    } catch (err) {
      setBusyError(errorMessage(err));
    } finally {
      setTesting(false);
    }
  };

  const sendTest = async () => {
    setSending(true);
    setBusyError(null);
    setSentMessage(null);
    try {
      const result = await emailApi.testMessage(testRecipient);
      setSentMessage({ id: result.id, status: result.status });
      toast('success', 'Test message queued', `Message #${result.id} — see the delivery log.`);
    } catch (err) {
      setBusyError(errorMessage(err));
    } finally {
      setSending(false);
    }
  };

  const save = async () => {
    setSaving(true);
    setBusyError(null);
    if (payload.verify_tls === false) {
      const ok = window.confirm(
        'TLS verification is off. The connection can be intercepted. Save anyway?',
      );
      if (!ok) {
        setSaving(false);
        return;
      }
    }
    try {
      const saved = await emailApi.saveSettings(payload);
      toast('success', 'Email settings saved', 'The change was recorded in the audit log.');
      onSaved?.(saved);
      // The modal stays open now; the saved payload becomes the new clean baseline so
      // Cancel right after a save does not prompt "Discard unsaved email settings?".
      setBaseline(payload);
    } catch (err) {
      setBusyError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const resetToEnvironment = async () => {
    const ok = window.confirm(
      'Forget the saved email configuration and hand control back to the environment? ' +
        'If no SIA_SMTP_* variables are set, email will be unconfigured.',
    );
    if (!ok) return;
    setBusyError(null);
    try {
      const result = await emailApi.resetSettings();
      toast(
        'success',
        'Email configuration reset',
        result.reset
          ? 'The saved configuration was removed; the environment is in charge again.'
          : 'There was nothing to reset.',
      );
      onSaved?.(null);
      onClose();
    } catch (err) {
      setBusyError(errorMessage(err));
    }
  };

  const readonly = Boolean(settings && !settings.can_edit);

  return (
    <Modal
      open={open}
      title="Email settings"
      description="One place for any SMTP setup — presets only pre-fill; every field stays editable."
      onClose={requestClose}
      size="xl"
      footer={
        <>
          {onOpenLog ? (
            <Button variant="ghost" onClick={onOpenLog} data-testid="email-open-log">
              Delivery log
            </Button>
          ) : null}
          <Button variant="ghost" onClick={requestClose}>
            Cancel
          </Button>
          <Button
            variant="secondary"
            onClick={runTest}
            loading={testing}
            disabled={readonly}
            data-testid="email-test-connection"
          >
            Test connection
          </Button>
          <Button
            variant="primary"
            onClick={save}
            loading={saving}
            disabled={readonly}
            data-testid="email-save"
          >
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        {/* The modal body is the scroller and the Connection tab is taller than it: a sticky
            tab strip keeps the tab in view while the fields scroll under it. A sticky box
            sticks at the scroller's padding edge, 20 px below its top: `top-0` leaves that
            band showing the fields that scrolled past. `-top-5` pins the strip's box at the
            scroller's top edge and `pt-5` keeps the tabs where they were. */}
        <div className="sticky -top-5 z-10 -mt-5 bg-white pt-5 dark:bg-slate-900">
          <Tabs
            tabs={[
              { key: 'connection', label: 'Connection' },
              { key: 'notifications', label: 'Notifications' },
              { key: 'reminders', label: 'Reminders & escalation' },
              { key: 'templates', label: 'Message templates' },
              { key: 'rules', label: 'Notification rules' },
              { key: 'branding', label: 'Branding' },
            ]}
            defaultTab={tab}
            onChange={(key) => setTab(key)}
          />
        </div>
        {tab === 'reminders' ? (
          <ReminderPolicyPanel />
        ) : null}
        {tab === 'templates' ? (
          <TemplatePanel />
        ) : null}
        {tab === 'rules' ? (
          <NotificationRulesPanel />
        ) : null}
        {tab === 'branding' ? (
          <BrandingPanel />
        ) : null}
        {tab === 'notifications' ? (
          <NotificationsPanel
            settings={notifications}
            onChange={setNotifications}
            onSave={saveNotifications}
            saving={savingNotifications}
            error={busyError}
          />
        ) : tab === 'connection' ? (
        <>
        {settings?.source === 'env' ? (
          <p className="rounded-md bg-sky-50 px-3 py-2 text-sm text-sky-900 dark:bg-sky-500/10 dark:text-sky-200">
            Configured by the environment; change the deployment to edit. Test connection and a
            test message still work.
          </p>
        ) : null}
        {busyError ? <p className="text-sm text-rose-600 dark:text-rose-400">{busyError}</p> : null}

        <Field
          label="Provider"
          hint={
            presets?.find((item) => item.code === draft.preset)?.note ??
            'Presets pre-fill the connection fields; nothing is locked.'
          }
        >
          <Select
            value={draft.preset}
            onChange={(event) => applyPreset(event.target.value)}
            disabled={readonly}
            data-testid="email-preset"
          >
            {[...(presets ?? [])]
              .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0))
              .map((preset) => (
                <option key={preset.code} value={preset.code}>
                  {preset.label}
                </option>
              ))}
          </Select>
          {presets?.find((item) => item.code === draft.preset)?.docs_url ? (
            <a
              href={presets.find((item) => item.code === draft.preset)?.docs_url ?? '#'}
              target="_blank"
              rel="noreferrer"
              className="mt-1 inline-block text-xs text-indigo-600 hover:underline dark:text-indigo-400"
            >
              Vendor documentation ↗
            </a>
          ) : null}
        </Field>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <Field label="SMTP host">
            <Input
              value={draft.host ?? ''}
              onChange={(event) => patch({ host: event.target.value })}
              disabled={readonly}
              data-testid="email-host"
            />
          </Field>
          <Field label="Port">
            <Input
              type="number"
              min={1}
              max={65535}
              value={draft.port ?? ''}
              onChange={(event) =>
                patch({ port: event.target.value ? Number(event.target.value) : null })
              }
              disabled={readonly}
              data-testid="email-port"
            />
          </Field>
          <Field
            label="Connection security"
            hint={
              SECURITY_OPTIONS.find((option) => option.value === draft.security)?.help ??
              'How the connection to the server is encrypted.'
            }
          >
            <Select
              value={draft.security}
              onChange={(event) => patch({ security: event.target.value })}
              disabled={readonly}
              data-testid="email-security"
            >
              {SECURITY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>

        <Field label="Authentication">
          <Select
            value={draft.auth}
            onChange={(event) => patch({ auth: event.target.value })}
            disabled={readonly}
            data-testid="email-auth"
          >
            {AUTH_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </Field>

        {draft.auth === 'password' ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Username">
              <Input
                value={draft.username ?? ''}
                onChange={(event) => patch({ username: event.target.value })}
                disabled={readonly}
                autoComplete="off"
                data-testid="email-username"
              />
            </Field>
            <SecretField
              label="Password"
              stored={Boolean(settings?.has_secret)}
              value={draft.secret ?? ''}
              onChange={(value) => patch({ secret: value })}
              show={showSecret}
              onToggle={() => setShowSecret((value) => !value)}
              disabled={readonly}
              testId="email-secret"
            />
          </div>
        ) : null}

        {draft.auth === 'oauth2_client' ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Tenant ID / domain">
              <Input
                value={draft.oauth2_tenant ?? ''}
                onChange={(event) => patch({ oauth2_tenant: event.target.value })}
                disabled={readonly}
                data-testid="email-oauth-tenant"
              />
            </Field>
            <Field label="Client ID">
              <Input
                value={draft.oauth2_client_id ?? ''}
                onChange={(event) => patch({ oauth2_client_id: event.target.value })}
                disabled={readonly}
                data-testid="email-oauth-client-id"
              />
            </Field>
            <SecretField
              label="Client secret"
              stored={Boolean(settings?.has_oauth2_client_secret)}
              value={draft.oauth2_client_secret ?? ''}
              onChange={(value) => patch({ oauth2_client_secret: value })}
              show={showClientSecret}
              onToggle={() => setShowClientSecret((value) => !value)}
              disabled={readonly}
              testId="email-oauth-client-secret"
            />
            <Field label="Token URL" hint="Defaults to the Microsoft v2.0 endpoint for the tenant">
              <Input
                value={draft.oauth2_token_url ?? ''}
                onChange={(event) => patch({ oauth2_token_url: event.target.value })}
                disabled={readonly}
                data-testid="email-oauth-token-url"
              />
            </Field>
            <Field label="Scope">
              <Input
                value={draft.oauth2_scope ?? ''}
                onChange={(event) => patch({ oauth2_scope: event.target.value })}
                disabled={readonly}
              />
            </Field>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="From address">
            <Input
              type="email"
              value={draft.from_email ?? ''}
              onChange={(event) => patch({ from_email: event.target.value })}
              disabled={readonly}
              data-testid="email-from"
            />
          </Field>
          <Field label="From name">
            <Input
              value={draft.from_name ?? ''}
              onChange={(event) => patch({ from_name: event.target.value })}
              disabled={readonly}
            />
          </Field>
          <Field label="Reply-To">
            <Input
              type="email"
              value={draft.reply_to ?? ''}
              onChange={(event) => patch({ reply_to: event.target.value })}
              disabled={readonly}
            />
          </Field>
          <Field label="Enabled">
            <Toggle
              checked={draft.enabled}
              onChange={(checked) => patch({ enabled: checked })}
              label="Send email"
              disabled={readonly}
            />
          </Field>
        </div>

        <div>
          <button
            type="button"
            onClick={() => setShowAdvanced((value) => !value)}
            className="text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400"
            data-testid="email-advanced-toggle"
          >
            {showAdvanced ? 'Hide' : 'Show'} advanced settings
          </button>
          {showAdvanced ? (
            <div className="mt-4 space-y-4 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                    Verify TLS certificate
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Always on for public providers. Turn off only for a self-signed relay you trust.
                  </p>
                </div>
                <Toggle
                  checked={draft.verify_tls}
                  onChange={(checked) => patch({ verify_tls: checked })}
                  label="Verify TLS certificate"
                  disabled={readonly}
                />
              </div>
              {!draft.verify_tls ? (
                <p
                  className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-500/10 dark:text-amber-200"
                  data-testid="email-tls-warning"
                >
                  TLS verification is off: the connection can be intercepted. Only do this for a
                  relay with a self-signed certificate you trust.
                </p>
              ) : null}
              <Field
                label="Custom CA certificate (PEM)"
                hint={
                  settings?.has_tls_ca ? 'A CA is stored; paste a new one to replace it.' : undefined
                }
              >
                <Textarea
                  rows={4}
                  value={draft.tls_ca_pem ?? ''}
                  onChange={(event) => patch({ tls_ca_pem: event.target.value || null })}
                  disabled={readonly}
                  placeholder="-----BEGIN CERTIFICATE-----"
                  data-testid="email-ca-pem"
                />
              </Field>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="HELO hostname">
                  <Input
                    value={draft.helo_hostname ?? ''}
                    onChange={(event) => patch({ helo_hostname: event.target.value })}
                    disabled={readonly}
                  />
                </Field>
                <Field label="Timeout (seconds)">
                  <Input
                    type="number"
                    min={1}
                    max={300}
                    value={draft.timeout_seconds}
                    onChange={(event) =>
                      patch({ timeout_seconds: Number(event.target.value) })
                    }
                    disabled={readonly}
                  />
                </Field>
              </div>
              <Field label="Envelope From (return path)">
                <Input
                  value={draft.envelope_from ?? ''}
                  onChange={(event) => patch({ envelope_from: event.target.value })}
                  disabled={readonly}
                />
              </Field>
              <div>
                <p className="label">Extra headers</p>
                <div className="space-y-2">
                  {draft.headerRows.map((row, index) => (
                    <div key={index} className="flex gap-2">
                      <Input
                        placeholder="X-Header-Name"
                        value={row.key}
                        onChange={(event) => {
                          const rows = [...draft.headerRows];
                          rows[index] = { ...row, key: event.target.value };
                          patch({ headerRows: rows });
                        }}
                        disabled={readonly}
                      />
                      <Input
                        placeholder="value"
                        value={row.value}
                        onChange={(event) => {
                          const rows = [...draft.headerRows];
                          rows[index] = { ...row, value: event.target.value };
                          patch({ headerRows: rows });
                        }}
                        disabled={readonly}
                      />
                      <Button
                        variant="ghost"
                        onClick={() =>
                          patch({ headerRows: draft.headerRows.filter((_, i) => i !== index) })
                        }
                        disabled={readonly}
                        aria-label="Remove header"
                      >
                        ✕
                      </Button>
                    </div>
                  ))}
                </div>
                <Button
                  variant="ghost"
                  onClick={() =>
                    patch({ headerRows: [...draft.headerRows, { key: '', value: '' }] })
                  }
                  disabled={readonly}
                >
                  + Add header
                </Button>
              </div>
              <Field
                label="Development sink"
                hint="Outbox-only queues mail without sending it."
              >
                <Select
                  value={draft.dev_sink}
                  onChange={(event) => patch({ dev_sink: event.target.value })}
                  disabled={readonly}
                  data-testid="email-dev-sink"
                >
                  <option value="none">None — send normally</option>
                  <option value="outbox_only">Outbox only (never send)</option>
                </Select>
              </Field>
              {settings?.source === 'db' ? (
                <div className="flex items-start justify-between gap-4 border-t border-slate-200 pt-4 dark:border-slate-800">
                  <div>
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                      Saved configuration
                    </p>
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      Remove it to let the deployment's SIA_SMTP_* variables take effect again.
                    </p>
                  </div>
                  <Button variant="danger" onClick={resetToEnvironment} data-testid="email-reset">
                    Reset to environment
                  </Button>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
          <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
            Send a test email
          </p>
          <div className="mt-2 flex gap-2">
            <Input
              type="email"
              placeholder="you@example.com"
              value={testRecipient}
              onChange={(event) => setTestRecipient(event.target.value)}
              data-testid="email-test-recipient"
            />
            <Button
              variant="secondary"
              onClick={sendTest}
              loading={sending}
              disabled={!testRecipient}
              data-testid="email-send-test"
            >
              Send test email
            </Button>
          </div>
          {sentMessage ? (
            <p
              className="mt-2 text-sm text-slate-600 dark:text-slate-400"
              data-testid="email-test-sent"
            >
              Message #{sentMessage.id} is{' '}
              <Badge tone={sentMessage.status === 'sent' ? 'emerald' : 'amber'}>
                {sentMessage.status}
              </Badge>
              .
            </p>
          ) : null}
          {testResult ? (
            <div className="mt-4" data-testid="email-test-result">
              <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                Connection test: {testResult.ok ? 'passed' : 'failed'}
              </p>
              <ul className="mt-2 space-y-1">
                {testResult.steps.map((step) => (
                  <li key={step.step} className="flex items-start gap-2 text-sm">
                    <span
                      className={
                        step.ok
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : 'text-rose-600 dark:text-rose-400'
                      }
                    >
                      {step.ok ? '✓' : '✕'}
                    </span>
                    <span className="text-slate-700 dark:text-slate-300">
                      <span className="font-medium">{STEP_LABELS[step.step] ?? step.step}</span>
                      {' — '}
                      {step.detail}
                    </span>
                  </li>
                ))}
              </ul>
              {!testResult.ok ? (
                <p className="mt-2 text-sm text-rose-600 dark:text-rose-400">
                  {testResult.message ?? 'The connection test failed.'}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
          <span>
            Status:{' '}
            <Badge tone={statusTone(settings?.status ?? '')} testId="email-status-badge">
              {settings?.status ?? 'unknown'}
            </Badge>
          </span>
          <span>Updated {formatDate(settings?.updated_at ?? null) ?? '—'}</span>
        </div>
        </>
        ) : null}
      </div>
    </Modal>
  );
}

const NOTIFICATION_TOGGLES: { key: keyof EmailNotificationSettings; label: string; hint: string }[] = [
  { key: 'campaign_launched', label: 'Campaign launched', hint: 'One mail per reviewer when a campaign starts.' },
  { key: 'campaign_reminder', label: 'Campaign reminders', hint: 'N days before the due date, with the pending count.' },
  { key: 'campaign_overdue', label: 'Campaign overdue', hint: 'To the reviewer on the first scheduler tick after the deadline.' },
  { key: 'campaign_completed', label: 'Campaign completed', hint: 'Statistics and a link, to the campaign creator.' },
  { key: 'campaign_cancelled', label: 'Campaign cancelled', hint: 'To the campaign creator.' },
  { key: 'sync_failed_alert', label: 'Sync failed alert', hint: 'To admins when a scheduled aggregation run fails.' },
  { key: 'overdue_escalate_to_admins', label: 'Escalate overdue to admins', hint: 'Admins receive the overdue mail too, once per campaign.' },
];

function NotificationsPanel({
  settings,
  onChange,
  onSave,
  saving,
  error,
}: {
  settings: EmailNotificationSettings | null;
  onChange: (settings: EmailNotificationSettings) => void;
  onSave: () => void;
  saving: boolean;
  error: string | null;
}) {
  const [days, setDays] = useState<string>('');
  useEffect(() => {
    setDays((settings?.reminder_days_before ?? []).join(', '));
  }, [settings]);
  if (!settings) return <Skeleton className="h-40" />;
  return (
    <div className="space-y-5" data-testid="email-notifications-panel">
      {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}
      <div className="space-y-3">
        {NOTIFICATION_TOGGLES.map((toggle) => (
          <div key={toggle.key} className="flex items-start justify-between gap-4">
            <div>
              <p className="text-sm font-medium text-slate-800 dark:text-slate-200">{toggle.label}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">{toggle.hint}</p>
            </div>
            <Toggle
              checked={Boolean(settings[toggle.key])}
              onChange={(checked) => onChange({ ...settings, [toggle.key]: checked })}
              label={toggle.label}
            />
          </div>
        ))}
      </div>
      <Field
        label="Reminder days"
        hint="Comma-separated days before the due date, e.g. 7, 3, 1. Duplicates are removed."
      >
        <Input
          value={days}
          onChange={(event) => setDays(event.target.value)}
          onBlur={() => {
            const parsed = days
              .split(/[,\s]+/)
              .map((item) => Number(item))
              .filter((item) => Number.isFinite(item) && item >= 1 && item <= 365);
            onChange({ ...settings, reminder_days_before: [...new Set(parsed)].sort((a, b) => b - a) });
          }}
          data-testid="email-reminder-days"
        />
      </Field>
      <div className="flex justify-end">
        <Button onClick={onSave} loading={saving} data-testid="email-save-notifications">
          Save notification settings
        </Button>
      </div>
    </div>
  );
}
