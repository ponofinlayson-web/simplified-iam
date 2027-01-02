export type Role = 'admin' | 'auditor' | 'reviewer';

export type SourceType = 'delimited_file' | 'ldap' | 'entra' | 'web_api' | 'scim' | 'google_workspace';

export interface User {
  id: number;
  username: string;
  email: string | null;
  role: Role;
  is_active: boolean;
  must_change_password: boolean;
  identity_id: number | null;
  last_login_at: string | null;
  created_at: string | null;
  timezone: string | null;
  language: string | null;
}

export interface SetupStatus {
  needs_setup: boolean;
}

export interface CorrelationCriterion {
  account_attr: string;
  identity_attr: string;
  ignore_case: boolean;
}

export interface AttributeMapping {
  identity_attr: string;
  source_attr: string;
  transform: 'none' | 'lower' | 'upper' | 'trim';
}

export interface SchemaAttribute {
  name: string;
  type: 'string' | 'number' | 'boolean' | 'date' | 'json';
  is_entitlement: boolean;
  is_multi_valued: boolean;
}

export interface FileMapping {
  native_id: string;
  account_name?: string | null;
  display_name?: string | null;
  email?: string | null;
  manager?: string | null;
  department?: string | null;
  title?: string | null;
  location?: string | null;
  entitlements: string[];
  /** Columns whose loaded values are privileged access (verified export schema flag). */
  privileged_entitlements?: string[];
}

export interface DelimitedFileConfig {
  delimiter: string;
  has_header: boolean;
  encoding: string;
  skip_lines: number;
  comment_char: string | null;
  multi_value_sep: string;
  columns: string[];
  mapping: FileMapping;
}

export type LdapEncryption = 'none' | 'start_tls' | 'ldaps';

export interface LdapConfig {
  url?: string;
  host?: string;
  port?: number;
  use_tls?: boolean;
  start_tls?: boolean;
  tls_ca_pem?: string;
  tls_verify?: boolean;
  bind_dn: string;
  base_dn: string;
  scope?: 'subtree' | 'one' | 'base';
  filter?: string;
  page_size?: number;
  account_attr?: string;
  entitlements_attr?: string;
  group_base_dn?: string;
  group_filter?: string;
  group_member_attr?: string;
  ignore_bind_account?: boolean;
  /** Phase O2: delta aggregation (default off until proven). */
  delta_enabled?: boolean;
}

/** Phase O2: a source's delta aggregation state (no raw token / cookie is returned). */
export interface SourceDeltaState {
  source_id: number;
  source_type: string;
  delta_enabled: boolean;
  has_state: boolean;
  mechanism: string | null;
  seen_at: string | null;
  watermark: string | null;
  has_delta_link: boolean;
  has_cookie: boolean;
}

export interface LdapTestResult {
  ok: boolean;
  message: string;
  encryption?: string;
  tls_verify?: boolean;
  warnings?: string[];
  sample_count?: number;
  tenant_id?: string;
  client_id?: string;
  authority?: string;
  graph_base?: string;
  /** Phase O: step-by-step connection results (SCIM users / groups, Google token / users). */
  steps?: ConnectionTestStep[];
  /** Phase O: SCIM totals from the test request (directory-wide, not just page 1). */
  total_results?: number;
  groups?: number;
  membership_mode?: string;
  /** Phase O: the mapped rows page 1 produced, for the preview table. */
  records?: PreviewRecord[];
}

export interface ConnectionTestStep {
  step: string;
  ok: boolean;
  message: string;
  count?: number;
  total?: number | null;
}

/** Phase O: a shipped connector preset (HR feed template, Workday RaaS, SuccessFactors). */
export interface SourcePreset {
  code: string;
  label: string;
  source_type: SourceType;
  vendor: string | null;
  description: string | null;
  notes: string[];
  config: Record<string, unknown>;
  correlation_config?: CorrelationCriterion[] | null;
  identity_profile?: Record<string, unknown> | null;
  is_authoritative?: boolean | null;
}

export interface SourcePresetList {
  items: SourcePreset[];
  total: number;
}

/** One column of a verified vendor export schema (what the admin editor renders and saves). */
export interface ExportSchemaColumn {
  name: string;
  description: string;
  /** Mapping hint: the account attribute this column prefills in the wizard (or null). */
  attribute: string | null;
  is_entitlement: boolean;
  is_privileged: boolean;
}

/** A verified vendor export schema, staged per tenant and editable by administrators. */
export interface ExportSchema {
  code: string;
  vendor: string;
  product: string;
  export_name: string;
  format: string;
  delimiter: string;
  docs_url: string;
  reviewed_at: string;
  confidence: 'verified' | 'partial' | 'inferred';
  notes: string[];
  sources: string[];
  columns: ExportSchemaColumn[];
  updated_by: string | null;
  updated_at: string | null;
  edited: boolean;
}

export interface ExportSchemaList {
  items: ExportSchema[];
  total: number;
}export type WebApiAuthType = 'none' | 'basic' | 'bearer' | 'api_key' | 'oauth2_client_credentials';

export interface WebApiAuth {
  type: WebApiAuthType;
  username?: string;
  header_name?: string;
  token_url?: string;
  client_id?: string;
  scope?: string;
}

export type WebApiPaginationType = 'none' | 'limit_offset' | 'cursor' | 'next_link' | 'odata_next_link';

export interface WebApiPagination {
  type: WebApiPaginationType;
  page_size?: number;
  limit_param?: string;
  offset_param?: string;
  offset_unit?: 'records' | 'pages';
  offset_start?: number;
  cursor_param?: string;
  cursor_path?: string;
  next_link_path?: string;
}

export interface WebApiFieldMap {
  native_id?: string;
  account_name?: string;
  display_name?: string;
  email?: string;
  manager?: string;
  department?: string;
  title?: string;
  location?: string;
  first_name?: string;
  last_name?: string;
  is_active?: string;
  [key: string]: string | undefined;
}

export interface WebApiEndpoint {
  endpoint: string;
  method?: 'GET' | 'POST';
  request_body?: unknown;
  record_path?: string;
  field_map?: WebApiFieldMap;
  /** Entitlement names when `mode` is "field" on the entitlements block. */
  name_field?: string;
  description_field?: string;
  type_field?: string;
  type?: string;
}

export interface WebApiEntitlements {
  /** `account_field` reads names off each account; `endpoint` also fetches a catalog. */
  mode: 'account_field' | 'endpoint';
  /** Account-record path holding the entitlement names. Always required. */
  field: string;
  separator?: string;
  endpoint?: string;
  record_path?: string;
  name_field?: string;
  description_field?: string;
  type_field?: string;
  type?: string;
}

export interface WebApiConfig {
  base_url: string;
  auth: WebApiAuth;
  headers?: Record<string, string>;
  accounts: WebApiEndpoint;
  pagination?: WebApiPagination;
  entitlements?: WebApiEntitlements;
  timeout_seconds?: number;
  max_pages?: number;
  allowed_hosts?: string[];
}

export interface WebApiPreview {
  ok: boolean;
  message: string;
  sample_count: number;
  total_seen: number;
  pages: number;
  sample: PreviewRecord[];
}

/** Open-shape config for sources whose type has no dedicated interface (e.g. Entra). */
export type ConnectorConfig = Record<string, unknown>;

