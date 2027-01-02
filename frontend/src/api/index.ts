import { api } from './client';
import type { Query } from './client';
import type {
  AccessProfile,
  AccessRequest,
  Account,
  AppSettings,
  AuthSettings,
  AuthSettingsPayload,
  AuthTestConnectionResult,
  AuditList,
  AuditVerify,
  ApiKeyCreated,
  ApiKeyList,
  ConfigImportReport,
  EventDeliveryList,
  EventDomainDoc,
  IngestedEventList,
  IngestionConnector,
  IngestionConnectorList,
  IngestionConnectorPayload,
  ItsmConfig,
  ItsmConfigPayload,
  LaunchLink,
  LaunchLinkList,
  LaunchResult,
  PullResult,
  SyslogSettings,
  SyslogSettingsPayload,
  TestResult,
  Webhook,
  WebhookList,
  WebhookPayload,
  Campaign,
  CampaignSignoff,
  CampaignStage,
  EvidenceList,
  EvidenceUploadResult,
  CatalogPendingSuggestion,
  CatalogRole,
  CatalogRoleDetail,
  CatalogRoleOrigin,
  CatalogSettings,
  CatalogCustomRoleIn,
  CatalogSuggestion,
  CatalogVendorCard,
  CampaignItem,
  CampaignScope,
  CampaignStatus,
  Dashboard,
  EmailMessageDetail,
  EmailMessageList,
  EmailNotificationSettings,
  EmailPreset,
  EmailPumpResult,
  EmailSettings,
  EmailSettingsPayload,
  EmailTestConnectionResult,
  EmailTestMessageResult,
  GenerateResult,
  Entitlement,
  EntitlementList,
  Holder,
  WhoHasEntry,
  Identity,
  IdentityAccessProfile,
  IdentityEntitlement,
  IdentityList,
  IdentityProfile,
  LdapTestResult,
  PreviewOut,
  SetupStatus,
  Source,
  SourceDeltaState,
  SourceList,
  SourcePresetList,
  ExportSchema,
  ExportSchemaColumn,
  ExportSchemaList,
  ReviewCounts,  ReviewQueue,
  SyncRunList,
  UncorrelatedAccount,
  User,
  WebApiPreview,
  IdentityAttributeSource,
  MyTasks,
  NotificationInbox,
  NotificationPlaceholder,
  NotificationPolicy,
  NotificationPolicyPayload,
  NotificationRule,
  NotificationRuleList,
  NotificationRulePayload,
  NotificationTemplate,
  EmailBranding,
  EmailBrandingPayload,
  LifecycleEventList,
  AutomationRule,
  AutomationRuleList,
  AutomationRulePayload,
  DryRunOut,
  TimelineList,
  OverrideList,
  OverrideRequest,
  PendingApprovals,
  PrecedenceApplied,
  PrecedenceImpact,
  PrecedenceOut,
  PrecedenceRecompute,
  ReassignResult,
  RequestCreatePayload,
  RequestList,
  RequestRouting,
  RequestStats,
  BulkRequestPayload,
  BulkRequestResult,
  Delegation,
  DelegationCreatePayload,
  DelegationList,
  RemediationTask,
  ReminderStateList,
  ReassignTarget,
  RoutePreview,
  RoutingIdentity,
  RoutingSettings,
  RoutingSettingsPayload,
  ScanResult,
  SelfReviewOverride,
  SodPolicy,
  SodPolicyCreate,
  SodPolicyList,
  SodViolationList,
  RiskList,
  RiskSettings,
  RiskSummary,
  TaskList,
  CampaignTemplate,
  CampaignTemplateList,
  CampaignTemplateRun,
  CampaignTemplateRunList,
  ReportRegistryItem,
  ReportRun,
  ReportRunList,
  ScheduledReport,
  ScheduledReportList,
  SchedulerOut,
  ReadinessItem,
  SearchResult,
  SavedView,
  SavedViewIn,
  SavedViewUpdate,
  BulkResult,
  UiSettings,
  UiSettingsIn,
  BirthrightResult,
  BusinessRole,
  BusinessRoleIn,
  CooccurrenceSuggestion,
  RoleCertification,
  RoleCertificationIn,
} from './types';

export interface ListParams extends Query {
  q?: string;
  limit?: number;
  offset?: number;
}

export interface AuditParams extends ListParams {
  action?: string;
  actor?: string;
  entity_type?: string;
  entity_id?: string;
  date_from?: string;
  date_to?: string;
}

export const authApi = {
  me: () => api.get<User>('/api/auth/me'),
  login: (username: string, password: string) =>
    api.post<User>('/api/auth/login', { username, password }),
  logout: () => api.post<{ message: string }>('/api/auth/logout'),
  options: () =>
    api.get<{
      pta_enabled: boolean;
      entra_enabled: boolean;
      local_enabled: boolean;
      auto_provision?: boolean;
    }>('/api/auth/options'),
  changePassword: (current_password: string, new_password: string) =>
    api.post<{ message: string }>('/api/auth/change-password', {
      current_password,
      new_password,
    }),
  updateMe: (body: { timezone?: string | null; language?: string }) =>
    api.patch<User>('/api/auth/me', body),
};

export const searchApi = {
  search: (q: string, limit = 5) => api.get<SearchResult>('/api/search', { q, limit }),
};

export const savedViewsApi = {
  list: (page?: string) => api.get<SavedView[]>('/api/saved-views', { page }),
  create: (body: SavedViewIn) => api.post<SavedView>('/api/saved-views', body),
  update: (id: number, body: SavedViewUpdate) => api.put<SavedView>(`/api/saved-views/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/saved-views/${id}`),
};

export const uiSettingsApi = {
  get: () => api.get<UiSettings>('/api/ui-settings'),
  update: (body: UiSettingsIn) => api.put<UiSettings>('/api/ui-settings', body),
};

