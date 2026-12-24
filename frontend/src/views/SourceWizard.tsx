import { useCallback, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  FileSpreadsheet,
  Globe,
  KeyRound,
  Network,
  Upload,
  Webhook,
  XCircle,
} from 'lucide-react';
import { sourcesApi } from '../api';
import type { CorrelationCriterion, FileMapping, PreviewRecord } from '../api/types';
import {
  EntraConnectionFields,
  buildEntraConfig,
  initialEntraState,
} from '../components/entra/EntraConnection';
import {
  WebApiConnectionFields,
  WebApiSchemaFields,
  buildWebApiConfig,
  initialWebApiState,
  validateWebApiConnection,
  validateWebApiSchema,
  webApiSecret,
} from '../components/webapi/WebApiConnection';
import {
  LdapConnectionFields,
  LdapEncryptionBadge,
  LdapSchemaFields,
  buildLdapConfig,
  initialLdapState,
} from '../components/ldap/LdapConnection';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, Field, Input, Select, Toggle, useToast } from '../components/ui';

const STEPS = ['Type', 'Connection', 'Schema & mapping', 'Correlation', 'Review & test'] as const;
type StepIndex = 0 | 1 | 2 | 3 | 4;

const SOURCE_TYPES = [
  { value: 'delimited_file', label: 'Delimited file', description: 'CSV, TSV or XLSX upload', icon: FileSpreadsheet, enabled: true },
  { value: 'ldap', label: 'LDAP / Active Directory', description: 'Sync users and groups, sign in with directory passwords', icon: Network, enabled: true },
  { value: 'entra', label: 'Microsoft Entra ID', description: 'Sync users, groups and app roles from Microsoft Graph', icon: Globe, enabled: true },
  { value: 'web_api', label: 'Web API', description: 'Any REST API with JSON responses', icon: Webhook, enabled: true },
];

const ACCOUNT_FIELDS: { key: keyof FileMapping; label: string; required?: boolean }[] = [
  { key: 'native_id', label: 'Native ID', required: true },
  { key: 'account_name', label: 'Account name' },
  { key: 'display_name', label: 'Display name' },
  { key: 'email', label: 'Email' },
  { key: 'manager', label: 'Manager' },
  { key: 'department', label: 'Department' },
  { key: 'title', label: 'Title' },
  { key: 'location', label: 'Location' },
];

const IDENTITY_ATTRS = ['username', 'email', 'display_name', 'first_name', 'last_name', 'department', 'title', 'location'];

const WEB_API_AUTH_LABELS: Record<string, string> = {
  none: 'none',
  basic: 'basic',
  bearer: 'bearer token',
  api_key: 'API key header',
  oauth2_client_credentials: 'OAuth2 client credentials',
};