export interface Source {
  id: number;
  name: string;
  description: string | null;
  source_type: SourceType;
  owner_identity_id: number | null;
  is_authoritative: boolean;
  is_active: boolean;
  connector_config: DelimitedFileConfig | Record<string, unknown>;
  account_schema: SchemaAttribute[];
  correlation_config: CorrelationCriterion[];
  sync_interval_minutes: number | null;
  next_sync_at: string | null;
  last_sync_at: string | null;
  delete_guard_percent: number;
  has_secret: boolean;
  created_at: string | null;
  updated_at: string | null;
  account_count: number;
  entitlement_count: number;
  identity_profile_id: number | null;
  owner_name?: string | null;
  technician_identity_id?: number | null;
  technician_name?: string | null;
  technician_email?: string | null;
}

export interface SourceList {
  items: Source[];
  total: number;
}

export interface PreviewRecord {
  native_id: string | null;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  manager: string | null;
  department: string | null;
  title: string | null;
  location: string | null;
  entitlements: string[];
  attributes: Record<string, unknown>;
}

export interface PreviewOut {
  columns: string[];
  row_count: number;
  preview: PreviewRecord[];
  delimiter: string;
  has_header: boolean;
}

export interface Account {
  id: number;
  source_id: number;
  native_id: string;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  is_active: boolean;
  is_orphan: boolean;
  identity_id: number | null;
  last_seen_at: string | null;
  entitlements: string[];
}

export interface UncorrelatedAccount {
  id: number;
  source_id: number;
  native_id: string;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  is_active: boolean;
  last_seen_at: string | null;
}

export interface Identity {
  id: number;
  username: string;
  email: string | null;
  display_name: string | null;
  first_name: string | null;
  last_name: string | null;
  manager_identity_id: number | null;
  department: string | null;
  title: string | null;
  location: string | null;
  lifecycle_state: string;
  identity_profile_id: number | null;
  attributes: Record<string, unknown>;
  is_active: boolean;
  created_at: string | null;
  updated_at: string | null;
  account_count: number;
  attribute_source_id?: number | null;
  attribute_source_name?: string | null;
  manager_locked?: boolean;
  account_type?: string | null;
  risk_score?: number;
  risk_level?: string;
  risk_evaluated_at?: string | null;
}

export interface IdentityList {
  items: Identity[];
  total: number;
}

export interface AccountSummary {
  id: number;
  source_id: number;
  native_id: string;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  is_active: boolean;
}

export interface IdentityEntitlement {
  id: number;
  name: string;
  display_name: string | null;
  entitlement_type: string;
  is_privileged: boolean;
  source_id: number;
  accounts: { id: number; native_id: string; source_id: number }[];
}

export interface IdentityAccessProfile {
  id: number;
  name: string;
  description: string | null;
  source_id: number;
  is_active: boolean;
}

export interface TimelineEntry {
  kind: 'lifecycle_event' | 'audit';
  id: number;
  occurred_at: string | null;
  // lifecycle_event
  event_type?: string | null;
  source_name?: string | null;
  privileged?: boolean | null;
  details?: Record<string, unknown> | null;
  // audit
  action?: string | null;
  actor?: string | null;
  audit_details?: Record<string, unknown> | null;
}

export interface TimelineList {
  items: TimelineEntry[];
  total: number;
}

export interface LifecycleEvent {
  id: number;
  event_type: string;
  identity_id: number;
  identity_name: string | null;
  username: string | null;
  source_id: number | null;
  source_name: string | null;
  account_id: number | null;
  entitlement_id: number | null;
  privileged: boolean;
  details: Record<string, unknown>;
  occurred_at: string | null;
}

export interface LifecycleEventList {
  items: LifecycleEvent[];
  total: number;
}

export interface AutomationRule {
  id: number;
  name: string | null;
  event_type: string;
  condition: string;
  condition_value: Record<string, unknown> | null;
  action: string;
  action_config: Record<string, unknown>;
  enabled: boolean;
}

export interface AutomationRuleList {
  items: AutomationRule[];
  total: number;
}

export interface AutomationRulePayload {
  name: string | null;
  event_type: string;
  condition: string;
  condition_value: Record<string, unknown> | null;
  action: string;
  action_config: Record<string, unknown>;
  enabled: boolean;
}

export interface DryRunMatch {
  event_id: number;
  event_type: string;
  identity_id: number;
  occurred_at: string | null;
  would_fire: string;
}

export interface DryRunOut {
  scanned: number;
  matches: number;
  would_fire: DryRunMatch[];
}

export interface IdentityProfile {
  id: number;
  name: string;
  source_id: number;
  priority: number;
  auth_mode: string;
  auth_source_id: number | null;
  pta_username_attr?: string | null;
  attribute_mappings: AttributeMapping[];
  is_active: boolean;
  identity_count: number;
}

/** Catalog role linked to an entitlement, as rendered next to it (Phase F). */
export interface CatalogLinkSummary {
  catalog_role_id: number;
  role_name: string;
  vendor_code: string;
  vendor: string | null;
  product: string | null;
  privileged: boolean;
  privileged_basis: string | null;
  link_method: string;
  confidence: number;
  description: string | null;
  source_url: string | null;
}

export interface Entitlement {
  id: number;
  source_id: number;
  name: string;
  display_name: string | null;
  description: string | null;
  entitlement_type: string;
  is_privileged: boolean;
  attributes: Record<string, unknown>;
  holder_count: number;
  /** False when the privilege rests only on a dormant catalog link (vendor disabled / role retired). */
  effective_privileged: boolean;
  privileged_source: 'catalog' | 'entitlement';
  catalog: CatalogLinkSummary | null;
  /** Phase P: designated owner (the entitlement_owner stage's reviewer); null clears it. */
  owner_identity_id: number | null;
  owner_locked: boolean;
}

export interface EntitlementList {
  items: Entitlement[];
  total: number;
}

export interface Holder {
  id: number;
  native_id: string;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  identity_id: number | null;
}

/** One row of "who has this access?": the holder and the channel (via) that brings it. */
export interface WhoHasEntry {
  identity_id: number;
  username: string;
  display_name: string | null;
  email: string | null;
  lifecycle_state: string;
  via: 'direct' | 'profile' | 'role';
  account_id: number | null;
  account_name: string | null;
  profile_id: number | null;
  profile_name: string | null;
  request_id: number | null;
  granted_at: string | null;
}

export interface AccessProfile {
  id: number;
  name: string;
  description: string | null;
  source_id: number;
  source_name?: string | null;
  owner_identity_id: number | null;
  is_active: boolean;
  entitlements: { id: number; name: string; is_privileged: boolean; entitlement_type: string }[];
  holder_count: number;
  privileged_via_catalog?: CatalogLinkSummary[];
  requestable?: boolean;
  approval_route?: string[] | null;
  route_other_identity_id?: number | null;
  reminder_policy?: Record<string, unknown> | null;
}

export interface SyncRun {
  id: number;
  source_id: number;
  status: 'pending' | 'running' | 'success' | 'failed' | 'cancelled';
  trigger: string;
  started_at: string | null;
  finished_at: string | null;
  stats: Record<string, number>;
  error: string | null;
  logs: string[];
  created_at: string | null;
}

export interface SyncRunList {
  items: SyncRun[];
  total: number;
}