export const setupApi = {
  status: () => api.get<SetupStatus>('/api/setup/status'),
  create: (username: string, password: string, email?: string) =>
    api.post<User>('/api/setup', { username, password, email: email || null }),
};

export const sourcesApi = {
  list: (params?: ListParams & { source_type?: string }) =>
    api.get<SourceList>('/api/sources', params),
  /** Phase O: shipped connector presets (admin only; the wizard pre-fills from them). */
  presets: () => api.get<SourcePresetList>('/api/sources/presets'),
  /** Verified export schemas: staged per vendor, admin-editable (descriptions, entitlement
   * and privileged column flags). Read is admin-only, like the presets. */
  exportSchemas: () => api.get<ExportSchemaList>('/api/sources/export-schemas'),
  updateExportSchema: (code: string, columns: ExportSchemaColumn[]) =>
    api.put<ExportSchema>(`/api/sources/export-schemas/${code}`, { columns }),
  resetExportSchema: (code: string) =>
    api.post<ExportSchema>(`/api/sources/export-schemas/${code}/reset`),
  reloadExportSchemas: () =>
    api.post<{ created: number; updated: number; unchanged: number }>(
      '/api/sources/export-schemas/reload',
    ),
  get: (id: number) => api.get<Source>(`/api/sources/${id}`),
  create: (body: Record<string, unknown>) => api.post<Source>('/api/sources', body),
  update: (id: number, body: Record<string, unknown>) => api.put<Source>(`/api/sources/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/sources/${id}`),
  detectColumns: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return api.upload<{ columns: string[]; row_count: number; delimiter: string; has_header: boolean }>(
      '/api/sources/detect-columns',
      form,
    );
  },
  validateConfig: (source_type: string, connector_config: Record<string, unknown>, connector_secret?: string) =>
    api.post<LdapTestResult>('/api/sources/validate-config', {
      source_type,
      connector_config,
      ...(connector_secret ? { connector_secret } : {}),
    }),
  /** Fetch page 1 of a Web API config and return the mapped sample rows. */
  previewWebApi: (connector_config: Record<string, unknown>, connector_secret?: string) =>
    api.post<WebApiPreview>('/api/sources/web-api/preview', {
      connector_config,
      ...(connector_secret ? { connector_secret } : {}),
    }),
  test: (id: number) => api.post<LdapTestResult>(`/api/sources/${id}/test`),
  preview: (id: number, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return api.upload<PreviewOut>(`/api/sources/${id}/preview`, form);
  },
  upload: (id: number, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return api.upload<{
      source_id: number;
      file: string;
      run_id: number | null;
      status: string;
      stats?: Record<string, number>;
      error?: string;
    }>(`/api/sources/${id}/upload`, form);
  },
  sync: (id: number) =>
    api.post<{ run_id: number | null; status: string; stats?: Record<string, number>; error?: string }>(
      `/api/sources/${id}/sync`,
    ),
  accounts: (id: number, params?: ListParams & { is_active?: boolean }) =>
    api.get<Account[]>(`/api/sources/${id}/accounts`, params),
  uncorrelated: (id: number, limit = 100) =>
    api.get<UncorrelatedAccount[]>(`/api/sources/${id}/uncorrelated`, { limit }),
  correlationPreview: (id: number) =>
    api.get<{ total: number; matched: number; unmatched: number }>(
      `/api/sources/${id}/correlation-preview`,
    ),
  /** Phase O2: read a source's delta aggregation state (no raw token / cookie). */
  delta: (id: number) => api.get<SourceDeltaState>(`/api/sources/${id}/delta`),
  /** Phase O2: force a full sync on the next run by clearing the stored delta state. */
  resetDelta: (id: number) => api.post<SourceDeltaState>(`/api/sources/${id}/delta/reset`),
};

export const accountsApi = {
  link: (id: number, identity_id: number) =>
    api.post<Account>(`/api/accounts/${id}/link`, { identity_id }),
  unlink: (id: number) => api.post<Account>(`/api/accounts/${id}/unlink`),
};

const identityNames = new Map<number, string | null>();
let userRows: Promise<User[]> | null = null;

export const identitiesApi = {
  list: (params?: ListParams & { lifecycle_state?: string; source_id?: number }) =>
    api.get<IdentityList>('/api/identities', params),
  get: (id: number) => api.get<Identity>(`/api/identities/${id}`),
  bulkState: (ids: number[], active: boolean) =>
    api.patch<BulkResult>('/api/identities/bulk-state', { ids, active }),
  /**
   * Display name (username as fallback) of one identity, or null when the caller cannot read
   * it. Reviewers may only list themselves and their reports — `GET /api/identities/{id}` is
   * auditor-and-up — so they resolve through the scoped list; nobody else gets a 403. Each id
   * is read once per session.
   */
  displayName: async (id: number, { reviewer = false }: { reviewer?: boolean } = {}) => {
    const cached = identityNames.get(id);
    if (cached !== undefined) return cached;
    let name: string | null = null;
    try {
      if (reviewer) {
        const page = await identitiesApi.list({ limit: 200 });
        const row = page.items.find((identity) => identity.id === id);
        name = row ? row.display_name || row.username || null : null;
      } else {
        const identity = await identitiesApi.get(id);
        name = identity.display_name || identity.username || null;
      }
    } catch {
      name = null;
    }
    identityNames.set(id, name);
    return name;
  },
  /**
   * Display name of the identity behind a login (`decided_by`, `reassigned_by` carry the
   * username), or null when the login has no identity. The login → identity link lives on the
   * user record, which only administrators can list — callers on other roles do not ask. The
   * users are read once per session.
   */
  displayNameForLogin: async (login: string | null | undefined) => {
    if (!login) return null;
    try {
      if (!userRows) {
        // The list endpoint returns a bare array (Phase A shape), not `{items, total}`.
        userRows = api
          .get<User[] | { items: User[]; total: number }>('/api/users', { limit: 500 })
          .then((page) => (Array.isArray(page) ? page : page.items))
          .catch(() => [] as User[]);
      }
      const identityId = (await userRows).find((user) => user.username === login)?.identity_id ?? null;
      return identityId === null ? null : identitiesApi.displayName(identityId);
    } catch {
      return null;
    }
  },
  create: (body: Record<string, unknown>) => api.post<Identity>('/api/identities', body),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<Identity>(`/api/identities/${id}`, body),
  setManager: (id: number, managerIdentityId: number | null, locked: boolean) =>
    api.put<Identity>(`/api/identities/${id}`, {
      manager_identity_id: managerIdentityId,
      manager_locked: locked,
    }),
  remove: (id: number) => api.delete<void>(`/api/identities/${id}`),
  accounts: (id: number) => api.get<import('./types').AccountSummary[]>(`/api/identities/${id}/accounts`),
  entitlements: (id: number) => api.get<IdentityEntitlement[]>(`/api/identities/${id}/entitlements`),
  accessProfiles: (id: number) =>
    api.get<IdentityAccessProfile[]>(`/api/identities/${id}/access-profiles`),
  timeline: (id: number) => api.get<TimelineList>(`/api/identities/${id}/timeline`),
  risk: (id: number) =>
    api.get<{ identity: Record<string, unknown>; signals: import('./types').RiskSignal[] }>(`/api/identities/${id}/risk`),
  violations: (id: number) =>
    api.get<{ items: import('./types').SodViolation[]; total: number }>(`/api/identities/${id}/violations`),
};

