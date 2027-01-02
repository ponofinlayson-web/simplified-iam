import { useState } from 'react';
import { Download, Plus, RefreshCw } from 'lucide-react';
import { integrationsApi } from '../api';
import type {
  ApiKey,
  ApiKeyCreated,
  ConfigImportReport,
  EventDelivery,
  IngestedEvent,
  IngestionConnector,
  ItsmConfig,
  LaunchLink,
  SyslogSettings,
  Webhook,
} from '../api/types';
import { errorMessage, useAsync } from '../hooks/useAsync';
import {
  Badge,
  Button,
  Card,
  DataTable,
  Field,
  Input,
  Modal,
  Select,
  Tabs,
  Toggle,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';

type TabKey = 'webhooks' | 'keys' | 'syslog' | 'itsm' | 'ingestion' | 'config' | 'links';

const dt = (value: string | null | undefined) => (value ? new Date(value).toLocaleString() : '—');

function deliveryTone(status: string): 'emerald' | 'amber' | 'rose' | 'sky' {
  if (status === 'delivered') return 'emerald';
  if (status === 'exhausted') return 'rose';
  if (status === 'sending') return 'sky';
  return 'amber';
}

// ---------------------------------------------------------------- webhooks

function WebhooksTab() {
  const { toast } = useToast();
  const hooks = useAsync(() => integrationsApi.webhooks());
  const deliveries = useAsync(() => integrationsApi.events({ limit: 20 }));
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: '', url: '', secret: '', events: '*', enabled: true });

  const create = async () => {
    try {
      await integrationsApi.createWebhook({
        name: form.name,
        url: form.url,
        secret: form.secret || null,
        events: form.events
          .split(',')
          .map((pattern) => pattern.trim())
          .filter(Boolean),
        enabled: form.enabled,
      });
      toast('success', 'Webhook created');
      setCreating(false);
      setForm({ name: '', url: '', secret: '', events: '*', enabled: true });
      await hooks.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const remove = async (row: Webhook) => {
    if (!window.confirm(`Delete webhook "${row.name}"?`)) return;
    try {
      await integrationsApi.deleteWebhook(row.id);
      toast('success', 'Webhook deleted');
      await hooks.reload();
      await deliveries.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const test = async (row: Webhook) => {
    try {
      const result = await integrationsApi.testWebhook(row.id);
      toast(result.ok ? 'success' : 'error', result.ok ? 'Test payload delivered' : result.error || 'Test failed');
      await deliveries.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<Webhook>[] = [
    { key: 'name', header: 'Name' },
    { key: 'url', header: 'URL', render: (row) => <span className="break-all text-xs">{row.url}</span> },
    {
      key: 'events',
      header: 'Subscriptions',
      render: (row) => <span className="text-xs">{row.events.length ? row.events.join(', ') : '—'}</span>,
    },
    {
      key: 'enabled',
      header: 'State',
      render: (row) => <Badge tone={row.enabled ? 'emerald' : 'slate'}>{row.enabled ? 'enabled' : 'disabled'}</Badge>,
    },
    {
      key: 'secret',
      header: 'Signing',
      render: (row) => (row.has_secret ? <Badge tone="indigo">HMAC</Badge> : <span className="text-slate-400">—</span>),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button variant="secondary" data-testid={`webhook-test-${row.id}`} onClick={() => void test(row)}>
            Test
          </Button>
          <Button variant="danger" onClick={() => void remove(row)}>
            Delete
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <Card
        title="Webhooks"
        description="Every audit event can notify an external system. Deliveries retry on a 1/5/15/60/240-minute backoff and exhaust after 12 attempts."
        actions={
          <Button data-testid="webhook-new" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
            New webhook
          </Button>
        }
      >
        <DataTable
          columns={columns}
          rows={hooks.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={hooks.loading}
          emptyTitle="No webhooks yet"
          emptyDescription="Create a webhook to stream audit events outward."
        />
      </Card>
      <Card title="Recent deliveries" description="The latest queued deliveries across all webhooks.">
        <DeliveryTable state={deliveries} />
      </Card>
      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="New webhook"
        description="Subscriptions are patterns: an exact action, a domain prefix (remediation.*) or * for everything."
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button onClick={() => void create()} disabled={!form.name || !form.url} data-testid="webhook-save">
              Create webhook
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="webhook-name" />
          </Field>
          <Field label="URL" hint="https only; the SSRF guard applies at delivery time.">
            <Input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} data-testid="webhook-url" />
          </Field>
          <Field label="Subscriptions" hint="Comma-separated patterns, e.g. remediation.*, campaign.launched, *">
            <Input value={form.events} onChange={(e) => setForm({ ...form, events: e.target.value })} data-testid="webhook-events" />
          </Field>
          <Field label="Signing secret" hint="Optional. Sent as X-SIA-Signature: sha256=<hmac>. Stored encrypted.">
            <Input type="password" value={form.secret} onChange={(e) => setForm({ ...form, secret: e.target.value })} />
          </Field>
          <Toggle checked={form.enabled} onChange={(enabled) => setForm({ ...form, enabled })} label="Enabled" />
        </div>
      </Modal>
    </div>
  );
}

function DeliveryTable({ state }: { state: { data: { items: EventDelivery[] } | null; loading: boolean } }) {
  const columns: Column<EventDelivery>[] = [
    { key: 'event_type', header: 'Event' },
    { key: 'webhook_id', header: 'Webhook #' },
    {
      key: 'status',
      header: 'Status',
      render: (row) => <Badge tone={deliveryTone(row.status)}>{row.status}</Badge>,
    },
    { key: 'attempts', header: 'Attempts' },
    {
      key: 'last_error',
      header: 'Last error',
      render: (row) => <span className="text-xs">{row.last_error ?? '—'}</span>,
    },
    { key: 'created_at', header: 'Queued', render: (row) => <span className="text-xs">{dt(row.created_at)}</span> },
  ];
  return (
    <DataTable
      columns={columns}
      rows={state.data?.items ?? []}
      rowKey={(row) => row.id}
      loading={state.loading}
      emptyTitle="No deliveries yet"
      emptyDescription="Matching audit events will appear here."
    />
  );
}

// ---------------------------------------------------------------- API keys

function ApiKeysTab() {
  const { toast } = useToast();
  const keys = useAsync(() => integrationsApi.apiKeys());
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [form, setForm] = useState({ name: '', role: 'auditor', expires_at: '' });

  const create = async () => {
    try {
      const key = await integrationsApi.createApiKey({
        name: form.name,
        role: form.role,
        expires_at: form.expires_at ? new Date(form.expires_at).toISOString() : null,
      });
      setCreating(false);
      setForm({ name: '', role: 'auditor', expires_at: '' });
      setCreated(key);
      await keys.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const revoke = async (row: ApiKey) => {
    if (!window.confirm(`Revoke API key "${row.name}"? Requests with it will stop immediately.`)) return;
    try {
      await integrationsApi.revokeApiKey(row.id);
      toast('success', 'Key revoked');
      await keys.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<ApiKey>[] = [
    { key: 'name', header: 'Name' },
    { key: 'prefix', header: 'Key', render: (row) => <code className="text-xs">{row.prefix}…</code> },
    { key: 'role', header: 'Role', render: (row) => <Badge tone="indigo">{row.role}</Badge> },
    { key: 'username', header: 'Principal', render: (row) => <span className="text-xs">{row.username}</span> },
    {
      key: 'state',
      header: 'State',
      render: (row) =>
        row.revoked_at ? (
          <Badge tone="rose">revoked</Badge>
        ) : row.expires_at && new Date(row.expires_at) < new Date() ? (
          <Badge tone="amber">expired</Badge>
        ) : (
          <Badge tone="emerald">active</Badge>
        ),
    },
    { key: 'last_used_at', header: 'Last used', render: (row) => <span className="text-xs">{dt(row.last_used_at)}</span> },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (row) =>
        row.revoked_at ? null : (
          <Button variant="danger" onClick={() => void revoke(row)}>
            Revoke
          </Button>
        ),
    },
  ];

  return (
    <div className="space-y-6">
      <Card
        title="API keys"
        description="Machine principals: a key carries a real role, so RBAC and audit apply unchanged. The secret is shown exactly once."
        actions={
          <Button data-testid="apikey-new" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
            New API key
          </Button>
        }
      >
        <DataTable
          columns={columns}
          rows={keys.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={keys.loading}
          emptyTitle="No API keys"
          emptyDescription="Create a key for CI, ticketing pollers or other machine integrations."
        />
      </Card>
      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="New API key"
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button onClick={() => void create()} disabled={!form.name} data-testid="apikey-save">
              Create key
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="apikey-name" />
          </Field>
          <Field label="Role" hint="The key acts with this role — least privilege applies.">
            <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} data-testid="apikey-role">
              <option value="auditor">auditor</option>
              <option value="reviewer">reviewer</option>
              <option value="admin">admin</option>
            </Select>
          </Field>
          <Field label="Expires at" hint="Optional expiry, e.g. 2027-12-31T23:59.">
            <Input type="datetime-local" value={form.expires_at} onChange={(e) => setForm({ ...form, expires_at: e.target.value })} />
          </Field>
        </div>
      </Modal>
      <Modal
        open={created !== null}
        onClose={() => setCreated(null)}
        title="API key created"
        description="Copy the secret now — it is not shown again."
        size="lg"
        footer={
          <Button onClick={() => setCreated(null)} data-testid="apikey-secret-done">
            Done
          </Button>
        }
      >
        <code
          className="block break-all rounded-lg bg-slate-100 px-4 py-3 text-sm dark:bg-slate-800"
          data-testid="apikey-secret"
        >
          {created?.secret}
        </code>
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- syslog

const FACILITIES: { value: number; label: string }[] = Array.from({ length: 8 }, (_, index) => ({
  value: 16 + index,
  label: `local${index} (${16 + index})`,
}));

function SyslogTab() {
  const { toast } = useToast();
  const settings = useAsync(() => integrationsApi.syslogSettings());
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [form, setForm] = useState<SyslogSettings | null>(null);
  const current = form ?? settings.data;

  if (settings.loading && !current) return <p className="text-sm text-slate-500">Loading settings…</p>;
  if (!current) return <p className="text-sm text-slate-500">Settings unavailable.</p>;

  const save = async () => {
    setSaving(true);
    try {
      await integrationsApi.updateSyslog({
        enabled: current.enabled,
        host: current.host,
        port: current.port,
        protocol: current.protocol,
        facility: current.facility,
        app_name: current.app_name,
        max_batch: current.max_batch,
      });
      toast('success', 'Syslog settings saved');
      setForm(null);
      await settings.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const testNow = async () => {
    setTesting(true);
    try {
      const result = await integrationsApi.testSyslog();
      toast(result.ok ? 'success' : 'error', result.ok ? 'Test line sent' : result.error || 'Test failed');
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setTesting(false);
    }
  };

  return (
    <Card
      title="Audit export to syslog"
      description={`RFC 5424 lines over UDP or TCP; the sia@48596 element carries the chain hashes. Exported so far: ${current.cursor} entries (cursor).`}
      actions={
        <div className="flex gap-2">
          <Button variant="secondary" loading={testing} onClick={() => void testNow()} data-testid="syslog-test">
            Test
          </Button>
          <Button loading={saving} onClick={() => void save()} data-testid="syslog-save">
            Save
          </Button>
        </div>
      }
    >
      <div className="grid max-w-3xl grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <Toggle checked={current.enabled} onChange={(enabled) => setForm({ ...current, enabled })} label="Enabled" />
        </div>
        <Field label="Host">
          <Input value={current.host ?? ''} onChange={(e) => setForm({ ...current, host: e.target.value || null })} data-testid="syslog-host" />
        </Field>
        <Field label="Port">
          <Input type="number" value={current.port} onChange={(e) => setForm({ ...current, port: Number(e.target.value) })} />
        </Field>
        <Field label="Protocol">
          <Select value={current.protocol} onChange={(e) => setForm({ ...current, protocol: e.target.value as 'udp' | 'tcp' })}>
            <option value="udp">udp</option>
            <option value="tcp">tcp</option>
          </Select>
        </Field>
        <Field label="Facility">
          <Select value={current.facility} onChange={(e) => setForm({ ...current, facility: Number(e.target.value) })}>
            {FACILITIES.map((facility) => (
              <option key={facility.value} value={facility.value}>
                {facility.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="App name">
          <Input value={current.app_name} onChange={(e) => setForm({ ...current, app_name: e.target.value })} />
        </Field>
        <Field label="Max batch">
          <Input type="number" value={current.max_batch} onChange={(e) => setForm({ ...current, max_batch: Number(e.target.value) })} />
        </Field>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- ITSM

function ItsmTab() {
  const { toast } = useToast();
  const configs = useAsync(() => integrationsApi.itsmConfigs());
  const [editing, setEditing] = useState<ItsmConfig | 'new' | null>(null);
  const initial = {
    name: '',
    kind: 'servicenow',
    base_url: '',
    username: '',
    credential: '',
    table: 'incident',
    project: '',
    issue_type: 'Task',
    verify_tls: true,
    enabled: false,
    sync_on_create: true,
  };
  const [form, setForm] = useState(initial);

  const open = (row: ItsmConfig | 'new') => {
    setForm(
      row === 'new'
        ? initial
        : {
            name: row.name,
            kind: row.kind,
            base_url: row.base_url,
            username: row.username ?? '',
            credential: '',
            table: row.table,
            project: row.project ?? '',
            issue_type: row.issue_type,
            verify_tls: row.verify_tls,
            enabled: row.enabled,
            sync_on_create: row.sync_on_create,
          },
    );
    setEditing(row);
  };

  const save = async () => {
    const payload = {
      name: form.name,
      kind: form.kind,
      base_url: form.base_url,
      username: form.username || null,
      ...(form.credential ? { credential: form.credential } : {}),
      table: form.table,
      project: form.project || null,
      issue_type: form.issue_type,
      verify_tls: form.verify_tls,
      enabled: form.enabled,
      sync_on_create: form.sync_on_create,
    };
    try {
      if (editing === 'new') await integrationsApi.createItsmConfig(payload);
      else if (editing) await integrationsApi.updateItsmConfig(editing.id, payload);
      toast('success', 'ITSM connection saved');
      setEditing(null);
      await configs.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const testConnection = async (row: ItsmConfig) => {
    try {
      const result = await integrationsApi.testItsmConfig(row.id);
      toast(result.ok ? 'success' : 'error', result.ok ? 'Connection OK' : result.error || 'Connection failed');
      await configs.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const remove = async (row: ItsmConfig) => {
    if (!window.confirm(`Delete ITSM connection "${row.name}"?`)) return;
    try {
      await integrationsApi.deleteItsmConfig(row.id);
      toast('success', 'Connection deleted');
      await configs.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<ItsmConfig>[] = [
    { key: 'name', header: 'Name' },
    { key: 'kind', header: 'Kind', render: (row) => <Badge tone="violet">{row.kind}</Badge> },
    { key: 'base_url', header: 'Base URL', render: (row) => <span className="break-all text-xs">{row.base_url}</span> },
    {
      key: 'enabled',
      header: 'State',
      render: (row) => <Badge tone={row.enabled ? 'emerald' : 'slate'}>{row.enabled ? 'enabled' : 'disabled'}</Badge>,
    },
    {
      key: 'last_test',
      header: 'Last test',
      render: (row) =>
        row.last_test_ok === null || row.last_test_ok === undefined ? (
          '—'
        ) : (
          <Badge tone={row.last_test_ok ? 'emerald' : 'rose'}>{row.last_test_ok ? 'ok' : 'failed'}</Badge>
        ),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => void testConnection(row)}>
            Test
          </Button>
          <Button variant="secondary" onClick={() => open(row)}>
            Edit
          </Button>
          <Button variant="danger" onClick={() => void remove(row)}>
            Delete
          </Button>
        </div>
      ),
    },
  ];

  const isJira = form.kind === 'jira';

  return (
    <div className="space-y-6">
      <Card
        title="ServiceNow / Jira sync"
        description="Task transitions push create/close to the ticket system. Remote status is refreshed for visibility only — a SIA task is still closed by a technician."
        actions={
          <Button data-testid="itsm-new" icon={<Plus className="h-4 w-4" />} onClick={() => open('new')}>
            New connection
          </Button>
        }
      >
        <DataTable
          columns={columns}
          rows={configs.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={configs.loading}
          emptyTitle="No ITSM connection"
          emptyDescription="Configure ServiceNow or Jira to sync remediation tasks outward."
        />
      </Card>
      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing === 'new' ? 'New ITSM connection' : 'Edit ITSM connection'}
        description="The credential is stored encrypted; leaving it blank on edit keeps the existing one."
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button onClick={() => void save()} disabled={!form.name || !form.base_url} data-testid="itsm-save">
              Save
            </Button>
          </div>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="itsm-name" />
          </Field>
          <Field label="Kind">
            <Select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="servicenow">ServiceNow</option>
              <option value="jira">Jira</option>
            </Select>
          </Field>
          <div className="col-span-2">
            <Field label="Base URL" hint="https; the SSRF guard applies.">
              <Input value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} data-testid="itsm-url" />
            </Field>
          </div>
          <Field label="Username">
            <Input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
          </Field>
          <Field label="Credential" hint={editing === 'new' ? 'Password / API token.' : 'Leave blank to keep.'}>
            <Input type="password" value={form.credential} onChange={(e) => setForm({ ...form, credential: e.target.value })} />
          </Field>
          {isJira ? (
            <>
              <Field label="Project key">
                <Input value={form.project} onChange={(e) => setForm({ ...form, project: e.target.value })} />
              </Field>
              <Field label="Issue type">
                <Input value={form.issue_type} onChange={(e) => setForm({ ...form, issue_type: e.target.value })} />
              </Field>
            </>
          ) : (
            <Field label="Table">
              <Input value={form.table} onChange={(e) => setForm({ ...form, table: e.target.value })} />
            </Field>
          )}
          <div className="col-span-2 flex flex-wrap gap-6">
            <Toggle checked={form.enabled} onChange={(enabled) => setForm({ ...form, enabled })} label="Enabled" />
            <Toggle checked={form.sync_on_create} onChange={(sync) => setForm({ ...form, sync_on_create: sync })} label="Sync on task create" />
            <Toggle checked={form.verify_tls} onChange={(verify) => setForm({ ...form, verify_tls: verify })} label="Verify TLS" />
          </div>
        </div>
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- ingestion

const CONNECTOR_KINDS = [
  { value: 'entra_signins', label: 'Entra sign-in logs' },
  { value: 'cloudtrail', label: 'AWS CloudTrail' },
  { value: 'okta', label: 'Okta system log' },
];

function IngestionTab() {
  const { toast } = useToast();
  const connectors = useAsync(() => integrationsApi.connectors());
  const events = useAsync(() => integrationsApi.ingestedEvents({ limit: 20 }));
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    name: '',
    kind: 'entra_signins',
    interval_minutes: 15,
    domain: '',
    region: 'us-east-1',
    tenant_id: '',
    client_id: '',
    client_secret: '',
    access_key_id: '',
    secret_access_key: '',
    token: '',
  });

  const credentialOf = (): Record<string, string> => {
    if (form.kind === 'entra_signins')
      return { tenant_id: form.tenant_id, client_id: form.client_id, client_secret: form.client_secret };
    if (form.kind === 'cloudtrail')
      return { access_key_id: form.access_key_id, secret_access_key: form.secret_access_key };
    return { token: form.token };
  };

  const create = async () => {
    try {
      await integrationsApi.createConnector({
        name: form.name,
        kind: form.kind,
        interval_minutes: form.interval_minutes,
        config: form.kind === 'cloudtrail' ? { region: form.region } : { domain: form.domain },
        credential: credentialOf(),
      });
      toast('success', 'Connector created — the scheduler pulls on its interval');
      setCreating(false);
      await connectors.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const pull = async (row: IngestionConnector) => {
    try {
      const result = await integrationsApi.pullConnector(row.id);
      if (result.error) toast('error', `Pull failed: ${result.error}`);
      else toast('success', `Pulled ${result.fetched} events (${result.inserted} new, ${result.duplicates} duplicates)`);
      await Promise.all([connectors.reload(), events.reload()]);
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const remove = async (row: IngestionConnector) => {
    if (!window.confirm(`Delete connector "${row.name}" and its ingested events?`)) return;
    try {
      await integrationsApi.deleteConnector(row.id);
      toast('success', 'Connector deleted');
      await connectors.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<IngestionConnector>[] = [
    { key: 'name', header: 'Name' },
    { key: 'kind', header: 'Kind', render: (row) => <Badge tone="sky">{row.kind}</Badge> },
    {
      key: 'enabled',
      header: 'State',
      render: (row) => <Badge tone={row.enabled ? 'emerald' : 'slate'}>{row.enabled ? 'enabled' : 'disabled'}</Badge>,
    },
    { key: 'interval', header: 'Interval', render: (row) => `${row.interval_minutes} min` },
    { key: 'last_pulled_at', header: 'Last pull', render: (row) => <span className="text-xs">{dt(row.last_pulled_at)}</span> },
    {
      key: 'last_error',
      header: 'Last error',
      render: (row) => <span className="text-xs">{row.last_error ?? '—'}</span>,
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button variant="secondary" data-testid={`connector-pull-${row.id}`} onClick={() => void pull(row)}>
            Pull now
          </Button>
          <Button variant="danger" onClick={() => void remove(row)}>
            Delete
          </Button>
        </div>
      ),
    },
  ];

  const eventColumns: Column<IngestedEvent>[] = [
    { key: 'occurred_at', header: 'Occurred', render: (row) => <span className="text-xs">{dt(row.occurred_at)}</span> },
    { key: 'connector_name', header: 'Connector' },
    { key: 'actor', header: 'Actor' },
    { key: 'action', header: 'Action' },
    { key: 'target', header: 'Target', render: (row) => <span className="text-xs">{row.target ?? '—'}</span> },
    { key: 'actor_ip', header: 'IP', render: (row) => <span className="text-xs">{row.actor_ip ?? '—'}</span> },
  ];

  return (
    <div className="space-y-6">
      <Card
        title="Audit-log ingestion"
        description="Vendor sign-in / audit logs, normalized and deduped per connector. The first pull looks back 15 minutes, never the whole history."
        actions={
          <Button data-testid="connector-new" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
            New connector
          </Button>
        }
      >
        <DataTable
          columns={columns}
          rows={connectors.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={connectors.loading}
          emptyTitle="No connectors"
          emptyDescription="Point one at Entra, CloudTrail or Okta to ingest their audit logs."
        />
      </Card>
      <Card
        title="Ingested events"
        description="The latest normalized vendor events."
        actions={
          <Button variant="secondary" icon={<RefreshCw className="h-4 w-4" />} onClick={() => void events.reload()}>
            Refresh
          </Button>
        }
      >
        <DataTable
          columns={eventColumns}
          rows={events.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={events.loading}
          emptyTitle="No events ingested yet"
        />
      </Card>
      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="New ingestion connector"
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button onClick={() => void create()} disabled={!form.name} data-testid="connector-save">
              Create connector
            </Button>
          </div>
        }
      >
        <div className="grid grid-cols-2 gap-4">
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="connector-name" />
          </Field>
          <Field label="Kind">
            <Select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              {CONNECTOR_KINDS.map((kind) => (
                <option key={kind.value} value={kind.value}>
                  {kind.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Interval (minutes)" hint="Minimum 5.">
            <Input
              type="number"
              value={form.interval_minutes}
              onChange={(e) => setForm({ ...form, interval_minutes: Number(e.target.value) })}
            />
          </Field>
          {form.kind === 'entra_signins' ? (
            <>
              <Field label="Tenant ID">
                <Input value={form.tenant_id} onChange={(e) => setForm({ ...form, tenant_id: e.target.value })} />
              </Field>
              <Field label="Client ID">
                <Input value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
              </Field>
              <Field label="Client secret">
                <Input type="password" value={form.client_secret} onChange={(e) => setForm({ ...form, client_secret: e.target.value })} />
              </Field>
            </>
          ) : form.kind === 'cloudtrail' ? (
            <>
              <Field label="Access key ID">
                <Input value={form.access_key_id} onChange={(e) => setForm({ ...form, access_key_id: e.target.value })} />
              </Field>
              <Field label="Secret access key">
                <Input
                  type="password"
                  value={form.secret_access_key}
                  onChange={(e) => setForm({ ...form, secret_access_key: e.target.value })}
                />
              </Field>
              <Field label="Region">
                <Input value={form.region} onChange={(e) => setForm({ ...form, region: e.target.value })} />
              </Field>
            </>
          ) : (
            <Field label="Okta domain" hint="e.g. https://example.okta.com">
              <Input value={form.domain} onChange={(e) => setForm({ ...form, domain: e.target.value })} />
            </Field>
          )}
          {form.kind === 'okta' ? (
            <Field label="SSWS token">
              <Input type="password" value={form.token} onChange={(e) => setForm({ ...form, token: e.target.value })} />
            </Field>
          ) : null}
        </div>
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- config transfer

function ConfigTab() {
  const { toast } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [dryRun, setDryRun] = useState(true);
  const [overwrite, setOverwrite] = useState(false);
  const [running, setRunning] = useState(false);
  const [report, setReport] = useState<ConfigImportReport | null>(null);

  const exportConfig = async () => {
    try {
      const envelope = await integrationsApi.exportConfig();
      const blob = new Blob([JSON.stringify(envelope, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'simplified-iam-config.json';
      anchor.click();
      URL.revokeObjectURL(url);
      toast('success', 'Configuration exported — secrets are never included');
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const runImport = async () => {
    if (!file) return;
    setRunning(true);
    try {
      const parsed = JSON.parse(await file.text()) as { schema_version: number; data: Record<string, unknown> };
      const result = await integrationsApi.importConfig({
        schema_version: parsed.schema_version,
        data: parsed.data,
        dry_run: dryRun,
        overwrite,
      });
      setReport(result);
      toast('success', dryRun ? 'Dry run complete — nothing was written' : 'Import applied');
    } catch (err) {
      toast('error', errorMessage(err));
    } finally {
      setRunning(false);
    }
  };

  const sections = report ? Object.entries(report.sections) : [];

  return (
    <div className="space-y-6">
      <Card
        title="Export"
        description="Sources, notification rules, routing, automation rules, webhooks, syslog, ITSM, ingestion and launch links. Secrets are never exported."
        actions={
          <Button icon={<Download className="h-4 w-4" />} onClick={() => void exportConfig()} data-testid="config-export">
            Export configuration
          </Button>
        }
      />
      <Card title="Import" description="Dry run reports what would change without writing. Import only creates missing rows unless overwrite is set.">
        <div className="space-y-4">
          <input
            type="file"
            accept="application/json"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            data-testid="config-import-file"
          />
          <div className="flex flex-wrap gap-6">
            <Toggle checked={dryRun} onChange={setDryRun} label="Dry run" />
            <Toggle checked={overwrite} onChange={setOverwrite} label="Overwrite existing" />
          </div>
          <Button onClick={() => void runImport()} loading={running} disabled={!file} data-testid="config-import-run">
            Run import
          </Button>
          {report ? (
            <table className="mt-2 w-full text-sm">
              <thead>
                <tr className="text-left text-xs uppercase text-slate-500">
                  <th className="py-1">Section</th>
                  <th className="py-1">Created</th>
                  <th className="py-1">Updated</th>
                  <th className="py-1">Skipped</th>
                </tr>
              </thead>
              <tbody>
                {sections.map(([name, counts]) => (
                  <tr key={name} className="border-t border-slate-100 dark:border-slate-800">
                    <td className="py-1">{name}</td>
                    <td className="py-1">{counts.created}</td>
                    <td className="py-1">{counts.updated}</td>
                    <td className="py-1">{counts.skipped}</td>
                  </tr>
                ))}
                <tr className="border-t border-slate-200 font-medium dark:border-slate-700">
                  <td className="py-1">Total {report.dry_run ? '(dry run)' : ''}</td>
                  <td className="py-1">{report.totals.created}</td>
                  <td className="py-1">{report.totals.updated}</td>
                  <td className="py-1">{report.totals.skipped}</td>
                </tr>
              </tbody>
            </table>
          ) : null}
        </div>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- launch links

function LinksTab() {
  const { toast } = useToast();
  const links = useAsync(() => integrationsApi.launchLinks());
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: '', url: '', description: '' });

  const create = async () => {
    try {
      await integrationsApi.createLaunchLink({ name: form.name, url: form.url, description: form.description || null });
      toast('success', 'Launch link created');
      setCreating(false);
      setForm({ name: '', url: '', description: '' });
      await links.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const launch = async (row: LaunchLink) => {
    try {
      const result = await integrationsApi.launch(row.id);
      window.open(result.url, '_blank', 'noopener');
      await links.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const remove = async (row: LaunchLink) => {
    if (!window.confirm(`Delete launch link "${row.name}"?`)) return;
    try {
      await integrationsApi.deleteLaunchLink(row.id);
      toast('success', 'Launch link deleted');
      await links.reload();
    } catch (err) {
      toast('error', errorMessage(err));
    }
  };

  const columns: Column<LaunchLink>[] = [
    { key: 'name', header: 'Name' },
    { key: 'url', header: 'URL', render: (row) => <span className="break-all text-xs">{row.url}</span> },
    { key: 'launch_count', header: 'Launches' },
    { key: 'last_launched_at', header: 'Last launched', render: (row) => <span className="text-xs">{dt(row.last_launched_at)}</span> },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (row) => (
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => void launch(row)}>
            Launch
          </Button>
          <Button variant="danger" onClick={() => void remove(row)}>
            Delete
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <Card
        title="Launch links"
        description="Operational URLs with a recorded audit trail: every launch logs who, when and from which IP."
        actions={
          <Button data-testid="link-new" icon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>
            New launch link
          </Button>
        }
      >
        <DataTable
          columns={columns}
          rows={links.data?.items ?? []}
          rowKey={(row) => row.id}
          loading={links.loading}
          emptyTitle="No launch links"
          emptyDescription="Record runbooks, consoles and tickets so their use is auditable."
        />
      </Card>
      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="New launch link"
        size="lg"
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button onClick={() => void create()} disabled={!form.name || !form.url} data-testid="link-save">
              Create
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          <Field label="Name">
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="link-name" />
          </Field>
          <Field label="URL" hint="http(s) only — opened in a new tab, never fetched by the server.">
            <Input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} data-testid="link-url" />
          </Field>
          <Field label="Description">
            <Input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </Field>
        </div>
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- page

export function Integrations() {
  const [tab, setTab] = useState<TabKey>('webhooks');
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-slate-900 dark:text-slate-50" data-testid="integrations-title">
          Integrations
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Webhooks, API keys, syslog export, ITSM sync, ingestion connectors, configuration transfer and launch links.
        </p>
      </div>
      <Tabs
        tabs={[
          { key: 'webhooks', label: 'Webhooks' },
          { key: 'keys', label: 'API keys' },
          { key: 'syslog', label: 'Syslog' },
          { key: 'itsm', label: 'ITSM sync' },
          { key: 'ingestion', label: 'Ingestion' },
          { key: 'config', label: 'Config transfer' },
          { key: 'links', label: 'Launch links' },
        ]}
        defaultTab="webhooks"
        onChange={setTab}
      />
      {tab === 'webhooks' && <WebhooksTab />}
      {tab === 'keys' && <ApiKeysTab />}
      {tab === 'syslog' && <SyslogTab />}
      {tab === 'itsm' && <ItsmTab />}
      {tab === 'ingestion' && <IngestionTab />}
      {tab === 'config' && <ConfigTab />}
      {tab === 'links' && <LinksTab />}
    </div>
  );
}