export interface AuditEntry {
  id: number;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  details: Record<string, unknown>;
  ip_address: string | null;
  created_at: string | null;
  prev_hash: string;
  hash: string;
}

export interface AuditList {
  items: AuditEntry[];
  total: number;
}

export interface AuditVerify {
  ok: boolean;
  checked: number;
  first_bad_id: number | null;
}

export interface Kpi {
  label: string;
  value: number;
  hint: string;
}

export interface SyncDayPoint {
  date: string;
  runs: number;
  success: number;
  failed: number;
}

export interface TopEntitlement {
  id: number;
  name: string;
  source: string;
  holders: number;
  privileged: boolean;
}

export interface Dashboard {
  kpis: Record<string, Kpi>;
  sources_by_type: Record<string, number>;
  sync_activity: SyncDayPoint[];
  latest_runs: SyncRun[];
  top_entitlements: TopEntitlement[];
  uncorrelated: Record<string, unknown>;
  recent_audit: AuditEntry[];
  campaign_health: CampaignHealth;
  upcoming_campaigns: CampaignSummary[];
  top_access_profiles: TopAccessProfile[];
  privileged_by_vendor?: PrivilegedByVendor[];
  policy_violations?: { open: number; high: number };
  risk?: { high: number; medium: number; low: number; by_signal: Record<string, number> };
  upcoming_reviews?: UpcomingReview[];
}

export interface UpcomingReview {
  id: number;
  name: string;
  recurrence: string;
  next_run_at: string | null;
  reviewer_mode: string;
}

export interface PrivilegedByVendor {
  vendor_code: string;
  vendor: string | null;
  product: string | null;
  privileged_count: number;
}

export type PrivilegedBasis = 'curated' | 'sensitive_action' | 'vendor_marked' | 'custom' | 'tier' | 'none' | null;

/** Catalog tiers as shipped (Phase F2): a custom role defaults to ``other``. */
export type CatalogTier = 'tier0' | 'tier1' | 'tier2' | 'other';
export type CatalogRoleOrigin = 'native' | 'custom';

export interface CatalogVendorCard {
  code: string;
  vendor: string;
  product: string;
  role_count: number;
  privileged_count: number;
  description_license: string;
  reviewed_at: string;
  docs_url: string;
  enabled: boolean;
}

/** Body of POST /api/catalog/vendors/{code}/roles and PUT /api/catalog/roles/{id} (custom roles). */
export interface CatalogCustomRoleIn {
  key?: string;
  name: string;
  description: string;
  summary?: string | null;
  category?: string;
  tier?: CatalogTier;
  privileged: boolean;
  privileged_detail?: string | null;
  is_default?: boolean;
  source_url?: string | null;
  attributes?: Record<string, unknown>;
}

export interface CatalogRole {
  id: number;
  vendor_code: string;
  vendor: string | null;
  product: string | null;
  name: string;
  category: string;
  tier: string;
  privileged: boolean;
  privileged_basis: PrivilegedBasis;
  is_default: boolean;
  linked_count: number;
  reviewed_at: string | null;
  docs_url: string | null;
  origin: CatalogRoleOrigin;
}

export interface CatalogRoleDetail extends CatalogRole {
  key: string;
  description: string;
  summary: string | null;
  privileged_detail: string | null;
  rationale: string | null;
  source_url: string;
  attributes: Record<string, unknown>;
  actions: string[];
  retired: boolean;
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  override: { privileged: boolean | null; notes: string | null; updated_by: string | null; updated_at: string | null } | null;
  linked: {
    id: number;
    name: string;
    source_id: number;
    source_name: string | null;
    is_privileged: boolean;
    link_method: string;
    confidence: number;
    dismissed: boolean;
  }[];
}

export interface CatalogSuggestion {
  role_id: number;
  vendor_code: string;
  vendor: string | null;
  product: string | null;
  role_name: string;
  confidence: number;
  reason: string;
  method: string;
  privileged: boolean;
}

export interface CatalogPendingSuggestion {
  entitlement_id: number;
  entitlement_name: string;
  source_id: number | null;
  source_name: string | null;
  catalog_role_id: number;
  role_name: string;
  vendor_code: string;
  privileged: boolean;
  confidence: number;
}

export interface CatalogSettings {
  auto_link_enabled: boolean;
  sync_privileged: boolean;
  naming_patterns: Record<string, string[]>;
  updated_at: string | null;
}

export interface CampaignHealth {
  active: number;
  draft: number;
  completed: number;
  items_pending: number;
  completion_percent: number;
  due_soon: number;
  overdue: number;
}

export interface CampaignSummary {
  id: number;
  name: string;
  status: string;
  due_at: string | null;
  reviewer_name: string | null;
  total: number;
  pending: number;
  completion_percent: number;
}

/** Mirrors backend `TopAccessProfile` (schemas/system.py): the dashboard's top-profiles card. */
export interface TopAccessProfile {
  id: number;
  name: string;
  /** Source name, or `#<id>` when the source row is gone. */
  source: string;
  holders: number;
  entitlements: number;
  is_active: boolean;
}

export interface AppSettings {
  app_name: string;
  session_lifetime_minutes: number;
  scheduler_enabled: boolean;
  delete_guard_percent: number;
  max_login_attempts: number;
  lockout_duration_minutes: number;
  env: string;
  database_url_masked: string;
  version: string;
  secret_key_source: string;
}


export type CampaignStatus = 'draft' | 'active' | 'completed' | 'cancelled';
export type CampaignDecision = 'pending' | 'approved' | 'revoked';

export interface CampaignScope {
  all_sources?: boolean;
  source_ids?: number[] | null;
  entitlement_types?: string[] | null;
  identity_ids?: number[] | null;
}

export interface CampaignMetrics {
  total: number;
  pending: number;
  approved: number;
  revoked: number;
  completion_percent: number;
}

export interface Campaign {
  id: number;
  name: string;
  description: string | null;
  status: CampaignStatus;
  scope: CampaignScope;
  reviewer_identity_id: number | null;
  reviewer_name: string | null;
  due_at: string | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
  revoke_route: string[] | null;
  route_other_identity_id: number | null;
  allow_self_review: boolean;
  reminder_policy: Record<string, unknown> | null;
  metrics: CampaignMetrics;
  /** Phase P: empty for a legacy single-stage campaign (the back-compat contract). */
  stages: CampaignStage[];
  stage_progress: StageProgress[];
  signoffs: CampaignSignoff[];
}

/** One stage of a multi-stage campaign (manager → entitlement owner → source owner). */
export interface CampaignStage {
  position: number;
  kind: 'manager' | 'entitlement_owner' | 'source_owner';
  label: string;
}

export interface StageProgress {
  position: number;
  kind: CampaignStage['kind'];
  label: string;
  pending: number;
  approved: number;
  revoked: number;
  skipped: number;
}

/** One reviewer's decision on one item at one stage. */
export interface CampaignItemStageDecision {
  id: number;
  item_id: number;
  stage_position: number;
  decision: 'pending' | 'approved' | 'revoked' | 'skipped';
  reviewer_identity_id: number | null;
  reviewer_name: string | null;
  comment: string | null;
  decided_at: string | null;
  decided_by: string | null;
}

/** A compliance sign-off: statement + the sha256 of the signed campaign summary PDF. */
export interface CampaignSignoff {
  id: number;
  campaign_id: number;
  signer_identity_id: number | null;
  signer_name: string | null;
  statement: string;
  signed_at: string;
  summary_sha256: string;
  created_by: string | null;
}