export const profilesApi = {
  list: () => api.get<IdentityProfile[]>('/api/identity-profiles'),
  create: (body: Record<string, unknown>) => api.post<IdentityProfile>('/api/identity-profiles', body),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<IdentityProfile>(`/api/identity-profiles/${id}`, body),
};

export const entitlementsApi = {
  list: (params?: ListParams & { source_id?: number; privileged?: boolean; vendor_role?: string; entitlement_type?: string }) =>
    api.get<EntitlementList>('/api/entitlements', params),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<Entitlement>(`/api/entitlements/${id}`, body),
  holders: (id: number) => api.get<Holder[]>(`/api/entitlements/${id}/holders`),
  whoHas: (id: number) =>
    api.get<WhoHasEntry[]>(`/api/entitlements/${id}/who-has-access`),
  whoHasBy: (selector: { entitlement_id?: number; access_profile_id?: number; business_role_id?: number }) =>
    api.get<WhoHasEntry[]>('/api/who-has', selector),
  exportCsvUrl: (ids: number[]) => `/api/entitlements/export.csv?ids=${ids.join(',')}`,
};

export const accessProfilesApi = {
  list: (source_id?: number) =>
    api.get<AccessProfile[]>('/api/access-profiles', { source_id }),
  create: (body: Record<string, unknown>) => api.post<AccessProfile>('/api/access-profiles', body),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<AccessProfile>(`/api/access-profiles/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/access-profiles/${id}`),
  assign: (id: number, identity_id: number) =>
    api.post<AccessProfile>(`/api/access-profiles/${id}/assign`, { identity_id }),
  unassign: (id: number, identity_id: number) =>
    api.post<AccessProfile>(`/api/access-profiles/${id}/unassign`, { identity_id }),
  holders: (id: number) =>
    api.get<
      {
        id: number;
        username: string | null;
        display_name: string | null;
        email: string | null;
        assigned_at: string | null;
      }[]
    >(`/api/access-profiles/${id}/holders`),
};

export const campaignsApi = {
  list: (params?: { status?: CampaignStatus; q?: string; limit?: number; offset?: number }) =>
    api.get<{ items: Campaign[]; total: number }>('/api/campaigns', params),
  estimate: (scope: CampaignScope) =>
    api.post<{ total: number; identities: number; sources: number }>('/api/campaigns/estimate', {
      scope,
    }),
  get: (id: number) => api.get<Campaign>(`/api/campaigns/${id}`),
  create: (body: Record<string, unknown>) => api.post<Campaign>('/api/campaigns', body),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<Campaign>(`/api/campaigns/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/campaigns/${id}`),
  generate: (id: number) => api.post<GenerateResult>(`/api/campaigns/${id}/generate`),
  start: (id: number) => api.post<Campaign>(`/api/campaigns/${id}/start`),
  complete: (id: number) => api.post<Campaign>(`/api/campaigns/${id}/complete`),
  cancel: (id: number) => api.post<Campaign>(`/api/campaigns/${id}/cancel`),
  reopen: (id: number) => api.post<Campaign>(`/api/campaigns/${id}/reopen`),
  items: (id: number, params?: { decision?: string; stage?: string; limit?: number; offset?: number }) =>
    api.get<{ items: CampaignItem[]; total: number }>(`/api/campaigns/${id}/items`, params),
  decide: (id: number, itemId: number, decision: 'approved' | 'revoked', comment?: string) =>
    api.post<Campaign>(`/api/campaigns/${id}/items/${itemId}/decide`, { decision, comment }),
  exportCsv: (id: number) => window.open(`/api/campaigns/${id}/export`, '_blank'),
  // Phase P: stages, sign-offs, evidence, summary PDF.
  stages: (id: number) => api.get<CampaignStage[]>(`/api/campaigns/${id}/stages`),
  signoffs: (id: number) => api.get<CampaignSignoff[]>(`/api/campaigns/${id}/signoffs`),
  signOff: (id: number, statement: string) =>
    api.post<Campaign>(`/api/campaigns/${id}/signoffs`, { statement }),
  evidence: (id: number) =>
    api.get<EvidenceList>(`/api/campaigns/${id}/evidence`),
  uploadEvidence: (id: number, file: File, description?: string) => {
    const form = new FormData();
    form.append('file', file);
    if (description) form.append('description', description);
    return api.upload<EvidenceUploadResult>(`/api/campaigns/${id}/evidence`, form);
  },
  deleteEvidence: (id: number, evidenceId: number) =>
    api.delete<{ deleted: number; sha256: string }>(`/api/campaigns/${id}/evidence/${evidenceId}`),
  downloadEvidence: (id: number, evidenceId: number) =>
    window.open(`/api/campaigns/${id}/evidence/${evidenceId}/download`, '_blank'),
  summaryPdfUrl: (id: number) => `/api/campaigns/${id}/summary.pdf`,
};