function StepDots({ current }: { current: StepIndex }) {
  return (
    <ol className="flex items-center">
      {STEPS.map((step, index) => {
        const state = index < current ? 'done' : index === current ? 'active' : 'todo';
        return (
          <li key={step} className="flex items-center">
            {index > 0 ? <div className={`mx-2 h-px w-8 sm:w-12 ${index <= current ? 'bg-indigo-500' : 'bg-slate-300 dark:bg-slate-700'}`} /> : null}
            <div className="flex flex-col items-center gap-1.5">
              <span
                className={`flex h-8 w-8 items-center justify-center rounded-full text-sm font-semibold transition-colors ${
                  state === 'done'
                    ? 'bg-indigo-600 text-white'
                    : state === 'active'
                      ? 'border-2 border-indigo-600 text-indigo-600 dark:border-indigo-400 dark:text-indigo-400'
                      : 'border border-slate-300 text-slate-400 dark:border-slate-700'
                }`}
              >
                {state === 'done' ? <Check className="h-4 w-4" /> : index + 1}
              </span>
              <span className={`hidden text-[11px] font-medium sm:block ${state === 'active' ? 'text-indigo-600 dark:text-indigo-400' : 'text-slate-500 dark:text-slate-400'}`}>
                {step}
              </span>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function StepPanel({ step, title, description, children }: { step: number; title: string; description: string; children: ReactNode }) {
  return (
    <Card>
      <div className="mb-6">
        <p className="text-xs font-semibold uppercase tracking-wider text-indigo-600 dark:text-indigo-400">Step {step + 1} of 5</p>
        <h2 className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-50">{title}</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{description}</p>
      </div>
      {children}
    </Card>
  );
}

export function SourceWizard() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { toast } = useToast();
  const [step, setStep] = useState<StepIndex>(0);
  const [sourceType, setSourceType] = useState('delimited_file');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [delimiter, setDelimiter] = useState(',');
  const [hasHeader, setHasHeader] = useState(true);
  const [encoding, setEncoding] = useState('utf-8');
  const [multiValueSep, setMultiValueSep] = useState(';');
  const [isAuthoritative, setIsAuthoritative] = useState(true);
  const [syncInterval, setSyncInterval] = useState('');
  const [deleteGuard, setDeleteGuard] = useState(10);

  const [file, setFile] = useState<File | null>(null);
  const [detected, setDetected] = useState<{ columns: string[]; row_count: number } | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [entitlementColumns, setEntitlementColumns] = useState<string[]>([]);
  const [criteria, setCriteria] = useState<CorrelationCriterion[]>([{ account_attr: 'email', identity_attr: 'email', ignore_case: true }]);

  const [ldap, setLdap] = useState(initialLdapState);
  const [entra, setEntra] = useState(initialEntraState);
  const [webApi, setWebApi] = useState(initialWebApiState);
  const [webApiPreviewRows, setWebApiPreviewRows] = useState<PreviewRecord[]>([]);

  const [previewing, setPreviewing] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const isAdmin = user?.role === 'admin';
  const columns = detected?.columns ?? [];
  const isLdap = sourceType === 'ldap';
  const isEntra = sourceType === 'entra';
  const isWebApi = sourceType === 'web_api';

  const canNext = useMemo(() => {
    switch (step) {
      case 0:
        return Boolean(sourceType);
      case 1:
        if (isLdap) {
          return Boolean(name.trim() && ldap.host.trim() && ldap.bindDn.trim() && ldap.bindPassword && ldap.baseDn.trim());
        }
        if (isEntra) {
          return Boolean(name.trim() && entra.tenantId.trim() && entra.clientId.trim() && entra.clientSecret);
        }
        if (isWebApi) {
          return Boolean(name.trim() && webApi.baseUrl.trim() && webApi.accountsEndpoint.trim());
        }
        return name.trim().length > 0 && (file !== null || columns.length > 0);
      case 2:
        if (isLdap || isEntra) return true;
        if (isWebApi) return Boolean(webApi.fieldMap.native_id?.trim());
        return Boolean(mapping.native_id) && columns.length > 0;
      case 3:
        return criteria.every((criterion) => criterion.account_attr && criterion.identity_attr);
      default:
        return true;
    }
  }, [step, sourceType, name, columns.length, file, mapping.native_id, criteria, isLdap, isEntra, isWebApi, ldap, entra, webApi]);

  const validateStep = useCallback((): boolean => {
    const errors: Record<string, string> = {};
    if (step === 1) {
      if (!name.trim()) errors.name = 'Name is required';
      if (isLdap) {
        if (!ldap.host.trim()) errors.host = 'Directory host is required';
        if (!ldap.bindDn.trim()) errors.bindDn = 'Service account DN is required';
        // Mirrors the backend rule: no anonymous/empty simple binds, ever.
        if (!ldap.bindPassword) errors.bindPassword = 'Bind password is required';
        if (!ldap.baseDn.trim()) errors.baseDn = 'Base DN is required';
        // The URL is derived from the encryption select, so start_tls + ldaps cannot both be
        // picked here; this guards against a hand-edited connector_config reaching the wizard.
        const built = buildLdapConfig(ldap);
        if (built.start_tls && built.url?.startsWith('ldaps://')) {
          errors.encryption = 'StartTLS cannot be combined with LDAPS';
        }
      } else if (isEntra) {
        if (!entra.tenantId.trim()) errors.tenantId = 'Tenant ID is required';
        if (!entra.clientId.trim()) errors.clientId = 'Application (client) ID is required';
        if (!entra.clientSecret) errors.clientSecret = 'Client secret is required';
        const pageSize = Number(entra.pageSize);
        if (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > 999) {
          errors.pageSize = 'Page size must be between 1 and 999';
        }
      } else if (isWebApi) {
        Object.assign(errors, validateWebApiConnection(webApi));
      } else if (!file && columns.length === 0) {
        errors.file = 'Upload a sample file to detect columns';
      }
    }
    if (step === 2 && !isLdap && !isEntra) {
      if (isWebApi) {
        Object.assign(errors, validateWebApiSchema(webApi));
      } else if (!mapping.native_id) {
        errors.native_id = 'Map a column to Native ID';
      }
    }
    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  }, [step, name, file, columns.length, mapping.native_id, isLdap, isEntra, isWebApi, ldap, entra, webApi]);

  const buildConfig = useCallback((): Record<string, unknown> => {
    if (isLdap) return buildLdapConfig(ldap) as unknown as Record<string, unknown>;
    if (isEntra) return buildEntraConfig(entra);
    if (isWebApi) return buildWebApiConfig(webApi) as unknown as Record<string, unknown>;
    const fileMapping: Record<string, unknown> = {};
    for (const [key, column] of Object.entries(mapping)) {
      if (column) fileMapping[key] = column;
    }
    fileMapping.entitlements = entitlementColumns;
    return {
      delimiter,
      has_header: hasHeader,
      encoding,
      skip_lines: 0,
      comment_char: '#',
      multi_value_sep: multiValueSep,
      columns,
      mapping: fileMapping,
    };
  }, [mapping, entitlementColumns, delimiter, hasHeader, encoding, multiValueSep, columns, isLdap, isEntra, isWebApi, ldap, entra, webApi]);

  const runPreview = async (selected: File) => {
    setPreviewing(true);
    setError(null);
    try {
      const result = await sourcesApi.detectColumns(selected);
      const detected = result.columns;
      setDetected({ columns: detected, row_count: result.row_count });
      const guess = (candidates: string[]): string | undefined =>
        detected.find((column) => candidates.includes(column.toLowerCase()));
      setMapping({
        native_id: guess(['id', 'native_id', 'employee_id', 'employeeid']) ?? detected[0] ?? '',
        account_name: guess(['account_name', 'username', 'login', 'name']) ?? '',
        display_name: guess(['display_name', 'fullname', 'full_name', 'name']) ?? '',
        email: guess(['email', 'mail', 'email_address']) ?? '',
        manager: guess(['manager', 'manager_email', 'manageremail']) ?? '',
        department: guess(['department', 'dept']) ?? '',
        title: guess(['title', 'job_title', 'jobtitle']) ?? '',
        location: guess(['location', 'office', 'site']) ?? '',
      });
      const groups = detected.find((column) =>
        ['groups', 'group', 'roles', 'entitlements', 'memberof'].includes(column.toLowerCase()),
      );
      setEntitlementColumns(groups ? [groups] : []);
      if (detected.includes('email')) {
        setCriteria([{ account_attr: 'email', identity_attr: 'email', ignore_case: true }]);
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPreviewing(false);
    }
  };

  const next = () => {
    if (!validateStep()) return;
    if (step === 1 && file && !detected) {
      void runPreview(file);
    }
    setStep((current) => Math.min(4, current + 1) as StepIndex);
  };

  const back = () => {
    setError(null);
    setStep((current) => Math.max(0, current - 1) as StepIndex);
  };

  const runTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      if (isLdap) {
        const result = await sourcesApi.validateConfig('ldap', buildConfig(), ldap.bindPassword);
        const parts = [result.message];
        if (result.encryption) parts.push(`encryption=${result.encryption}`);
        if (result.tls_verify === false) parts.push('TLS verification disabled');
        setTestResult({ ok: true, message: parts.join(' · ') });
      } else if (isEntra) {
        const result = await sourcesApi.validateConfig('entra', buildConfig(), entra.clientSecret);
        const parts = [result.message];
        if (result.tenant_id) parts.push(`tenant=${result.tenant_id}`);
        setTestResult({ ok: true, message: parts.join(' · ') });
      } else if (isWebApi) {
        // The Web API test *is* the preview: it fetches page 1 with the secret and returns the
        // mapped rows, so the admin sees exactly what a sync would ingest.
        const result = await sourcesApi.previewWebApi(
          buildConfig(),
          webApiSecret(webApi),
        );
        setWebApiPreviewRows(result.sample ?? []);
        setTestResult({ ok: true, message: result.message });
      } else {
        const result = await sourcesApi.validateConfig('delimited_file', buildConfig());
        setTestResult({ ok: true, message: result.message || 'Configuration is valid' });
      }
    } catch (err) {
      setTestResult({ ok: false, message: errorMessage(err) });
    } finally {
      setTesting(false);
    }
  };

  const finish = async () => {
    setCreating(true);
    setError(null);
    try {
      const source = await sourcesApi.create({
        name: name.trim(),
        description: description.trim() || null,
        source_type: sourceType,
        is_authoritative: isAuthoritative,
        is_active: true,
        connector_config: buildConfig(),
        ...(isLdap ? { connector_secret: ldap.bindPassword } : {}),
        ...(isEntra ? { connector_secret: entra.clientSecret } : {}),
        ...(isWebApi ? { connector_secret: webApiSecret(webApi) } : {}),
        correlation_config: criteria,
        sync_interval_minutes: syncInterval ? Number(syncInterval) : null,
        delete_guard_percent: deleteGuard,
      });
      if (isLdap || isEntra || isWebApi) {
        await sourcesApi.sync(source.id);
      }
      if (file && !isLdap && !isEntra && !isWebApi) {
        await sourcesApi.upload(source.id, file);
      }
      toast(
        'success',
        'Source created',
        isLdap || isEntra
          ? 'First sync started from the directory.'
          : isWebApi
            ? 'First sync started from the API.'
            : file
              ? 'First sync started from the uploaded file.'
              : 'You can upload a file from the source page.',
      );
      navigate(`/sources/${source.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6 animate-fade-in">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">New source</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Connect a system and map its accounts into identities.</p>
        </div>
        <StepDots current={step} />
      </div>

      {error ? (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300" role="alert">
          {error}
        </div>
      ) : null}

      {step === 0 ? (
        <StepPanel step={0} title="Choose a source type" description="Delimited files, LDAP / Active Directory, Microsoft Entra ID and generic Web APIs are available now.">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {SOURCE_TYPES.map((type) => {
              const Icon = type.icon;
              const selected = sourceType === type.value;
              return (
                <button
                  key={type.value}
                  type="button"
                  disabled={!type.enabled}
                  onClick={() => setSourceType(type.value)}
                  className={`rounded-xl border p-4 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                    selected
                      ? type.value === 'web_api'
                        ? 'border-teal-500 bg-teal-50 ring-2 ring-teal-500/20 dark:border-teal-400 dark:bg-teal-500/10'
                        : 'border-indigo-500 bg-indigo-50 ring-2 ring-indigo-500/20 dark:border-indigo-400 dark:bg-indigo-500/10'
                      : 'border-slate-200 hover:border-slate-300 dark:border-slate-800 dark:hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <Icon
                      className={`h-6 w-6 ${
                        selected
                          ? type.value === 'web_api'
                            ? 'text-teal-600 dark:text-teal-400'
                            : 'text-indigo-600 dark:text-indigo-400'
                          : 'text-slate-400'
                      }`}
                    />
                    {selected ? (
                      <CheckCircle2
                        className={`h-5 w-5 ${
                          type.value === 'web_api' ? 'text-teal-600 dark:text-teal-400' : 'text-indigo-600 dark:text-indigo-400'
                        }`}
                      />
                    ) : null}
                  </div>
                  <p className="mt-3 text-sm font-semibold text-slate-900 dark:text-slate-100">{type.label}</p>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{type.description}</p>
                </button>
              );
            })}
          </div>
        </StepPanel>
      ) : null}

      {step === 1 ? (
        isLdap ? (
          <StepPanel step={1} title="Directory connection" description="Point at the LDAP or Active Directory server with a read-only service account.">
            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Source name" error={fieldErrors.name}>
                  <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Corporate directory" autoFocus />
                </Field>
                <Field label="Sync interval (minutes)" hint="Leave empty for manual only">
                  <Input type="number" min={5} value={syncInterval} onChange={(event) => setSyncInterval(event.target.value)} placeholder="e.g. 60" />
                </Field>
                <Field label="Description" className="sm:col-span-2">
                  <Input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Users and groups from AD" />
                </Field>
              </div>
              <LdapConnectionFields
                state={ldap}
                errors={fieldErrors}
                onChange={(patch) => setLdap((current) => ({ ...current, ...patch }))}
              />
            </div>
          </StepPanel>
        ) : isEntra ? (
          <StepPanel step={1} title="Microsoft Entra ID" description="Register an application in the tenant, grant it Graph permissions and paste its credentials.">
            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Source name" error={fieldErrors.name}>
                  <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Contoso production tenant" autoFocus />
                </Field>
                <Field label="Sync interval (minutes)" hint="Leave empty for manual only">
                  <Input type="number" min={5} value={syncInterval} onChange={(event) => setSyncInterval(event.target.value)} placeholder="e.g. 60" />
                </Field>
                <Field label="Description" className="sm:col-span-2">
                  <Input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Users, groups and app roles from Entra" />
                </Field>
              </div>
              <EntraConnectionFields
                state={entra}
                errors={fieldErrors}
                onChange={(patch) => setEntra((current) => ({ ...current, ...patch }))}
              />
            </div>
          </StepPanel>
        ) : isWebApi ? (
          <StepPanel
            step={1}
            title="API connection"
            description="Point at a REST API that returns JSON, choose how to authenticate and how to page."
          >
            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Source name" error={fieldErrors.name}>
                  <Input
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="SaaS user directory"
                    autoFocus
                  />
                </Field>
                <Field label="Sync interval (minutes)" hint="Leave empty for manual only">
                  <Input
                    type="number"
                    min={5}
                    value={syncInterval}
                    onChange={(event) => setSyncInterval(event.target.value)}
                    placeholder="e.g. 60"
                  />
                </Field>
                <Field label="Description" className="sm:col-span-2">
                  <Input
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    placeholder="Users and roles from the SaaS admin API"
                  />
                </Field>
              </div>
              <WebApiConnectionFields
                state={webApi}
                errors={fieldErrors}
                onChange={(patch) => setWebApi((current) => ({ ...current, ...patch }))}
              />
            </div>
          </StepPanel>
        ) : (
          <StepPanel step={1} title="Connection & file" description="Name the source and upload a sample file so we can detect its columns.">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field label="Source name" error={fieldErrors.name}>
                <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Corporate HR feed" autoFocus />
              </Field>
              <Field label="Sync interval (minutes)" hint="Leave empty for manual only">
                <Input type="number" min={5} value={syncInterval} onChange={(event) => setSyncInterval(event.target.value)} placeholder="e.g. 60" />
              </Field>
              <Field label="Description" className="sm:col-span-2">
                <Input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Nightly export from HR" />
              </Field>
              <Field label="Delimiter">
                <Select value={delimiter} onChange={(event) => setDelimiter(event.target.value)}>
                  <option value=",">Comma (,)</option>
                  <option value=";">Semicolon (;)</option>
                  <option value={'\t'}>Tab</option>
                  <option value="|">Pipe (|)</option>
                </Select>
              </Field>
              <Field label="Encoding">
                <Select value={encoding} onChange={(event) => setEncoding(event.target.value)}>
                  <option value="utf-8">UTF-8</option>
                  <option value="utf-8-sig">UTF-8 with BOM</option>
                  <option value="latin-1">Latin-1</option>
                  <option value="cp1252">Windows-1252</option>
                </Select>
              </Field>
              <Field label="Multi-value separator" hint="For entitlement columns with several values">
                <Input value={multiValueSep} maxLength={1} onChange={(event) => setMultiValueSep(event.target.value)} />
              </Field>
              <Field label="First row is a header">
                <div className="flex h-[38px] items-center">
                  <Toggle checked={hasHeader} onChange={setHasHeader} label="First row is a header" />
                </div>
              </Field>
              <Field label="Sample file" error={fieldErrors.file} className="sm:col-span-2">
                <label className="flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 px-6 py-8 text-center transition-colors hover:border-indigo-400 hover:bg-indigo-50/40 dark:border-slate-700 dark:hover:border-indigo-500 dark:hover:bg-indigo-500/5">
                  <Upload className="h-6 w-6 text-slate-400" />
                  <span className="mt-2 text-sm font-medium text-slate-700 dark:text-slate-200">
                    {file ? file.name : 'Click to choose a CSV, TSV or XLSX file'}
                  </span>
                  <span className="text-xs text-slate-500 dark:text-slate-400">Up to 50 MB</span>
                  <input
                    type="file"
                    accept=".csv,.tsv,.txt,.xlsx"
                    className="sr-only"
                    onChange={(event) => {
                      const selected = event.target.files?.[0] ?? null;
                      setFile(selected);
                      setDetected(null);
                      if (selected) void runPreview(selected);
                    }}
                  />
                </label>
              </Field>
              {previewing ? <p className="text-sm text-slate-500 sm:col-span-2">Detecting columns…</p> : null}
              {detected ? (
                <div className="sm:col-span-2">
                  <Badge tone="emerald" dot>
                    {detected.row_count} rows · {detected.columns.length} columns detected
                  </Badge>
                </div>
              ) : null}
            </div>
        </StepPanel>
        )
      ) : null}

      {step === 2 ? (
        isLdap ? (
          <StepPanel step={2} title="Accounts & entitlements" description="Choose which LDAP attributes become account fields and group memberships.">
            <LdapSchemaFields state={ldap} onChange={(patch) => setLdap((current) => ({ ...current, ...patch }))} />
          </StepPanel>
        ) : isWebApi ? (
          <StepPanel
            step={2}
            title="Records & mapping"
            description="Extract the account records from each response and map their fields."
          >
            <WebApiSchemaFields
              state={webApi}
              errors={fieldErrors}
              onChange={(patch) => setWebApi((current) => ({ ...current, ...patch }))}
            />
          </StepPanel>
        ) : isEntra ? (
          <StepPanel step={2} title="Accounts & entitlements" description="Entra accounts come from Graph with a fixed field mapping.">
            <div className="space-y-5 text-sm text-slate-600 dark:text-slate-400">
              <p>
                Users are read from <code className="font-mono text-xs">GET /users</code> and mapped as follows — no file mapping is needed.
              </p>
              <dl className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
                {[
                  ['id', 'Native ID'],
                  ['userPrincipalName', 'Account name'],
                  ['mail', 'Email'],
                  ['displayName', 'Display name'],
                  ['givenName', 'First name'],
                  ['surname', 'Last name'],
                  ['jobTitle', 'Title'],
                  ['department', 'Department'],
                  ['officeLocation', 'Location'],
                  ['accountEnabled', 'Active flag'],
                ].map(([graphField, accountField]) => (
                  <div key={graphField} className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-800">
                    <dt className="font-mono text-xs text-slate-700 dark:text-slate-300">{graphField}</dt>
                    <dd className="text-xs">{accountField}</dd>
                  </div>
                ))}
              </dl>
              <div className="rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-900">
                <p className="font-medium text-slate-700 dark:text-slate-300">Entitlements</p>
                <p className="mt-1">
                  Groups become <span className="font-medium">group</span> entitlements with the group id and type in their attributes.
                  App role assignments become <span className="font-medium">app_role</span> entitlements, resolved to{' '}
                  <span className="font-medium">Application: Role</span> names.
                </p>
              </div>
            </div>
          </StepPanel>
        ) : (
          <StepPanel step={2} title="Schema & mapping" description="Map file columns to account fields and pick which columns carry entitlements.">
            <div className="space-y-6">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {ACCOUNT_FIELDS.map((field) => (
                  <Field key={field.key} label={field.label} error={field.key === 'native_id' ? fieldErrors.native_id : undefined}>
                    <Select
                      value={mapping[field.key] ?? ''}
                      onChange={(event) => setMapping((current) => ({ ...current, [field.key]: event.target.value }))}
                    >
                      <option value="">— not mapped —</option>
                      {columns.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </Select>
                  </Field>
                ))}
              </div>
              <div>
                <p className="label">Entitlement columns</p>
                <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">Multi-valued columns are split on “{multiValueSep}”.</p>
                <div className="flex flex-wrap gap-2">
                  {columns.map((column) => {
                    const selected = entitlementColumns.includes(column);
                    return (
                      <button
                        key={column}
                        type="button"
                        onClick={() =>
                          setEntitlementColumns((current) =>
                            current.includes(column) ? current.filter((item) => item !== column) : [...current, column],
                          )
                        }
                        className={`rounded-full border px-3 py-1.5 text-sm ${
                          selected
                            ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:border-indigo-400 dark:bg-indigo-500/10 dark:text-indigo-300'
                            : 'border-slate-300 text-slate-600 hover:border-slate-400 dark:border-slate-700 dark:text-slate-300'
                        }`}
                      >
                        {column}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
        </StepPanel>
        )
      ) : null}

      {step === 3 ? (
        <StepPanel step={3} title="Correlation" description="Rules are evaluated top-down; the first match links the account to an identity.">
          <div className="space-y-3">
            {criteria.map((criterion, index) => (
              <div key={index} className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <div className="text-xs font-semibold text-slate-400">#{index + 1}</div>
                <Field label="Account attribute" className="min-w-[160px] flex-1">
                  <Select
                    value={criterion.account_attr}
                    onChange={(event) =>
                      setCriteria((current) =>
                        current.map((item, i) => (i === index ? { ...item, account_attr: event.target.value } : item)),
                      )
                    }
                  >
                    {(isLdap
                      ? [...new Set(['email', 'account_name', 'native_id', ldap.accountAttr])]
                      : isWebApi
                        ? ['email', 'account_name', 'native_id']
                        : [...new Set([...Object.values(mapping).filter(Boolean), 'email', 'account_name', 'native_id'])]
                    ).map((column) => (
                      <option key={column} value={column}>
                        {column}
                      </option>
                    ))}
                  </Select>
                </Field>
                <ArrowRight className="mb-2.5 h-4 w-4 shrink-0 text-slate-400" />
                <Field label="Identity attribute" className="min-w-[160px] flex-1">
                  <Select
                    value={criterion.identity_attr}
                    onChange={(event) =>
                      setCriteria((current) =>
                        current.map((item, i) => (i === index ? { ...item, identity_attr: event.target.value } : item)),
                      )
                    }
                  >
                    {IDENTITY_ATTRS.map((attr) => (
                      <option key={attr} value={attr}>
                        {attr}
                      </option>
                    ))}
                  </Select>
                </Field>
                <label className="mb-2.5 flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                  <Toggle
                    checked={criterion.ignore_case}
                    onChange={(checked) =>
                      setCriteria((current) => current.map((item, i) => (i === index ? { ...item, ignore_case: checked } : item)))
                    }
                    label="Ignore case"
                  />
                  Ignore case
                </label>
                <div className="mb-2.5 flex gap-1">
                  <Button variant="ghost" onClick={() => setCriteria((current) => current.filter((_, i) => i !== index))} aria-label="Remove rule">
                    <XCircle className="h-4 w-4" />
                  </Button>
                </div>
              </div>
            ))}
            <div className="flex gap-2">
              <Button
                variant="secondary"
                icon={<KeyRound className="h-4 w-4" />}
                onClick={() => setCriteria((current) => [...current, { account_attr: 'account_name', identity_attr: 'username', ignore_case: true }])}
              >
                Add rule
              </Button>
              <Button
                variant="ghost"
                onClick={() =>
                  setCriteria((current) => {
                    const copy = [...current];
                    const last = copy.pop();
                    if (last) copy.unshift(last);
                    return copy;
                  })
                }
              >
                Move last up
              </Button>
            </div>
          </div>
        </StepPanel>
      ) : null}

      {step === 4 ? (
        <StepPanel step={4} title="Review & test" description="Confirm the configuration, run a validation test, then create the source.">
          <div className="space-y-5">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Source</p>
                <p className="mt-1 font-medium text-slate-900 dark:text-slate-100">{name || 'Untitled'}</p>
                <p className="text-sm capitalize text-slate-500 dark:text-slate-400">{sourceType.replace('_', ' ')}</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <Toggle checked={isAuthoritative} onChange={setIsAuthoritative} label="Authoritative source" />
                  <span className="text-sm text-slate-600 dark:text-slate-300">Authoritative (creates identities)</span>
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Schedule & guard</p>
                <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">
                  {syncInterval ? `Every ${syncInterval} minutes` : 'Manual only'}
                </p>
                <Field label="Delete guard (%)" hint="Abort the run if more accounts than this go missing">
                  <Input type="number" min={0} max={100} value={deleteGuard} onChange={(event) => setDeleteGuard(Number(event.target.value))} />
                </Field>
              </div>
              <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {isLdap ? 'Directory' : isEntra ? 'Entra tenant' : isWebApi ? 'API' : 'Mapping'}
                </p>
                {isLdap ? (
                  <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">URL:</span>{' '}
                      <span className="font-mono text-xs">{buildLdapConfig(ldap).url}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Bind DN:</span>{' '}
                      <span className="font-mono text-xs">{ldap.bindDn}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Base DN:</span>{' '}
                      <span className="font-mono text-xs">{ldap.baseDn}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Account attribute:</span> {ldap.accountAttr}
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Entitlements:</span> {ldap.entitlementsAttr}
                      {ldap.groupBaseDn ? ` + groups under ${ldap.groupBaseDn}` : ''}
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Filter:</span>{' '}
                      <span className="font-mono text-xs">{ldap.filter}</span>
                    </li>
                  </ul>
                ) : isEntra ? (
                  <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Tenant:</span>{' '}
                      <span className="font-mono text-xs">{entra.tenantId || '—'}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Client:</span>{' '}
                      <span className="font-mono text-xs">{entra.clientId || '—'}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Graph:</span>{' '}
                      <span className="font-mono text-xs">{entra.graphBase}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Sync:</span>
                      {` users${entra.includeGroups ? ' + groups' : ''}${entra.includeAppRoles ? ' + app roles' : ''}`}
                      {entra.includeGroups && entra.groupTypes.length > 0 ? ` (${entra.groupTypes.join(', ')})` : ''}
                    </li>
                  </ul>
                ) : isWebApi ? (
                  <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Base URL:</span>{' '}
                      <span className="font-mono text-xs">{webApi.baseUrl}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Accounts:</span>{' '}
                      <span className="font-mono text-xs">
                        {webApi.accountsMethod} {webApi.accountsEndpoint}
                      </span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Auth:</span>{' '}
                      {WEB_API_AUTH_LABELS[webApi.authType]}
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Pagination:</span>{' '}
                      {webApi.paginationType === 'none' ? 'single page' : webApi.paginationType.replace('_', ' ')}
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Record path:</span>{' '}
                      <span className="font-mono text-xs">{webApi.recordPath || '(whole payload)'}</span>
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Mapped fields:</span>{' '}
                      {Object.values(webApi.fieldMap).filter(Boolean).length}
                    </li>
                    <li>
                      <span className="text-slate-500 dark:text-slate-400">Entitlements:</span>{' '}
                      <span className="font-mono text-xs">{webApi.entitlementsField}</span>
                      {webApi.entitlementsMode === 'endpoint' ? ` + catalog ${webApi.entitlementsEndpoint}` : ''}
                    </li>
                  </ul>
                ) : (
                  <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                    {ACCOUNT_FIELDS.filter((field) => mapping[field.key]).map((field) => (
                      <li key={field.key}>
                        <span className="text-slate-500 dark:text-slate-400">{field.label}:</span> {mapping[field.key]}
                      </li>
                    ))}
                  <li>
                    <span className="text-slate-500 dark:text-slate-400">Entitlements:</span>{' '}
                    {entitlementColumns.join(', ') || <span className="text-slate-400">none</span>}
                  </li>
                  </ul>
                )}
              </div>
              <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Correlation</p>
                <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                  {criteria.map((criterion, index) => (
                    <li key={index}>
                      {index + 1}. {criterion.account_attr} ↔ {criterion.identity_attr}
                      {criterion.ignore_case ? ' (case-insensitive)' : ''}
                    </li>
                  ))}
                </ul>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <Button variant="secondary" loading={testing} onClick={() => void runTest()} icon={<CheckCircle2 className="h-4 w-4" />}>
                Test configuration
              </Button>
              {isLdap ? <LdapEncryptionBadge encryption={ldap.encryption} /> : null}
              {testResult ? (
                <div
                  className={`flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm ${
                    testResult.ok
                      ? 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300'
                      : 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300'
                  }`}
                >
                  {testResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                  {testResult.message}
                </div>
              ) : null}
            </div>

            {isWebApi && webApiPreviewRows.length > 0 ? (
              <div>
                <p className="label">Sample records from page 1</p>
                <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">
                  These are the mapped rows a sync would ingest — exactly what the API returned.
                </p>
                <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
                    <thead className="bg-slate-50 dark:bg-slate-900">
                      <tr>
                        <th className="px-3 py-2 text-left text-xs font-medium text-slate-500 dark:text-slate-400">Native ID</th>
                        <th className="px-3 py-2 text-left text-xs font-medium text-slate-500 dark:text-slate-400">Account</th>
                        <th className="px-3 py-2 text-left text-xs font-medium text-slate-500 dark:text-slate-400">Email</th>
                        <th className="px-3 py-2 text-left text-xs font-medium text-slate-500 dark:text-slate-400">Entitlements</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {webApiPreviewRows.map((row, index) => (
                        <tr key={`${row.native_id}-${index}`}>
                          <td className="px-3 py-2 font-mono text-xs">{row.native_id ?? '—'}</td>
                          <td className="px-3 py-2">{row.account_name ?? row.display_name ?? '—'}</td>
                          <td className="px-3 py-2">{row.email ?? '—'}</td>
                          <td className="px-3 py-2 text-xs">{row.entitlements.join(', ') || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}
          </div>
        </StepPanel>
      ) : null}

      <div className="flex items-center justify-between">
        <Button variant="ghost" icon={<ArrowLeft className="h-4 w-4" />} onClick={back} disabled={step === 0}>
          Back
        </Button>
        {step < 4 ? (
          <Button onClick={next} disabled={!canNext}>
            Continue <ArrowRight className="h-4 w-4" />
          </Button>
        ) : (
          <Button loading={creating} onClick={() => void finish()} disabled={!isAdmin} icon={<Check className="h-4 w-4" />}>
            Create source
          </Button>
        )}
      </div>
    </div>
  );
}