/** Uploaded evidence metadata (the bytes live on disk; this row is the index). */
export interface EvidenceItem {
  id: number;
  campaign_id: number;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  description: string | null;
  uploaded_by: string;
  uploaded_at: string | null;
}

export interface EvidenceList {
  items: EvidenceItem[];
  total: number;
  total_bytes: number;
}

export interface EvidenceUploadResult {
  evidence_id: number;
  campaign_id: number;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
}

export interface CampaignItem {
  id: number;
  campaign_id: number;
  identity_id: number;
  identity_name: string | null;
  identity_username: string | null;
  identity_email: string | null;
  entitlement_id: number;
  entitlement_name: string | null;
  entitlement_type: string | null;
  is_privileged: boolean;
  privileged_source: 'catalog' | 'entitlement';
  catalog: CatalogLinkSummary | null;
  source_id: number | null;
  source_name: string | null;
  decision: CampaignDecision;
  comment: string | null;
  decided_at: string | null;
  decided_by: string | null;
  created_at: string | null;
  assignee_identity_id?: number | null;
  assignee_name?: string | null;
  self_review_locked?: boolean;
  reassigned_from_identity_id?: number | null;
  reassigned_by?: string | null;
  reassigned_at?: string | null;
  reassignment_reason?: string | null;
  override_id?: number | null;
  /** Phase P: the stage the item is waiting on (1-based; always 1 for a legacy campaign). */
  current_stage?: number;
  stage_decisions?: CampaignItemStageDecision[];
}

export interface ReviewQueueEntry {
  campaign_id: number;
  campaign_name: string;
  campaign_status: string;
  campaign_due_at: string | null;
  item: CampaignItem;
}

export interface ReviewQueue {
  items: ReviewQueueEntry[];
  total: number;
  campaigns: number;
}

export interface ReviewCounts {
  pending: number;
  campaigns: number;
  due_soon: number;
}

export interface GenerateResult {
  generated: number;
  total: number;
  replaced_pending: number;
}

export type EmailSecurity = 'none' | 'starttls' | 'ssl';
export type EmailAuth = 'none' | 'password' | 'oauth2_client';
export type EmailDevSink = 'none' | 'outbox_only';

export interface EmailPreset {
  code: string;
  label: string;
  host: string | null;
  port: number | null;
  security: string;
  auth: string;
  note: string;
  docs_url: string | null;
  username_hint?: string;
  sort_order?: number;
}

export interface AuthSettings {
  enabled: boolean;
  tenant_id: string | null;
  client_id: string | null;
  has_client_secret: boolean;
  authority: string | null;
  redirect_url: string | null;
  auto_provision: boolean;
  default_role: string;
  source: string;
  verified_at: string | null;
  updated_by: string | null;
  updated_at: string | null;
  status: string;
  can_edit: boolean;
  configured: boolean;
  authority_url: string;
  redirect_uri: string;
}

export interface AuthSettingsPayload {
  enabled: boolean;
  tenant_id: string | null;
  client_id: string | null;
  client_secret?: string | null;
  authority: string | null;
  redirect_url: string | null;
  auto_provision: boolean;
  default_role: string;
}

export interface AuthTestConnectionStep {
  step: string;
  ok: boolean;
  detail: string;
}

export interface AuthTestConnectionResult {
  ok: boolean;
  steps: AuthTestConnectionStep[];
  error_code: string | null;
  message: string | null;
}

export interface EmailSettings {
  enabled: boolean;
  preset: string;
  host: string | null;
  port: number | null;
  security: string;
  auth: string;
  username: string | null;
  has_secret: boolean;
  oauth2_tenant: string | null;
  oauth2_client_id: string | null;
  has_oauth2_client_secret: boolean;
  oauth2_scope: string | null;
  oauth2_token_url: string | null;
  from_email: string | null;
  from_name: string | null;
  reply_to: string | null;
  envelope_from: string | null;
  helo_hostname: string | null;
  timeout_seconds: number;
  verify_tls: boolean;
  has_tls_ca: boolean;
  headers: Record<string, string>;
  dev_sink: string;
  source: string;
  verified_at: string | null;
  updated_by: string | null;
  updated_at: string | null;
  status: string;
  can_edit: boolean;
}

export interface EmailSettingsPayload {
  enabled: boolean;
  preset: string;
  host: string | null;
  port: number | null;
  security: string;
  auth: string;
  username: string | null;
  secret?: string | null;
  oauth2_tenant: string | null;
  oauth2_client_id: string | null;
  oauth2_client_secret?: string | null;
  oauth2_scope: string | null;
  oauth2_token_url: string | null;
  from_email: string | null;
  from_name: string | null;
  reply_to: string | null;
  envelope_from: string | null;
  helo_hostname: string | null;
  timeout_seconds: number;
  verify_tls: boolean;
  tls_ca_pem?: string | null;
  headers: Record<string, string>;
  dev_sink: string;
}

export interface EmailTestStep {
  step: string;
  ok: boolean;
  detail: string;
}

export interface EmailTestConnectionResult {
  ok: boolean;
  steps: EmailTestStep[];
  error_code: string | null;
  message: string | null;
}

export interface EmailTestMessageResult {
  id: number;
  to: string[];
  subject: string;
  status: string;
  message_id: string | null;
}

export interface EmailNotificationSettings {
  campaign_launched: boolean;
  campaign_reminder: boolean;
  campaign_overdue: boolean;
  campaign_completed: boolean;
  campaign_cancelled: boolean;
  sync_failed_alert: boolean;
  reminder_days_before: number[];
  overdue_escalate_to_admins: boolean;
}

export interface EmailMessage {
  id: number;
  to: string[];
  cc: string[];
  subject: string;
  template_key: string | null;
  reference_type: string | null;
  reference_id: string | null;
  status: string;
  skip_reason: string | null;
  attempts: number;
  last_error_code: string | null;
  last_error: string | null;
  sent_at: string | null;
  message_id: string | null;
  created_at: string;
  last_attempt_at: string | null;
}

export interface EmailMessageDetail extends EmailMessage {
  body_text: string;
  body_html: string | null;
  context: Record<string, unknown>;
}

export interface EmailMessageList {
  items: EmailMessage[];
  total: number;
}

export interface EmailPumpResult {
  claimed: number;
  sent: number;
  skipped: number;
  failed: number;
  retried: number;
  cancelled: number;
}

// ---------------------------------------------------------------------------------------------
// Phase H — identity precedence, routing, certification independence, remediation, policies
// ---------------------------------------------------------------------------------------------

export interface PrecedenceSource {
  id: number;
  name: string;
  source_type: string;
  rank: number;
  account_count: number;
  identities: number;
  has_profile: boolean;
  profile_name: string | null;
}

export interface PrecedenceOut {
  order: PrecedenceSource[];
  source_ids: number[];
  authoritative_missing_profile: PrecedenceSource[];
  non_authoritative: PrecedenceSource[];
  updated_by: string | null;
  updated_at: string | null;
  total_identities: number;
  unclaimed_identities: number;
}

/** A manager change in the impact sample: the ids and the names behind them (null = cleared). */
export interface PrecedenceManagerChange {
  before: number | null;
  after: number | null;
  before_name: string | null;
  after_name: string | null;
}