export const campaignTemplatesApi = {
  list: () => api.get<CampaignTemplateList>('/api/campaign-templates'),
  get: (id: number) => api.get<CampaignTemplate>(`/api/campaign-templates/${id}`),
  create: (body: Record<string, unknown>) =>
    api.post<CampaignTemplate>('/api/campaign-templates', body),
  update: (id: number, body: Record<string, unknown>) =>
    api.put<CampaignTemplate>(`/api/campaign-templates/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/campaign-templates/${id}`),
  run: (id: number) => api.post<CampaignTemplateRun>(`/api/campaign-templates/${id}/run`),
  runs: (id: number, params?: { limit?: number; offset?: number }) =>
    api.get<CampaignTemplateRunList>(`/api/campaign-templates/${id}/runs`, params),
};

export const reportsApi = {
  list: () => api.get<ReportRegistryItem[]>('/api/reports'),
  export: (key: string) => api.post<ReportRun>(`/api/reports/${key}/export`),
  runs: (params?: { report_key?: string; limit?: number; offset?: number }) =>
    api.get<ReportRunList>('/api/reports/runs', params),
  run: (id: number) => api.get<ReportRun>(`/api/reports/runs/${id}`),
  downloadUrl: (id: number) => `/api/reports/runs/${id}/download`,
  schedules: () => api.get<ScheduledReportList>('/api/reports/schedules'),
  createSchedule: (body: Record<string, unknown>) =>
    api.post<ScheduledReport>('/api/reports/schedules', body),
  updateSchedule: (id: number, body: Record<string, unknown>) =>
    api.put<ScheduledReport>(`/api/reports/schedules/${id}`, body),
  deleteSchedule: (id: number) => api.delete<void>(`/api/reports/schedules/${id}`),
  runSchedule: (id: number) => api.post<ReportRun>(`/api/reports/schedules/${id}/run`),
};

export const reviewsApi = {
  queue: (params?: { campaign_id?: number; limit?: number; offset?: number }) =>
    api.get<ReviewQueue>('/api/reviews/queue', params),
  counts: () => api.get<ReviewCounts>('/api/reviews/counts'),
  decide: (campaignId: number, itemId: number, decision: 'approved' | 'revoked', comment?: string) =>
    api.post<Campaign>(`/api/campaigns/${campaignId}/items/${itemId}/decide`, {
      decision,
      comment,
    }),
  reassign: (body: {
    item_ids: number[];
    target_role: 'manager' | 'source_owner' | 'technician' | 'other';
    target_identity_id?: number | null;
    reason: string;
  }) => api.post<ReassignResult>('/api/reviews/reassign', body as unknown as Record<string, unknown>),
};

export const syncsApi = {
  list: (params?: ListParams & { source_id?: number }) =>
    api.get<SyncRunList>('/api/syncs', params),
};

export const auditApi = {
  list: (params?: AuditParams) => api.get<AuditList>('/api/audit', params),
  verify: () => api.get<AuditVerify>('/api/audit/verify'),
  exportCsv: () => window.open('/api/audit/export', '_blank'),
};

export const usersApi = {
  list: () => api.get<User[]>('/api/users'),
  create: (body: Record<string, unknown>) => api.post<User>('/api/users', body),
  update: (id: number, body: Record<string, unknown>) => api.put<User>(`/api/users/${id}`, body),
};

export const settingsApi = {
  get: () => api.get<AppSettings>('/api/settings'),
  update: (body: Record<string, unknown>) => api.put<AppSettings>('/api/settings', body),
  scheduler: () => api.get<SchedulerOut>('/api/settings/scheduler'),
  readiness: () => api.get<ReadinessItem[]>('/api/settings/readiness'),
  auth: () => api.get<AuthSettings>('/api/settings/auth'),
  saveAuth: (body: AuthSettingsPayload) =>
    api.put<AuthSettings>('/api/settings/auth', body as unknown as Record<string, unknown>),
  testAuth: (body: AuthSettingsPayload) =>
    api.post<AuthTestConnectionResult>(
      '/api/settings/auth/test',
      body as unknown as Record<string, unknown>,
    ),
};

export const dashboardApi = {
  get: () => api.get<Dashboard>('/api/dashboard'),
};

export const sodApi = {
  list: (params?: { active?: boolean; q?: string }) => api.get<SodPolicyList>('/api/policies', params),
  examples: () => api.get<Record<string, unknown>[]>('/api/policies/examples'),
  get: (id: number) => api.get<SodPolicy>(`/api/policies/${id}`),
  create: (body: SodPolicyCreate) => api.post<SodPolicy>('/api/policies', body),
  update: (id: number, body: Partial<SodPolicyCreate>) =>
    api.put<SodPolicy>(`/api/policies/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/policies/${id}`),
  evaluate: (params?: { policy_id?: number; identity_id?: number }) => {
    const q = new URLSearchParams();
    if (params?.policy_id) q.set('policy_id', String(params.policy_id));
    if (params?.identity_id) q.set('identity_id', String(params.identity_id));
    const qs = q.toString();
    return api.post<Record<string, number>>(`/api/policies/evaluate${qs ? `?${qs}` : ''}`);
  },
  check: (body: {
    identity_id?: number | null;
    access_profile_id?: number | null;
    entitlement_ids?: number[];
  }) => api.post<{ blocked: boolean; violations: unknown[]; warnings: unknown[] }>('/api/policies/check', body),
  violations: (id: number, params?: { status?: string; limit?: number; offset?: number }) =>
    api.get<SodViolationList>(`/api/policies/${id}/violations`, params),
};