export interface PrecedenceImpactSample {
  identity_id: number;
  username: string;
  display_name: string | null;
  from_source_id: number | null;
  to_source_id: number | null;
  manager: PrecedenceManagerChange | null;
  fields: string[] | null;
}

export interface PrecedenceImpact {
  order: number[];
  source_ids: number[];
  attribute_source_changed: number;
  manager_changed: number;
  value_changes: number;
  identities_affected: number;
  unchanged: boolean;
  sample: PrecedenceImpactSample[];
}

export interface PrecedenceRecompute {
  identities: number;
  attribute_source_changed: number;
  manager_changed: number;
  value_changes: number;
  changes: Record<string, unknown>[];
}

export interface PrecedenceApplied extends PrecedenceOut {
  recompute: PrecedenceRecompute;
}

export interface IdentityAttributeSource {
  identity_id: number;
  source_id: number | null;
  source_name: string | null;
  rank: number | null;
  authoritative: boolean;
  fields: string[];
  manual_fields: string[];
}

export type RouteRole = 'manager' | 'source_owner' | 'technician' | 'administrator' | 'other';

export interface RoutingSettings {
  default_revoke_route: string[];
  default_approval_route: string[];
  default_fulfilment_route: string[];
  default_technician_identity_id: number | null;
  default_technician_name: string | null;
  fallback_to_admins: boolean;
  allow_self_review: boolean;
  allow_on_behalf: boolean;
  require_justification: boolean;
  max_open_per_identity: number;
  updated_by: string | null;
  updated_at: string | null;
}

export interface RoutingSettingsPayload {
  default_revoke_route: string[];
  default_approval_route: string[];
  default_fulfilment_route: string[];
  default_technician_identity_id: number | null;
  fallback_to_admins: boolean;
  allow_self_review: boolean;
  allow_on_behalf: boolean;
  require_justification: boolean;
  max_open_per_identity: number;
}

export interface RoutePreview {
  role: string | null;
  identity_id: number | null;
  identity_name: string | null;
  is_admin_fallback: boolean;
  roles_tried: string[];
  skipped: { role: string; reason: string }[];
}

export interface RoutingIdentity {
  id: number;
  username: string;
  display_name: string | null;
  email: string | null;
}

export type ReassignTarget = 'manager' | 'source_owner' | 'technician' | 'other';

export interface ReassignPayload {
  item_ids: number[];
  target_role: ReassignTarget;
  target_identity_id?: number | null;
  reason: string;
}

export interface ReassignResult {
  reassigned: number;
  items: {
    id: number;
    assignee_identity_id: number | null;
    reassigned_from_identity_id: number | null;
  }[];
}

export interface OverrideRequest {
  reference_type?: 'campaign_item' | 'access_request_approval';
  reference_id: number;
  reason: string;
  requested_for_identity_id?: number | null;
}

export interface SelfReviewOverride {
  id: number;
  reference_type: string;
  reference_id: number;
  campaign_id: number | null;
  access_request_id: number | null;
  requested_for_identity_id: number | null;
  requested_for_name: string | null;
  reason: string;
  status: 'pending' | 'approved' | 'rejected' | 'cancelled' | string;
  requested_by: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  created_at: string;
}

export interface OverrideList {
  items: SelfReviewOverride[];
  total: number;
}

export type TaskStatus = 'open' | 'done' | 'detected' | 'cancelled' | string;

export interface RemediationTask {
  id: number;
  kind: string;
  status: TaskStatus;
  verification: string;
  campaign_id: number | null;
  campaign_name: string | null;
  campaign_item_id: number | null;
  identity_id: number;
  identity_name: string | null;
  identity_username: string | null;
  identity_email: string | null;
  entitlement_id: number;
  entitlement_name: string | null;
  entitlement_type: string | null;
  source_id: number | null;
  source_name: string | null;
  assignee_identity_id: number | null;
  assignee_name: string | null;
  route_used: { role?: string; roles_tried?: string[]; skipped?: unknown[]; [key: string]: unknown };
  decided_by: string | null;
  decided_at: string | null;
  decided_comment: string | null;
  done_by: string | null;
  done_at: string | null;
  done_note: string | null;
  detected_at: string | null;
  cancelled_by: string | null;
  cancelled_at: string | null;
  cancel_note: string | null;
  last_verified_at: string | null;
  created_at: string;
  accounts: RemediationTaskAccount[];
  access_request_id?: number | null;
  entitlements?: Record<string, unknown>[];
}

export interface RemediationTaskAccount {
  id: number;
  native_id: string;
  account_name: string | null;
  display_name: string | null;
  email: string | null;
  source_id: number;
  source_name: string | null;
  attributes: Record<string, unknown>;
}

export interface TaskList {
  items: RemediationTask[];
  total: number;
  counts: Record<string, number>;
}

export interface MyTasks {
  identity_id: number | null;
  tasks: RemediationTask[];
  reviews: {
    id: number;
    campaign_id: number;
    campaign_name: string | null;
    identity_id: number;
    entitlement_id: number;
    reassignment_reason: string | null;
  }[];
  locked: number;
}

export type RepeatUnit = 'minutes' | 'hours' | 'days' | 'weeks' | 'months';

export interface NotificationPolicy {
  event_key: string;
  label: string;
  enabled: boolean;
  repeat_every: number;
  repeat_unit: RepeatUnit;
  repeat_label: string;
  max_repeats: number | null;
  max_label: string;
  escalate_after_repeats: number | null;
  escalate_label: string;
  digest: boolean;
  repeat_while_pending_gt: number;
  repeat_while_label: string;
  subject: string;
  intro_text: string;
  default_subject: string;
  default_intro_text: string;
}

export interface NotificationPolicyPayload {
  enabled: boolean;
  repeat_every: number;
  repeat_unit: RepeatUnit;
  max_repeats: number | null;
  escalate_after_repeats: number | null;
  digest: boolean;
  repeat_while_pending_gt: number;
  subject: string;
  intro_text: string;
}

export type RuleScopeKind = 'all' | 'source' | 'access_profile' | 'privileged_only';
export type RecipientRole = 'manager' | 'source_owner' | 'technician' | 'administrator' | 'other';

export interface ExtraRecipient {
  type: 'role' | 'identity';
  role: RecipientRole | null;
  identity_id: number | null;
}

export interface NotificationRule {
  id: number;
  name: string | null;
  event_key: string;
  scope_kind: RuleScopeKind;
  source_id: number | null;
  access_profile_id: number | null;
  extra_recipients: ExtraRecipient[];
  subject: string | null;
  intro_text: string | null;
  enabled: boolean;
}

export interface NotificationRuleList {
  items: NotificationRule[];
  total: number;
}

export interface NotificationRulePayload {
  name: string | null;
  event_key: string;
  scope_kind: RuleScopeKind;
  source_id: number | null;
  access_profile_id: number | null;
  extra_recipients: ExtraRecipient[];
  subject: string | null;
  intro_text: string | null;
  enabled: boolean;
}

export interface EmailBranding {
  signature: string | null;
  logo_url: string | null;
  logo_alt: string | null;
  brand_color: string | null;
  updated_by: string | null;
  updated_at: string | null;
}

export interface EmailBrandingPayload {
  signature: string | null;
  logo_url: string | null;
  logo_alt: string | null;
  brand_color: string | null;
}

export interface NotificationTemplate {
  event_key: string;
  label: string;
  subject: string;
  intro_text: string;
}

export interface NotificationPlaceholder {
  name: string;
  help: string;
}

export interface ReminderState {
  id: number;
  event_key: string;
  reference_type: string;
  reference_id: string | number;
  recipient_user_id: number | null;
  recipient_username: string | null;
  occurrence: number;
  first_sent_at: string | null;
  last_sent_at: string | null;
  next_due_at: string | null;
  escalated_at: string | null;
  closed_at: string | null;
}

export interface ReminderStateList {
  items: ReminderState[];
  total: number;
}

export interface ScanResult {
  sent: number;
  escalations: number;
  campaigns: number;
  tasks: number;
  overrides: number;
  closed?: number;
}

export interface NotificationItem {
  id: number;
  kind: string;
  title: string;
  body: string;
  reference_type: string | null;
  reference_id: string | null;
  link: string | null;
  created_at: string | null;
  read_at: string | null;
}

export interface NotificationInbox {
  items: NotificationItem[];
  total: number;
  unread: number;
}

// ------------------------------------------------------------------------------------------
// Access requests (Phase H run 2)
// -----------------------------------------------------------------------------------------

export type RequestStatus =
  | 'pending'
  | 'pending_override'
  | 'approved'
  | 'rejected'
  | 'cancelled'
  | 'fulfilled'
  | 'scheduled'
  | 'expired';

export type RequestApprovalStatus = 'pending' | 'locked' | 'approved' | 'rejected' | 'skipped';

export interface RequestEntitlement {
  id: number;
  name: string;
  display_name: string | null;
  is_privileged: boolean;
  entitlement_type: string;
  catalog?: CatalogLinkSummary | null;
}

export interface RequestApproval {
  id: number;
  role: string;
  assignee_identity_id: number | null;
  assignee_name: string | null;
  assignee_email: string | null;
  delegated_from_identity_id: number | null;
  delegated_from_name: string | null;
  status: RequestApprovalStatus;
  skip_reason: string | null;
  comment: string | null;
  decided_at: string | null;
  decided_by: string | null;
  override_id: number | null;
  reassigned: boolean;
  reassigned_from_identity_id: number | null;
  reassigned_by: string | null;
  reassigned_at: string | null;
  reassignment_reason: string | null;
}

export interface RequestComment {
  id: number;
  author: string;
  author_user_id: number;
  body: string;
  created_at: string;
}

export interface RequestTimelineEvent {
  at: string;
  event: string;
  by: string | null;
}

export interface RequestChecklistItem {
  id: number;
  name: string;
  display_name: string | null;
  is_privileged: boolean;
  entitlement_type: string;
  held: boolean;
  identity_name: string | null;
}

export interface AccessRequest {
  id: number;
  status: RequestStatus;
  identity_id: number;
  identity: { id: number; username: string; display_name: string | null; email: string | null } | null;
  requested_by_user_id: number;
  requested_by: string | null;
  requested_by_identity_id: number | null;
  on_behalf: boolean;
  access_profile_id: number;
  access_profile: {
    id: number;
    name: string;
    description: string | null;
    source_id: number;
    is_active: boolean;
    requestable: boolean;
    approval_route: string[] | null;
    route_other_identity_id: number | null;
    entitlements: RequestEntitlement[];
  } | null;
  source_id: number;
  source_name: string | null;
  justification: string | null;
  starts_at: string | null;
  expires_at: string | null;
  approved_at: string | null;
  decided_at: string | null;
  closed_at: string | null;
  created_at: string;
  fulfilment_task_id: number | null;
  fulfilment_task: RemediationTask | null;
  fulfilment_checklist: RequestChecklistItem[];
  cancelled_by_user_id: number | null;
  approvals: RequestApproval[];
  overrides: SelfReviewOverride[];
  comments: RequestComment[];
  timeline: RequestTimelineEvent[];
}

export interface RequestListRow {
  id: number;
  status: RequestStatus;
  identity_id: number;
  identity_username: string | null;
  identity_name: string | null;
  identity_email: string | null;
  requested_by_user_id: number;
  requested_by: string | null;
  on_behalf: boolean;
  access_profile_id: number;
  profile_name: string | null;
  source_id: number;
  source_name: string | null;
  justification: string | null;
  starts_at: string | null;
  expires_at: string | null;
  approved_at: string | null;
  decided_at: string | null;
  closed_at: string | null;
  created_at: string;
  fulfilment_task_id: number | null;
  needs_override: boolean;
  pending_approvals: number;
  my_approval_id: number | null;
  my_approval_status: RequestApprovalStatus | null;
  my_role: string | null;
}

export interface RequestList {
  items: RequestListRow[];
  total: number;
}

export interface RequestStats {
  open: number;
  pending_override: number;
  awaiting_fulfilment: number;
  fulfilled_30d: number;
  rejected_30d: number;
  scheduled: number;
  expiring_30d: number;
}

export interface PendingApprovalCard {
  approval_id: number;
  role: string;
  status: RequestApprovalStatus;
  locked: boolean;
  lock_reason: string | null;
  request_id: number;
  request_status: RequestStatus;
  identity_id: number;
  identity_name: string | null;
  identity_email: string | null;
  requested_by: string | null;
  on_behalf: boolean;
  profile_id: number;
  profile_name: string | null;
  source_id: number;
  source_name: string | null;
  justification: string | null;
  created_at: string;
  policy_flags?: PolicyConflict[] | null;
  entitlements: RequestEntitlement[];
}

export interface PendingApprovals {
  items: PendingApprovalCard[];
  total: number;
}

export interface RequestRouteStep {
  role: string;
  assignee_identity_id: number | null;
  assignee_name: string | null;
  delegated_from_identity_id: number | null;
  delegated_from_name: string | null;
  locked: boolean;
  lock_reason: string | null;
}

export interface RequestRouting {
  access_profile_id: number;
  identity_id: number;
  roles: string[];
  steps: RequestRouteStep[];
  skipped: { role: string; reason: string }[];
  admin_fallback: boolean;
  needs_override: boolean;
  sentence: string;
}

export interface RequestCreatePayload {
  access_profile_id: number;
  identity_id?: number | null;
  justification?: string | null;
  comment?: string | null;
  starts_at?: string | null;
  expires_at?: string | null;
}

export interface BulkRequestItem {
  access_profile_id: number;
  identity_id?: number | null;
  justification?: string | null;
  comment?: string | null;
  starts_at?: string | null;
  expires_at?: string | null;
}

export interface BulkRequestPayload {
  items: BulkRequestItem[];
  comment?: string | null;
}

export interface BulkRequestCreated {
  id: number;
  access_profile_id: number;
  identity_id: number;
  status: RequestStatus;
  starts_at?: string | null;
  expires_at?: string | null;
}

export interface BulkRequestFailed {
  index: number;
  code: string | null;
  detail: string;
}

export interface BulkRequestResult {
  created: BulkRequestCreated[];
  failed: BulkRequestFailed[];
}

export type DelegationStatus = 'active' | 'cancelled' | 'ended';