export const violationsApi = {
  list: (params?: Record<string, string | number | undefined>) =>
    api.get<SodViolationList>('/api/violations', params),
  acknowledge: (body: { ids: number[]; note: string; until?: string | null }) =>
    api.post<{ ok: boolean; acknowledged: number }>('/api/violations/acknowledge', body),
  reopen: (body: { ids: number[]; reason?: string | null }) =>
    api.post<{ ok: boolean; reopened: number }>('/api/violations/reopen', body),
  exportUrl: (params?: Record<string, string | number | undefined>) => {
    const q = new URLSearchParams();
    for (const [key, value] of Object.entries(params ?? {})) {
      if (value !== undefined && value !== '') q.set(key, String(value));
    }
    return `/api/violations/export.csv${q.toString() ? `?${q}` : ''}`;
  },
};

export const riskApi = {
  list: (params?: { level?: string; signal?: string; department?: string; min_score?: number; q?: string; limit?: number; offset?: number }) =>
    api.get<RiskList>('/api/risk', params),
  summary: () => api.get<RiskSummary>('/api/risk/summary'),
  settings: () => api.get<RiskSettings>('/api/risk/settings'),
  updateSettings: (body: Partial<RiskSettings>) => api.put<RiskSettings>('/api/risk/settings', body),
  evaluate: (identity_id?: number) => {
    const q = identity_id ? `?identity_id=${identity_id}` : '';
    return api.post<Record<string, number>>(`/api/risk/evaluate${q}`);
  },
  exportUrl: (params?: Record<string, string | number | undefined>) => {
    const q = new URLSearchParams();
    for (const [key, value] of Object.entries(params ?? {})) {
      if (value !== undefined && value !== '') q.set(key, String(value));
    }
    return `/api/risk/export.csv${q.toString() ? `?${q}` : ''}`;
  },
};

export const catalogApi = {
  vendors: () => api.get<{ items: CatalogVendorCard[]; total: number }>('/api/catalog/vendors'),
  meta: () =>
    api.get<{ version: string; loaded_at: string; role_count: number }>('/api/catalog/meta'),
  rules: () =>
    api.get<{
      schema_version: number;
      description: string;
      source_url?: string;
      scope_namespace: string;
      include: string[];
      exclude: string[];
    }>('/api/catalog/rules'),
  roles: (params?: ListParams & { vendor?: string; privileged?: boolean; tier?: string; category?: string; origin?: CatalogRoleOrigin; include_retired?: boolean }) =>
    api.get<{ items: CatalogRole[]; total: number }>('/api/catalog/roles', params),
  role: (id: number) => api.get<CatalogRoleDetail>(`/api/catalog/roles/${id}`),
  /** Enable (imports the vendor's roles and auto-links them) or disable a vendor. */
  setVendorEnabled: (code: string, enabled: boolean) =>
    api.patch<{ vendor: CatalogVendorCard; result: Record<string, unknown> | { changed: false } }>(
      `/api/catalog/vendors/${code}`,
      { enabled },
    ),
  createCustomRole: (code: string, body: CatalogCustomRoleIn) =>
    api.post<CatalogRoleDetail>(`/api/catalog/vendors/${code}/roles`, body),
  updateCustomRole: (id: number, body: CatalogCustomRoleIn) =>
    api.put<CatalogRoleDetail>(`/api/catalog/roles/${id}`, body),
  deleteCustomRole: (id: number) =>
    api.delete<{ deleted: boolean; links_removed: number }>(`/api/catalog/roles/${id}`),
  suggest: (entitlementId: number) =>
    api.get<CatalogSuggestion[]>('/api/catalog/suggest', { entitlement_id: entitlementId }),
  suggestions: (params?: ListParams & { source_id?: number }) =>
    api.get<{ items: CatalogPendingSuggestion[]; total: number }>('/api/catalog/suggestions', params),
  link: (entitlementId: number, catalogRoleId: number) =>
    api.post<{ entitlement_id: number; catalog_role_id: number; link_method: string; privileged: boolean }>(
      '/api/catalog/links',
      { entitlement_id: entitlementId, catalog_role_id: catalogRoleId },
    ),
  unlink: (entitlementId: number) =>
    api.delete<{ entitlement_id: number; unlinked: boolean }>(`/api/catalog/links/${entitlementId}`),
  accept: (entitlementId: number) =>
    api.post<{ entitlement_id: number; accepted: boolean }>(`/api/catalog/links/${entitlementId}/accept`),
  autoLink: (sourceId: number, dryRun: boolean) =>
    api.post<{ dry_run: boolean; linked: number; flagged: number; suggested: number }>(
      '/api/catalog/auto-link',
      { source_id: sourceId, dry_run: dryRun },
    ),
  override: (roleId: number, privileged: boolean | null, notes?: string) =>
    api.put<{ catalog_role_id: number; shipped_privileged: boolean; effective_privileged: boolean }>(
      `/api/catalog/roles/${roleId}/override`,
      { privileged, notes: notes ?? null },
    ),
  settings: () => api.get<CatalogSettings>('/api/catalog/settings'),
  updateSettings: (body: { auto_link_enabled?: boolean; sync_privileged?: boolean; naming_patterns?: Record<string, string[]> }) =>
    api.put<CatalogSettings>('/api/catalog/settings', body),
  reload: () =>
    api.post<{ loaded: boolean; version: string; role_count: number; created: number; updated: number; retired: number; unchanged: number }>(
      '/api/catalog/reload',
    ),
};

export const emailApi = {
  settings: () => api.get<EmailSettings>('/api/email/settings'),
  saveSettings: (body: EmailSettingsPayload) =>
    api.put<EmailSettings>('/api/email/settings', body as unknown as Record<string, unknown>),
  presets: () => api.get<EmailPreset[]>('/api/email/presets'),
  testConnection: (body: EmailSettingsPayload) =>
    api.post<EmailTestConnectionResult>(
      '/api/email/test-connection',
      body as unknown as Record<string, unknown>,
    ),
  testMessage: (to: string) =>
    api.post<EmailTestMessageResult>('/api/email/test-message', { to }),
  messages: (params?: { status?: string; template?: string; limit?: number; offset?: number }) =>
    api.get<EmailMessageList>('/api/email/messages', params),
  message: (id: number) => api.get<EmailMessageDetail>(`/api/email/messages/${id}`),
  resend: (id: number) =>
    api.post<{ id: number; status: string; attempts: number }>(`/api/email/messages/${id}/resend`),
  pump: (limit = 50) => api.post<EmailPumpResult>(`/api/email/pump?limit=${limit}`),
  resetSettings: () =>
    api.delete<{ reset: boolean; source: string }>('/api/email/settings'),
  notificationSettings: () =>
    api.get<EmailNotificationSettings>('/api/email/notification-settings'),
  saveNotificationSettings: (body: EmailNotificationSettings) =>
    api.put<EmailNotificationSettings>(
      '/api/email/notification-settings',
      body as unknown as Record<string, unknown>,
    ),
};

// ---------------------------------------------------------------------------------------------
// Phase H
// ---------------------------------------------------------------------------------------------

export const precedenceApi = {
  get: () => api.get<PrecedenceOut>('/api/identities/precedence'),
  preview: (source_ids: number[], confirm = false) =>
    api.post<PrecedenceImpact>('/api/identities/precedence/preview', {
      source_ids,
      confirm,
    }),
  apply: (source_ids: number[]) =>
    api.put<PrecedenceApplied>('/api/identities/precedence', { source_ids, confirm: true }),
  recompute: () => api.post<PrecedenceRecompute>('/api/identities/recompute'),
  attributeSource: (identityId: number) =>
    api.get<IdentityAttributeSource>(`/api/identities/precedence/source/${identityId}`),
};

export const routingApi = {
  get: () => api.get<RoutingSettings>('/api/settings/routing'),
  update: (body: RoutingSettingsPayload) =>
    api.put<RoutingSettings>('/api/settings/routing', body as unknown as Record<string, unknown>),
  preview: (body: {
    route: string[];
    identity_id: number;
    source_id?: number | null;
    exclude_identity_id?: number | null;
    other_identity_id?: number | null;
  }) => api.post<RoutePreview>('/api/settings/routing/preview', body),
  identities: (q?: string) => api.get<RoutingIdentity[]>('/api/settings/routing/identities', { q }),
};

export const overridesApi = {
  list: (params?: { status?: string; limit?: number; offset?: number }) =>
    api.get<OverrideList>('/api/overrides', params),
  request: (body: OverrideRequest) =>
    api.post<SelfReviewOverride>('/api/overrides', body as unknown as Record<string, unknown>),
  decide: (overrideId: number, approve: boolean, note?: string) =>
    api.post<SelfReviewOverride>(`/api/overrides/${overrideId}/decide`, { approve, note: note || null }),
};

export const remediationApi = {
  list: (params?: {
    status?: string;
    kind?: string;
    source_id?: number;
    assignee?: number;
    q?: string;
    mine?: boolean;
    limit?: number;
    offset?: number;
  }) => api.get<TaskList>('/api/remediation', params),
  get: (id: number) => api.get<RemediationTask>(`/api/remediation/${id}`),
  my: () => api.get<MyTasks>('/api/remediation/my'),
  backfill: () => api.post<{ created: number; skipped?: number }>('/api/remediation/backfill'),
  exportCsvUrl: (params?: { status?: string; assignee?: number }) => {
    const search = new URLSearchParams();
    if (params?.status) search.set('status', params.status);
    if (params?.assignee) search.set('assignee', String(params.assignee));
    const query = search.toString();
    return `/api/remediation/export.csv${query ? `?${query}` : ''}`;
  },
  done: (id: number, note: string) =>
    api.post<RemediationTask>(`/api/remediation/${id}/done`, { note }),
  reassign: (id: number, body: { target_role: ReassignTarget; target_identity_id?: number | null; reason: string }) =>
    api.post<RemediationTask>(`/api/remediation/${id}/reassign`, body as unknown as Record<string, unknown>),
  cancel: (id: number, note: string) =>
    api.post<RemediationTask>(`/api/remediation/${id}/cancel`, { note }),
};