export interface Delegation {
  id: number;
  delegator_identity_id: number;
  delegator_name: string | null;
  delegate_identity_id: number;
  delegate_name: string | null;
  starts_at: string;
  ends_at: string;
  reason: string;
  status: DelegationStatus;
  cancelled_by: string | null;
  cancelled_at: string | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface DelegationCreatePayload {
  delegate_identity_id: number;
  delegator_identity_id?: number | null;
  starts_at: string;
  ends_at: string;
  reason: string;
}

export interface DelegationList {
  items: Delegation[];
  total: number;
}

// ---- Phase I: separation-of-duties policies, violations and risk --------------------------------

export type SodSeverity = 'medium' | 'high';
export type SodEnforcement = 'block' | 'warn';

export interface SodSideMember {
  type: string;
  ref: string;
  label: string;
  entitlement_id?: number | null;
  access_profile_id?: number | null;
  catalog_key?: string | null;
  catalog_role_id?: number | null;
  found: boolean;
  entitlement_count: number;
}

export interface SodPolicy {
  id: number;
  name: string;
  description: string | null;
  severity: SodSeverity;
  enforcement: SodEnforcement;
  is_active: boolean;
  owner_identity_id: number | null;
  owner_name: string | null;
  side_a: SodSideMember[];
  side_b: SodSideMember[];
  source_scope: number[] | null;
  is_example: boolean;
  created_by: string | null;
  last_evaluated_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  open_violations: number;
  acknowledged_violations: number;
  violation_counts: { open: number; acknowledged: number };
}

export interface SodPolicyList {
  items: SodPolicy[];
  total: number;
}

export interface SodSideMemberIn {
  type: string;
  entitlement_id?: number | null;
  access_profile_id?: number | null;
  catalog_key?: string | null;
  catalog_role_id?: number | null;
  label?: string | null;
}

export interface SodPolicyCreate {
  name: string;
  description?: string | null;
  severity: SodSeverity;
  enforcement: SodEnforcement;
  is_active: boolean;
  owner_identity_id?: number | null;
  side_a: SodSideMemberIn[];
  side_b: SodSideMemberIn[];
  source_scope?: number[] | null;
}

export interface SodViolation {
  id: number;
  policy_id: number;
  policy_name: string | null;
  policy_enforcement: string | null;
  identity_id: number;
  identity_name: string | null;
  identity_email: string | null;
  department: string | null;
  evidence: { side_a: unknown[]; side_b: unknown[] };
  severity: string;
  status: string;
  ack_note: string | null;
  ack_by: string | null;
  ack_at: string | null;
  ack_until: string | null;
  first_seen_at: string | null;
  last_seen_at: string | null;
  resolved_at: string | null;
}

export interface SodViolationList {
  items: SodViolation[];
  total: number;
  counts: { open: number; acknowledged: number; resolved: number };
}

export interface PolicyConflict {
  policy_id: number;
  policy_name: string;
  severity: string;
  enforcement: string;
  evidence: { side_a: unknown[]; side_b: unknown[] };
}

export interface PolicyCheck {
  blocked: boolean;
  violations: PolicyConflict[];
  warnings: PolicyConflict[];
}

export interface RiskSignal {
  id?: number | null;
  identity_id?: number | null;
  signal: string;
  label?: string | null;
  description?: string | null;
  severity: string;
  score: number;
  details: Record<string, unknown>;
  first_seen_at?: string | null;
  last_seen_at?: string | null;
  resolved_at?: string | null;
}

export interface RiskIdentity {
  id: number;
  username: string;
  display_name: string | null;
  email: string | null;
  department: string | null;
  lifecycle_state: string | null;
  account_type: string;
  risk_score: number;
  risk_level: string;
  risk_evaluated_at: string | null;
  signals: RiskSignal[];
}

export interface RiskList {
  items: RiskIdentity[];
  total: number;
}

export interface RiskSummary {
  high: number;
  medium: number;
  low: number;
  by_signal: Record<string, number>;
  labels: Record<string, string>;
}

export interface RiskSettings {
  dormant_after_days: number;
  privileged_count_threshold: number;
  service_account_patterns: string[];
  weights: Record<string, number>;
  medium_threshold: number;
  high_threshold: number;
  enabled: Record<string, boolean>;
  updated_by: string | null;
  updated_at: string | null;
  default_weights: Record<string, number>;
  default_patterns: string[];
  default_thresholds: Record<string, number>;
  signal_labels: Record<string, string>;
}

// --- Phase J: campaign templates, scheduled reports and the scheduler -------------------------

export type ReviewerMode = 'fixed' | 'manager';
export type OnDueAction = 'none' | 'auto_approve' | 'escalate';
export type TemplateRecurrence = 'none' | 'weekly' | 'monthly' | 'quarterly' | 'yearly';

export interface CampaignTemplate {
  id: number;
  name: string;
  description: string | null;
  scope: CampaignScope;
  reviewer_mode: ReviewerMode;
  reviewer_identity_id: number | null;
  reviewer_name: string | null;
  fallback_reviewer_identity_id: number | null;
  fallback_reviewer_name: string | null;
  due_in_days: number;
  reminder_days_before: number[] | null;
  on_due: OnDueAction;
  recurrence: TemplateRecurrence;
  recurrence_day: number | null;
  start_enabled: boolean;
  is_active: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface CampaignTemplateList {
  items: CampaignTemplate[];
  total: number;
}

export interface CampaignTemplateRun {
  id: number;
  template_id: number;
  scheduled_for: string;
  started_at: string | null;
  finished_at: string | null;
  status: string;
  summary: { campaigns?: unknown[]; skipped_identities?: number[]; error?: string };
}

export interface CampaignTemplateRunList {
  items: CampaignTemplateRun[];
  total: number;
}

export interface ReportRegistryItem {
  key: string;
  name: string;
  description: string;
}

export type ReportCadence = 'daily' | 'weekly' | 'monthly';

export interface ScheduledReport {
  id: number;
  report_key: string;
  name: string;
  cadence: ReportCadence;
  weekday: number | null;
  day_of_month: number | null;
  time_of_day: string;
  recipient_user_ids: number[];
  extra_recipients: string[];
  is_active: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  created_by: string | null;
  created_at: string | null;
}

export interface ScheduledReportList {
  items: ScheduledReport[];
  total: number;
}

export interface ReportRun {
  id: number;
  report_key: string;
  schedule_id: number | null;
  requested_by: string | null;
  scheduled_for: string | null;
  started_at: string | null;
  finished_at: string | null;
  status: string;
  row_count: number;
  file_size: number;
  error: string | null;
  created_at: string | null;
}

export interface ReportRunList {
  items: ReportRun[];
  total: number;
}

export interface SchedulerJob {
  name: string;
  last_run_at: string | null;
  duration: number | null;
  last_error: string | null;
  holder: string | null;
}

export interface SchedulerOut {
  enabled: boolean;
  tick_seconds: number;
  jobs: SchedulerJob[];
}

// --- Phase J run 2: production readiness ------------------------------------------------

export type ReadinessStatus = 'pass' | 'warn' | 'fail';

export interface ReadinessItem {
  key: string;
  label: string;
  status: ReadinessStatus;
  detail: string;
}


// --- Phase U: UX / i18n / scale --------------------------------------------------------

export interface SearchItem {
  type: string;
  id: number | string;
  label: string;
  href: string;
}

export interface SearchResult {
  identities: SearchItem[];
  accounts: SearchItem[];
  entitlements: SearchItem[];
  sources: SearchItem[];
  access_profiles: SearchItem[];
  campaigns: SearchItem[];
  catalog_roles: SearchItem[];
  requests: SearchItem[];
}

export interface SavedView {
  id: number;
  user_id: number;
  page: string;
  name: string;
  filters: Record<string, unknown>;
  columns: string[] | null;
  sort: { key: string; direction: 'asc' | 'desc' } | null;
  is_default: boolean;
  created_at: string;
  updated_at: string | null;
}

export interface SavedViewIn {
  page: string;
  name: string;
  filters: Record<string, unknown>;
  columns?: string[] | null;
  sort?: { key: string; direction: 'asc' | 'desc' } | null;
  is_default?: boolean;
}

export interface SavedViewUpdate {
  name?: string;
  is_default?: boolean;
}

export interface BulkItemFailed {
  id: number;
  detail: string;
}

export interface BulkResult {
  done: number[];
  failed: BulkItemFailed[];
}

export interface UiSettings {
  default_timezone: string;
  default_language: string;
}

export interface UiSettingsIn {
  default_timezone: string;
  default_language: string;
}

// ------------------------------------------------------------------------------------------
// Phase M: business roles, birthright, role certification, co-occurrence suggestions
// ------------------------------------------------------------------------------------------

export interface BusinessRoleProfile {
  id: number;
  name: string;
  source_id: number;
}

export interface BusinessRoleMember {
  id: number;
  username: string;
  display_name: string | null;
  email: string | null;
  lifecycle_state: string;
  source: 'rule' | 'manual';
}

export interface BusinessRole {
  id: number;
  name: string;
  description: string | null;
  owner_identity_id: number | null;
  is_active: boolean;
  birthright_enabled: boolean;
  membership_rule: Record<string, unknown> | null;
  access_profiles: BusinessRoleProfile[];
  members: BusinessRoleMember[];
  member_count: number;
}

export interface BusinessRoleIn {
  name: string;
  description?: string | null;
  owner_identity_id?: number | null;
  is_active?: boolean;
  birthright_enabled?: boolean;
  membership_rule?: Record<string, unknown> | null;
  access_profile_ids?: number[];
}

export interface BirthrightResult {
  auto_approved: number;
  routed: number;
  skipped: number;
}

export interface CooccurrenceSuggestion {
  name: string;
  access_profile_ids: number[];
  profile_names: string[];
  shared_holder_count: number;
}

export interface RoleCertificationItem {
  id: number;
  identity_id: number;
  decision: 'pending' | 'keep' | 'remove';
  comment: string | null;
  decided_at: string | null;
  decided_by: string | null;
  identity_display_name: string | null;
  identity_username: string;
}

export interface RoleCertification {
  id: number;
  business_role_id: number;
  name: string;
  description: string | null;
  status: 'draft' | 'active' | 'completed' | 'cancelled';
  reviewer_identity_id: number | null;
  due_at: string | null;
  created_by: string | null;
  completed_at: string | null;
  total: number;
  pending: number;
  kept: number;
  removed: number;
  items: RoleCertificationItem[];
}

export interface RoleCertificationIn {
  business_role_id: number;
  name: string;
  description?: string | null;
  reviewer_identity_id?: number | null;
  due_at?: string | null;
}

// ---------------------------------------------------------------- Phase Q integrations

export interface Webhook {
  id: number;
  name: string;
  url: string;
  enabled: boolean;
  events: string[];
  has_secret: boolean;
  created_by: string | null;
  last_delivery_at: string | null;
  last_error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface WebhookPayload {
  name: string;
  url: string;
  events: string[];
  enabled: boolean;
  secret?: string | null;
}

export interface WebhookList {
  items: Webhook[];
  total: number;
}

export interface EventDelivery {
  id: number;
  webhook_id: number;
  audit_entry_id: number | null;
  event_type: string;
  status: 'pending' | 'sending' | 'delivered' | 'exhausted';
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  delivered_at: string | null;
  created_at: string | null;
}

export interface EventDeliveryList {
  items: EventDelivery[];
  total: number;
}

export interface EventDomainDoc {
  domain: string;
  description: string;
  actions: string[];
}

export interface TestResult {
  ok: boolean;
  error?: string | null;
}

export interface ApiKey {
  id: number;
  name: string;
  prefix: string;
  role: Role;
  username: string;
  created_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
}

export interface ApiKeyCreated extends ApiKey {
  secret: string;
}

export interface ApiKeyList {
  items: ApiKey[];
  total: number;
}

export interface SyslogSettings {
  enabled: boolean;
  host: string | null;
  port: number;
  protocol: 'udp' | 'tcp';
  facility: number;
  app_name: string;
  max_batch: number;
  source: string;
  updated_at: string | null;
  cursor: number;
}

export interface SyslogSettingsPayload {
  enabled: boolean;
  host?: string | null;
  port?: number;
  protocol?: 'udp' | 'tcp';
  facility?: number;
  app_name?: string;
  max_batch?: number;
}

export interface ItsmConfig {
  id: number;
  name: string;
  kind: 'servicenow' | 'jira';
  base_url: string;
  username: string | null;
  has_credential: boolean;
  table: string;
  project: string | null;
  issue_type: string;
  verify_tls: boolean;
  enabled: boolean;
  sync_on_create: boolean;
  last_test_at: string | null;
  last_test_ok: boolean | null;
  updated_at: string | null;
}

export interface ItsmConfigPayload {
  name: string;
  kind: string;
  base_url: string;
  username?: string | null;
  credential?: string | null;
  table?: string;
  project?: string | null;
  issue_type?: string;
  verify_tls?: boolean;
  enabled?: boolean;
  sync_on_create?: boolean;
}

export interface IngestionConnector {
  id: number;
  name: string;
  kind: 'entra_signins' | 'cloudtrail' | 'okta';
  enabled: boolean;
  config: Record<string, unknown>;
  has_credential: boolean;
  interval_minutes: number;
  last_pulled_at: string | null;
  last_error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface IngestionConnectorList {
  items: IngestionConnector[];
  total: number;
}

export interface IngestionConnectorPayload {
  name: string;
  kind: string;
  enabled?: boolean;
  config?: Record<string, unknown>;
  credential?: Record<string, unknown> | null;
  interval_minutes?: number;
}

export interface IngestedEvent {
  id: number;
  connector_id: number;
  connector_name: string | null;
  occurred_at: string | null;
  actor: string | null;
  actor_ip: string | null;
  action: string;
  target: string | null;
  identity_id: number | null;
  created_at: string | null;
}

export interface IngestedEventList {
  items: IngestedEvent[];
  total: number;
}

export interface PullResult {
  fetched: number;
  inserted: number;
  duplicates: number;
  error?: string | null;
}

export interface ConfigTransferSection {
  created: number;
  updated: number;
  skipped: number;
}

export interface ConfigImportReport {
  dry_run: boolean;
  overwrite: boolean;
  sections: Record<string, ConfigTransferSection>;
  created: number;
  updated: number;
  skipped: number;
}

export interface LaunchLink {
  id: number;
  name: string;
  url: string;
  description: string | null;
  source_id: number | null;
  enabled: boolean;
  created_by: string | null;
  launch_count: number;
  last_launched_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface LaunchLinkList {
  items: LaunchLink[];
  total: number;
}

export interface LaunchResult {
  url: string;
  launched: boolean;
}