export const policiesApi = {
  list: () => api.get<NotificationPolicy[]>('/api/notifications/policies'),
  update: (eventKey: string, body: NotificationPolicyPayload) =>
    api.put<NotificationPolicy>(
      `/api/notifications/policies/${eventKey}`,
      body as unknown as Record<string, unknown>,
    ),
  reset: ((eventKey?: string) =>
    eventKey
      ? api.post<NotificationPolicy>(`/api/notifications/policies/${eventKey}/reset`)
      : api.post<NotificationPolicy[]>('/api/notifications/policies/reset')) as {
    (eventKey: string): Promise<NotificationPolicy>;
    (): Promise<NotificationPolicy[]>;
  },
  templates: () => api.get<NotificationTemplate[]>('/api/notifications/templates'),
  placeholders: () => api.get<NotificationPlaceholder[]>('/api/notifications/placeholders'),
  updateTemplate: (eventKey: string, body: { subject: string; intro_text: string }) =>
    api.put<NotificationTemplate>(`/api/notifications/templates/${eventKey}`, body),
  resetTemplates: () => api.post<NotificationTemplate[]>('/api/notifications/templates/reset'),
  preview: (body: { subject: string; intro_text: string }) =>
    api.post<{ subject: string; intro: string; intro_html: string }>(
      '/api/notifications/preview',
      body as unknown as Record<string, unknown>,
    ),
  rules: () => api.get<NotificationRuleList>('/api/notifications/rules'),
  createRule: (body: NotificationRulePayload) =>
    api.post<NotificationRule>('/api/notifications/rules', body as unknown as Record<string, unknown>),
  updateRule: (id: number, body: NotificationRulePayload) =>
    api.put<NotificationRule>(
      `/api/notifications/rules/${id}`,
      body as unknown as Record<string, unknown>,
    ),
  deleteRule: (id: number) => api.delete<void>(`/api/notifications/rules/${id}`),
  branding: () => api.get<EmailBranding>('/api/notifications/branding'),
  updateBranding: (body: EmailBrandingPayload) =>
    api.put<EmailBranding>('/api/notifications/branding', body as unknown as Record<string, unknown>),
  states: (params?: { event_key?: string; open?: boolean; limit?: number; offset?: number }) =>
    api.get<ReminderStateList>('/api/notifications/states', params),
  scan: () => api.post<ScanResult>('/api/notifications/scan'),
};

export const notificationsApi = {
  inbox: (params?: { unread_only?: boolean; limit?: number; offset?: number }) =>
    api.get<NotificationInbox>('/api/notifications/inbox', params),
  unreadCount: () => api.get<{ unread: number }>('/api/notifications/unread-count'),
  markRead: (ids?: number[]) =>
    api.post<{ unread: number }>('/api/notifications/read', ids ? { ids } : {}),
};

export const requestsApi = {
  list: (params?: {
    status?: string;
    access_profile_id?: number;
    identity_id?: number;
    needs_override?: boolean;
    q?: string;
    limit?: number;
    offset?: number;
  }) => api.get<RequestList>('/api/requests', params),
  stats: (identity_id?: number) => api.get<RequestStats>('/api/requests/stats', { identity_id }),
  mine: (params?: { limit?: number; offset?: number }) =>
    api.get<RequestList>('/api/requests/mine', params),
  get: (id: number) => api.get<AccessRequest>(`/api/requests/${id}`),
  create: (body: RequestCreatePayload) =>
    api.post<AccessRequest>('/api/requests', body as unknown as Record<string, unknown>),
  bulk: (body: BulkRequestPayload) =>
    api.post<BulkRequestResult>('/api/requests/bulk', body as unknown as Record<string, unknown>),
  bulkCancel: (ids: number[], comment?: string) =>
    api.post<BulkResult>('/api/requests/bulk-cancel', { ids, comment: comment ?? null }),
  routing: (access_profile_id: number, identity_id: number) =>
    api.get<RequestRouting>('/api/requests/routing', { access_profile_id, identity_id }),
  pendingApprovals: (params?: { count_only?: boolean; limit?: number; offset?: number }) =>
    api.get<PendingApprovals>('/api/requests/approvals/pending', params),
  decide: (id: number, body: { approval_id: number; decision: 'approved' | 'rejected'; comment?: string | null }) =>
    api.post<AccessRequest>(`/api/requests/${id}/decide`, body as unknown as Record<string, unknown>),
  reassign: (
    id: number,
    body: {
      approval_id: number;
      target_role: ReassignTarget;
      target_identity_id?: number | null;
      reason: string;
    },
  ) => api.post<AccessRequest>(`/api/requests/${id}/reassign`, body as unknown as Record<string, unknown>),
  cancel: (id: number, comment?: string | null) =>
    api.post<AccessRequest>(`/api/requests/${id}/cancel`, { comment: comment ?? null }),
  comment: (id: number, body: string) =>
    api.post<AccessRequest>(`/api/requests/${id}/comments`, { body }),
  exportCsvUrl: (params?: { status?: string; access_profile_id?: number; identity_id?: number; q?: string }) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params ?? {})) {
      if (value !== undefined && value !== null && value !== '') search.set(key, String(value));
    }
    const query = search.toString();
    return `/api/requests/export.csv${query ? `?${query}` : ''}`;
  },
};

export const delegationsApi = {
  list: (params?: {
    delegator?: number;
    status?: string;
    active_only?: boolean;
    limit?: number;
    offset?: number;
  }) => api.get<DelegationList>('/api/delegations', params),
  create: (body: DelegationCreatePayload) =>
    api.post<Delegation>('/api/delegations', body as unknown as Record<string, unknown>),
  cancel: (id: number) => api.delete<Delegation>(`/api/delegations/${id}`),
};

export const lifecycleApi = {
  events: (params?: {
    event_type?: string;
    identity_id?: number;
    source_id?: number;
    limit?: number;
    offset?: number;
  }) => api.get<LifecycleEventList>('/api/lifecycle/events', params),
};

export const automationApi = {
  rules: (params?: { event_type?: string; limit?: number; offset?: number }) =>
    api.get<AutomationRuleList>('/api/automation/rules', params),
  create: (body: AutomationRulePayload) =>
    api.post<AutomationRule>('/api/automation/rules', body as unknown as Record<string, unknown>),
  update: (id: number, body: AutomationRulePayload) =>
    api.put<AutomationRule>(`/api/automation/rules/${id}`, body as unknown as Record<string, unknown>),
  remove: (id: number) => api.delete<void>(`/api/automation/rules/${id}`),
  clone: (id: number) => api.post<AutomationRule>(`/api/automation/rules/${id}/clone`),
  dryRun: (draft: AutomationRulePayload) =>
    api.post<DryRunOut>('/api/automation/rules/dry-run', draft as unknown as Record<string, unknown>),
  dryRunById: (id: number) => api.post<DryRunOut>(`/api/automation/rules/${id}/dry-run`),
  evaluate: () => api.post<{ scanned: number; fired: number; errors: number; skipped: number }>('/api/automation/evaluate'),
};

export const businessRolesApi = {
  list: () => api.get<BusinessRole[]>('/api/business-roles'),
  get: (id: number) => api.get<BusinessRole>(`/api/business-roles/${id}`),
  create: (body: BusinessRoleIn) => api.post<BusinessRole>('/api/business-roles', body),
  update: (id: number, body: BusinessRoleIn) =>
    api.put<BusinessRole>(`/api/business-roles/${id}`, body),
  remove: (id: number) => api.delete<void>(`/api/business-roles/${id}`),
  addMember: (id: number, identity_id: number) =>
    api.post<BusinessRole>(`/api/business-roles/${id}/members`, { identity_id }),
  removeMember: (id: number, identity_id: number) =>
    api.delete<void>(`/api/business-roles/${id}/members/${identity_id}`),
  generateBirthright: (id: number, identity_ids?: number[]) =>
    api.post<BirthrightResult>(`/api/business-roles/${id}/birthright/generate`, identity_ids ?? []),
  suggestions: (min_shared = 2) =>
    api.get<CooccurrenceSuggestion[]>('/api/business-roles/suggestions', { min_shared }),
};

export const roleCertificationsApi = {
  list: () => api.get<RoleCertification[]>('/api/role-certifications'),
  get: (id: number) => api.get<RoleCertification>(`/api/role-certifications/${id}`),
  create: (body: RoleCertificationIn) =>
    api.post<RoleCertification>('/api/role-certifications', body),
  start: (id: number) => api.post<RoleCertification>(`/api/role-certifications/${id}/start`),
  complete: (id: number) => api.post<RoleCertification>(`/api/role-certifications/${id}/complete`),
  decide: (id: number, itemId: number, decision: 'keep' | 'remove', comment?: string) =>
    api.post<RoleCertification>(`/api/role-certifications/${id}/items/${itemId}/decide`, {
      decision,
      comment,
    }),
  remove: (id: number) => api.delete<void>(`/api/role-certifications/${id}`),
};

export const integrationsApi = {
  // --- event stream & webhooks
  events: (params?: { webhook_id?: number; event_type?: string; status?: string; limit?: number; offset?: number }) =>
    api.get<EventDeliveryList>('/api/events', params),
  eventCatalog: () => api.get<EventDomainDoc[]>('/api/events/catalog'),
  webhooks: () => api.get<WebhookList>('/api/webhooks'),
  createWebhook: (body: WebhookPayload) => api.post<Webhook>('/api/webhooks', body),
  updateWebhook: (id: number, body: Partial<WebhookPayload>) => api.put<Webhook>(`/api/webhooks/${id}`, body),
  deleteWebhook: (id: number) => api.delete<void>(`/api/webhooks/${id}`),
  testWebhook: (id: number) => api.post<TestResult>(`/api/webhooks/${id}/test`),
  webhookDeliveries: (id: number, params?: { limit?: number; offset?: number }) =>
    api.get<EventDeliveryList>(`/api/webhooks/${id}/deliveries`, params),
  // --- API keys (machine principals)
  apiKeys: () => api.get<ApiKeyList>('/api/auth/api-keys'),
  createApiKey: (body: { name: string; role: string; expires_at?: string | null }) =>
    api.post<ApiKeyCreated>('/api/auth/api-keys', body),
  revokeApiKey: (id: number) => api.delete<void>(`/api/auth/api-keys/${id}`),
  // --- syslog export
  syslogSettings: () => api.get<SyslogSettings>('/api/audit/syslog/settings'),
  updateSyslog: (body: SyslogSettingsPayload) => api.put<SyslogSettings>('/api/audit/syslog/settings', body),
  testSyslog: () => api.post<TestResult>('/api/audit/syslog/test'),
  // --- ITSM sync
  itsmConfigs: () => api.get<{ items: ItsmConfig[]; total: number }>('/api/integrations/itsm'),
  createItsmConfig: (body: ItsmConfigPayload) => api.post<ItsmConfig>('/api/integrations/itsm', body),
  updateItsmConfig: (id: number, body: Partial<ItsmConfigPayload>) =>
    api.put<ItsmConfig>(`/api/integrations/itsm/${id}`, body),
  deleteItsmConfig: (id: number) => api.delete<void>(`/api/integrations/itsm/${id}`),
  testItsmConfig: (id: number) => api.post<TestResult>(`/api/integrations/itsm/${id}/test`),
  // --- ingestion connectors
  connectors: () => api.get<IngestionConnectorList>('/api/integrations/ingestion'),
  createConnector: (body: IngestionConnectorPayload) => api.post<IngestionConnector>('/api/integrations/ingestion', body),
  deleteConnector: (id: number) => api.delete<void>(`/api/integrations/ingestion/${id}`),
  pullConnector: (id: number) => api.post<PullResult>(`/api/integrations/ingestion/${id}/pull`),
  ingestedEvents: (params?: { connector_id?: number; actor?: string; action?: string; limit?: number; offset?: number }) =>
    api.get<IngestedEventList>('/api/integrations/ingestion/events', params),
  // --- configuration transfer
  exportConfig: () => api.get<Record<string, unknown>>('/api/config/export'),
  importConfig: (body: { schema_version: number; data: Record<string, unknown>; dry_run: boolean; overwrite: boolean }) =>
    api.post<ConfigImportReport>('/api/config/import', body),
  // --- launch links
  launchLinks: () => api.get<LaunchLinkList>('/api/launch-links'),
  createLaunchLink: (body: { name: string; url: string; description?: string | null }) =>
    api.post<LaunchLink>('/api/launch-links', body),
  deleteLaunchLink: (id: number) => api.delete<void>(`/api/launch-links/${id}`),
  launch: (id: number) => api.post<LaunchResult>(`/api/launch-links/${id}/launch`),
};
