import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, CheckCircle2, Download, FileSignature, Lock, Play, RefreshCw, UserCog, XCircle } from 'lucide-react';
import { campaignsApi, overridesApi } from '../api';
import { ApiError } from '../api/client';
import type { Campaign, CampaignItem } from '../api/types';
import { errorMessage } from '../hooks/useAsync';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Modal,
  PageSkeleton,
  Select,
  Stat,
  Tabs,
  Textarea,
  useToast,
} from '../components/ui';
import type { Column } from '../components/ui';
import { DecisionBadge, ProgressBar, StatusBadge, formatDue } from '../components/campaigns/CampaignBits';
import { StageTimeline } from '../components/campaigns/StageTimeline';
import { EvidencePanel } from '../components/campaigns/EvidencePanel';
import { SignoffPanel } from '../components/campaigns/SignoffPanel';
import { ReassignModal } from '../components/campaigns/ReassignModal';
import { ROLE_LABEL } from '../components/governance/RoutingCard';

type TabKey = 'overview' | 'queue' | 'items' | 'evidence' | 'signoffs' | 'report';

const SELF_REVIEW_CODE = 'self_review_requires_override';

export function CampaignDetail() {
  const { id } = useParams<{ id: string }>();
  const { toast } = useToast();
  const { t } = useTranslation();
  const { user } = useAuth();
  const campaignId = Number(id);
  const isAdmin = user?.role === 'admin';
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [tab, setTab] = useState<TabKey>('overview');
  const [items, setItems] = useState<CampaignItem[]>([]);
  const [decisionFilter, setDecisionFilter] = useState('');
  const [stageFilter, setStageFilter] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<CampaignItem | null>(null);
  const [comment, setComment] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [reassignTarget, setReassignTarget] = useState<CampaignItem[] | null>(null);
  const [selected, setSelected] = useState<Set<string | number>>(new Set());
  const [lockedNotice, setLockedNotice] = useState<CampaignItem | null>(null);
  const [overrideTarget, setOverrideTarget] = useState<CampaignItem | null>(null);
  const [overrideReason, setOverrideReason] = useState('');
  const [overrideError, setOverrideError] = useState<string | null>(null);

  const isReviewer = Boolean(
    user?.identity_id && campaign?.reviewer_identity_id === user.identity_id,
  );
  const canDecide = isAdmin || isReviewer;

  const load = useCallback(async () => {
    if (!Number.isFinite(campaignId)) return;
    setError(null);
    try {
      setCampaign(await campaignsApi.get(campaignId));
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [campaignId]);

  const loadItems = useCallback(async () => {
    if (!Number.isFinite(campaignId)) return;
    try {
      const result = await campaignsApi.items(campaignId, {
        decision: decisionFilter || undefined,
        stage: stageFilter || undefined,
        limit: 500,
      });
      setItems(result.items);
    } catch (err) {
      toast('error', 'Could not load items', errorMessage(err));
    }
  }, [campaignId, decisionFilter, stageFilter, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (tab === 'items' || tab === 'queue') void loadItems();
  }, [tab, loadItems]);

  async function act(action: 'start' | 'complete' | 'cancel' | 'reopen' | 'generate') {
    setBusy(action);
    try {
      if (action === 'generate') {
        const result = await campaignsApi.generate(campaignId);
        toast(
          'success',
          'Items regenerated',
          `${result.generated} new item${result.generated === 1 ? '' : 's'}; ${result.total} total.`,
        );
      } else {
        await campaignsApi[action](campaignId);
        toast('success', `Campaign ${action}d`);
      }
      await load();
      await loadItems();
    } catch (err) {
      toast('error', 'Action failed', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function decide(item: CampaignItem, decision: 'approved' | 'revoked', reason?: string) {
    setBusy(`${decision}-${item.id}`);
    try {
      const updated = await campaignsApi.decide(campaignId, item.id, decision, reason);
      setCampaign(updated);
      setRevokeTarget(null);
      setComment('');
      await loadItems();
      toast('success', decision === 'approved' ? 'Access approved' : 'Access revoked');
      if (updated.status === 'completed') {
        toast('info', 'Campaign complete', 'Every item has been decided.');
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === SELF_REVIEW_CODE) {
        setRevokeTarget(null);
        setLockedNotice(item);
        return;
      }
      toast('error', 'Could not record decision', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function requestOverride() {
    if (!overrideTarget) return;
    setBusy(`override-${overrideTarget.id}`);
    setOverrideError(null);
    try {
      await overridesApi.request({ reference_type: 'campaign_item', reference_id: overrideTarget.id, reason: overrideReason.trim() });
      toast('success', 'Override requested', 'An administrator other than you must approve it.');
      setOverrideTarget(null);
      setOverrideReason('');
    } catch (err) {
      setOverrideError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (!campaign && !error) return <PageSkeleton />;
  if (error) {
    return (
      <Card className="p-6 text-center">
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
        <Button variant="secondary" className="mt-3" onClick={() => void load()}>
          Retry
        </Button>
      </Card>
    );
  }
  if (!campaign) return null;

  const pending = items.filter((item) => item.decision === 'pending');
  const campaignReviewerName = campaign.reviewer_name || 'Campaign reviewer';
  const baseColumns: Column<CampaignItem>[] = [
    {
      key: 'identity',
      header: 'Identity',
      render: (item) => (
        <div>
          <Link
            to={`/identities/${item.identity_id}`}
            className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
          >
            {item.identity_name || item.identity_username || `#${item.identity_id}`}
          </Link>
          {item.identity_email ? (
            <p className="text-xs text-slate-500 dark:text-slate-400">{item.identity_email}</p>
          ) : null}
        </div>
      ),
    },
    {
      key: 'entitlement',
      header: 'Entitlement',
      render: (item) => (
        <div>
          <p className="font-medium text-slate-800 dark:text-slate-200">
            {item.entitlement_name}
            {item.is_privileged ? (
              <Badge
                tone="rose"
                className="ml-2"
                testId="item-privileged-badge"
                title={item.catalog ? `${item.catalog.role_name} — ${item.catalog.description ?? ''}` : 'Set manually'}
              >
                Privileged{item.catalog ? ` · ${item.catalog.role_name}` : ''}
              </Badge>
            ) : null}
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {[item.source_name, item.entitlement_type, item.catalog ? `${item.catalog.vendor ?? item.catalog.vendor_code} · ${item.catalog.role_name}` : null]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
      ),
    },
    {
      key: 'decision',
      header: 'Decision',
      render: (item) => (
        <div>
          <DecisionBadge decision={item.decision} />
          {(item.stage_decisions?.length ?? 0) > 0 ? (
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400" data-testid="item-stage-trail">
              {item.stage_decisions!
                .map((row) => `S${row.stage_position}:${row.decision === 'skipped' ? 'skip' : row.decision}`)
                .join(' · ')}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      key: 'assignee',
      header: 'Assignee',
      render: (item) => (
        <div className="text-xs">
          <p className="text-slate-700 dark:text-slate-200">
            {item.assignee_name ?? campaignReviewerName}
          </p>
          {item.self_review_locked ? (
            <Badge tone="amber" className="mt-1" testId="item-locked-badge">
              <Lock className="mr-1 h-3 w-3" /> Locked
            </Badge>
          ) : null}
          {item.reassigned_from_identity_id ? (
            <Badge
              tone="indigo"
              className="ml-1 mt-1"
              testId="item-reassigned-badge"
              title={`Reassigned from identity #${item.reassigned_from_identity_id}${item.reassignment_reason ? ` — ${item.reassignment_reason}` : ''}${item.reassigned_by ? ` by ${item.reassigned_by}` : ''}`}
            >
              Reassigned
            </Badge>
          ) : null}
        </div>
      ),
    },
    {
      key: 'comment',
      header: 'Comment',
      render: (item) => (
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {[item.comment, item.decided_by].filter(Boolean).join(' · ') || '—'}
        </span>
      ),
    },
  ];
  const actionColumn: Column<CampaignItem> = {
    key: 'actions',
    header: '',
    render: (item) =>
      item.decision === 'pending' ? (
        <div className="flex justify-end gap-2">
          {canDecide ? (
            <Button
              variant="ghost"
              icon={<UserCog className="h-4 w-4" />}
              onClick={() => setReassignTarget([item])}
              title="Reassign this item"
              data-testid="item-reassign"
            >
              Reassign
            </Button>
          ) : null}
          {item.self_review_locked && item.identity_id === user?.identity_id && canDecide ? (
            // The viewer's own access: no decision buttons (the API refuses them), the override
            // request is the one action — an administrator other than the viewer decides.
            <Button
              variant="secondary"
              icon={<Lock className="h-4 w-4" />}
              onClick={() => {
                setOverrideReason('');
                setOverrideError(null);
                setOverrideTarget(item);
              }}
              data-testid="item-request-override"
            >
              Request override
            </Button>
          ) : (
            <>
              <Button
                variant="secondary"
                loading={busy === `approved-${item.id}`}
                icon={<CheckCircle2 className="h-4 w-4" />}
                onClick={() => void decide(item, 'approved')}
              >
                Approve
              </Button>
              <Button
                variant="danger"
                icon={<XCircle className="h-4 w-4" />}
                onClick={() => {
                  setRevokeTarget(item);
                  setComment('');
                }}
              >
                Revoke
              </Button>
            </>
          )}
        </div>
      ) : null,
  };
  const queueColumns = canDecide && campaign.status === 'active' ? [...baseColumns, actionColumn] : baseColumns;

  return (
    <div className="space-y-6">
      <header className="space-y-4">
        <Link
          to="/campaigns"
          className="inline-flex items-center gap-1.5 text-sm text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
        >
          <ArrowLeft className="h-4 w-4" /> Campaigns
        </Link>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
                {campaign.name}
              </h1>
              <StatusBadge status={campaign.status} />
            </div>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {campaign.description || 'No description'}
            </p>
          </div>
          {isAdmin ? (
            <div className="flex flex-wrap items-center gap-2">
              {campaign.status === 'draft' ? (
                <>
                  <Button
                    variant="secondary"
                    icon={<RefreshCw className="h-4 w-4" />}
                    loading={busy === 'generate'}
                    onClick={() => void act('generate')}
                  >
                    Generate items
                  </Button>
                  <Button
                    icon={<Play className="h-4 w-4" />}
                    loading={busy === 'start'}
                    onClick={() => void act('start')}
                  >
                    Start campaign
                  </Button>
                </>
              ) : null}
              {campaign.status === 'active' ? (
                <>
                  <Button
                    variant="secondary"
                    icon={<RefreshCw className="h-4 w-4" />}
                    loading={busy === 'generate'}
                    onClick={() => void act('generate')}
                  >
                    Regenerate
                  </Button>
                  <Button
                    variant="secondary"
                    loading={busy === 'complete'}
                    onClick={() => void act('complete')}
                  >
                    Complete
                  </Button>
                  <Button
                    variant="danger"
                    loading={busy === 'cancel'}
                    onClick={() => void act('cancel')}
                  >
                    Cancel
                  </Button>
                </>
              ) : null}
              {campaign.status === 'cancelled' ? (
                <Button
                  variant="secondary"
                  loading={busy === 'reopen'}
                  onClick={() => void act('reopen')}
                >
                  Reopen as draft
                </Button>
              ) : null}
              <Button
                variant="ghost"
                icon={<Download className="h-4 w-4" />}
                onClick={() => campaignsApi.exportCsv(campaign.id)}
              >
                CSV
              </Button>
            </div>
          ) : null}
        </div>
      </header>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <Stat label="Total items" value={campaign.metrics.total} />
        <Stat label="Pending" value={campaign.metrics.pending} tone="amber" />
        <Stat label="Approved" value={campaign.metrics.approved} tone="emerald" />
        <Stat label="Revoked" value={campaign.metrics.revoked} tone="rose" />
        <Stat label="Completion" value={`${campaign.metrics.completion_percent}%`} tone="indigo" />
      </div>

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-3">
        <Card className="p-5 lg:col-span-2">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Progress</p>
          <ProgressBar percent={campaign.metrics.completion_percent} className="mt-3" />
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            {campaign.metrics.total - campaign.metrics.pending} of {campaign.metrics.total} items decided.
          </p>
        </Card>
        <Card className="p-5">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Details</p>
          <dl className="mt-2 space-y-1.5 text-sm">
            <div className="flex justify-between gap-4">
              <dt className="text-slate-500 dark:text-slate-400">Reviewer</dt>
              <dd className="font-medium text-slate-800 dark:text-slate-200">
                {campaign.reviewer_name || 'Unassigned'}
              </dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="text-slate-500 dark:text-slate-400">Due</dt>
              <dd className="font-medium text-slate-800 dark:text-slate-200">
                {formatDue(campaign.due_at)}
              </dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="text-slate-500 dark:text-slate-400">Created by</dt>
              <dd className="font-medium text-slate-800 dark:text-slate-200">
                {campaign.created_by || '—'}
              </dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="shrink-0 text-slate-500 dark:text-slate-400">Revokes go to</dt>
              <dd
                className="flex flex-wrap items-center justify-end gap-x-1.5 font-medium text-slate-800 dark:text-slate-200"
                data-testid="campaign-route-summary"
              >
                {(campaign.revoke_route ?? ['technician', 'source_owner', 'administrator']).map((role, index) => (
                  <span key={`${role}-${index}`} className="flex items-center gap-1.5">
                    {index > 0 ? <span className="text-slate-400">→</span> : null}
                    <span className="whitespace-nowrap">{ROLE_LABEL[role] ?? role}</span>
                  </span>
                ))}
              </dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="shrink-0 text-slate-500 dark:text-slate-400">Self-review</dt>
              <dd className="font-medium text-slate-800 dark:text-slate-200">
                {campaign.allow_self_review ? (
                  'Allowed in this campaign'
                ) : (
                  <span className="text-amber-700 dark:text-amber-400">
                    Locked — override needs an administrator
                  </span>
                )}
              </dd>
            </div>
          </dl>
        </Card>
      </div>

      {lockedNotice ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200"
          data-testid="locked-banner"
        >
          <Lock className="h-4 w-4 shrink-0" />
          <div className="min-w-0 flex-1">
            <p className="font-medium">This item is about you — request an override or reassign it</p>
            <p className="text-xs text-amber-800/90 dark:text-amber-300/90">
              {lockedNotice.identity_name || lockedNotice.identity_username} · {lockedNotice.entitlement_name}. You cannot certify your own access unless an administrator approves an override.
            </p>
          </div>
          <Button
            variant="secondary"
            onClick={() => {
              setOverrideReason('');
              setOverrideError(null);
              setOverrideTarget(lockedNotice);
            }}
            data-testid="locked-request-override"
          >
            Request override
          </Button>
          <Button
            variant="secondary"
            icon={<UserCog className="h-4 w-4" />}
            onClick={() => {
              setReassignTarget([lockedNotice]);
              setLockedNotice(null);
            }}
            data-testid="locked-reassign"
          >
            Reassign
          </Button>
          <Button variant="ghost" onClick={() => setLockedNotice(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      <Tabs
        tabs={[
          { key: 'overview', label: 'Overview' },
          // Counts come from the server metrics: items load lazily per tab, so on the
          // Overview tab `pending` is still empty, and a decision filter narrows `items`.
          { key: 'queue', label: 'Review queue', count: campaign.metrics.pending },
          { key: 'items', label: 'Items', count: campaign.metrics.total },
          { key: 'evidence', label: t('phaseP.evidenceTab') },
          { key: 'signoffs', label: t('phaseP.signoffTitle'), count: campaign.signoffs?.length || undefined },
          { key: 'report', label: 'Report' },
        ]}
        defaultTab="overview"
        onChange={(key) => setTab(key)}
      />
      {campaign.stages.length > 0 ? <StageTimeline stages={campaign.stage_progress} /> : null}
      {tab === 'overview' ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-5">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Scope</p>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              This campaign certifies access{' '}
              {campaign.scope.all_sources
                ? 'from every source'
                : `from ${campaign.scope.source_ids?.length ?? 0} selected source(s)`}
              {campaign.scope.entitlement_types?.length
                ? `, limited to ${campaign.scope.entitlement_types.join(', ')}`
                : ''}
              .
            </p>
            <Button className="mt-4" onClick={() => setTab('queue')}>
              Open review queue
            </Button>
          </Card>
          <Card className="p-5">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Next steps</p>
            <ul className="mt-2 list-inside list-disc space-y-2 text-sm text-slate-500 dark:text-slate-400">
              {campaign.status === 'draft' ? (
                <li>Generate items, then start the campaign to open it for review.</li>
              ) : null}
              {campaign.status === 'active' ? (
                <li>
                  {campaign.metrics.pending} item{campaign.metrics.pending === 1 ? '' : 's'} awaiting a
                  decision. The campaign completes automatically when none are left.
                </li>
              ) : null}
              {campaign.status === 'completed' ? (
                <li>All items decided. Download the CSV for your compliance records.</li>
              ) : null}
              {campaign.status === 'cancelled' ? (
                <li>Cancelled. Reopen it to return to draft and start over.</li>
              ) : null}
            </ul>
          </Card>
        </div>
      ) : null}
      {tab === 'queue' ? (
        pending.length === 0 ? (
          <EmptyState
            icon={<CheckCircle2 className="h-5 w-5" />}
            title={campaign.status === 'active' ? 'All caught up' : 'No pending items'}
            description={
              campaign.status === 'active'
                ? 'Every item has been decided. Thank you!'
                : 'Start the campaign to collect decisions.'
            }
          />
        ) : (
          <div className="space-y-3">
            {campaign.stages.length > 0 ? (
              <Select
                value={stageFilter}
                onChange={(event) => setStageFilter(event.target.value)}
                className="w-56"
                aria-label="Filter by stage"
                data-testid="stage-filter"
              >
                <option value="">{t('phaseP.queueAll')}</option>
                <option value="mine">{t('phaseP.queueMine')}</option>
              </Select>
            ) : null}
            {canDecide && selected.size > 0 ? (
              <div className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-4 py-2 text-sm dark:border-slate-800 dark:bg-slate-900">
                <span className="text-slate-600 dark:text-slate-300">
                  {selected.size} item{selected.size === 1 ? '' : 's'} selected
                </span>
                <Button
                  variant="secondary"
                  icon={<UserCog className="h-4 w-4" />}
                  onClick={() => setReassignTarget(pending.filter((item) => selected.has(item.id)))}
                  data-testid="bulk-reassign"
                >
                  Reassign selected
                </Button>
              </div>
            ) : null}
            <DataTable
              columns={queueColumns}
              rows={pending}
              rowKey={(item) => item.id}
              emptyTitle="No pending items"
              selectable={canDecide}
              selected={selected}
              onSelectionChange={setSelected}
            />
          </div>
        )
      ) : null}
      {tab === 'items' ? (
        <div className="space-y-3">
          <Select
            value={decisionFilter}
            onChange={(event) => setDecisionFilter(event.target.value)}
            className="w-44"
            aria-label="Filter items by decision"
          >
            <option value="">All decisions</option>
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="revoked">Revoked</option>
          </Select>
          <DataTable
            columns={baseColumns}
            rows={items}
            rowKey={(item) => item.id}
            emptyTitle="No items match this filter"
          />
        </div>
      ) : null}
      {tab === 'evidence' ? <EvidencePanel campaignId={campaign.id} /> : null}
      {tab === 'signoffs' ? (
        <SignoffPanel
          campaign={campaign}
          canSign={isAdmin || isReviewer}
          onChanged={(updated, signoffs) => {
            setCampaign({ ...updated, signoffs });
            void load();
          }}
        />
      ) : null}
      {tab === 'report' ? (
        <Card className="p-5">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Report</p>
          <p className="mt-1 max-w-xl text-sm text-slate-500 dark:text-slate-400">
            Download the full decision record as CSV: identity, source, entitlement, decision, comment,
            decided-at and decided-by.
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Button
              icon={<Download className="h-4 w-4" />}
              onClick={() => campaignsApi.exportCsv(campaign.id)}
            >
              Download CSV
            </Button>
            <a
              className="btn-secondary"
              href={campaignsApi.summaryPdfUrl(campaign.id)}
              target="_blank"
              rel="noreferrer"
              data-testid="summary-pdf"
            >
              <FileSignature className="mr-1.5 inline h-4 w-4" />
              {t('phaseP.signoffDownloadPdf')}
            </a>
          </div>
        </Card>
      ) : null}

      <Modal
        open={Boolean(revokeTarget)}
        onClose={() => setRevokeTarget(null)}
        title="Revoke access"
        description={
          revokeTarget
            ? `${revokeTarget.identity_name || revokeTarget.identity_username} · ${revokeTarget.entitlement_name}${
                revokeTarget.is_privileged
                  ? ` — privileged${revokeTarget.catalog ? ` (${revokeTarget.catalog.role_name}, ${revokeTarget.catalog.vendor ?? revokeTarget.catalog.vendor_code})` : ''}`
                  : ''
              }`
            : undefined
        }
        footer={
          <>
            <Button variant="ghost" onClick={() => setRevokeTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              loading={Boolean(revokeTarget) && busy === `revoked-${revokeTarget?.id}`}
              onClick={() => revokeTarget && void decide(revokeTarget, 'revoked', comment)}
            >
              Revoke access
            </Button>
          </>
        }
      >
        <Field
          label="Reason (required)"
          hint="The justification is recorded with the decision and included in the CSV report."
        >
          <Textarea
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            placeholder="e.g. The contractor's engagement ended on 14 March."
            autoFocus
          />
        </Field>
      </Modal>

      <Modal
        open={Boolean(overrideTarget)}
        onClose={() => setOverrideTarget(null)}
        title="Request an override"
        description="An administrator other than you decides. Until then the item stays locked."
        footer={
          <>
            {overrideError ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{overrideError}</span> : null}
            <Button variant="ghost" onClick={() => setOverrideTarget(null)}>
              Cancel
            </Button>
            <Button onClick={() => void requestOverride()} loading={Boolean(overrideTarget) && busy === `override-${overrideTarget?.id}`} disabled={!overrideReason.trim()} data-testid="override-submit">
              Request override
            </Button>
          </>
        }
      >
        <Field label="Reason (required)" hint="Included in the audit log and shown to the administrator who decides.">
          <Textarea
            value={overrideReason}
            onChange={(event) => setOverrideReason(event.target.value)}
            placeholder="Why should an administrator certify this access for you?"
            rows={3}
            autoFocus
          />
        </Field>
      </Modal>

      <ReassignModal
        campaignId={campaign.id}
        campaignName={campaign.name}
        items={reassignTarget ?? []}
        onClose={() => setReassignTarget(null)}
        onDone={() => {
          setReassignTarget(null);
          setSelected(new Set());
          void loadItems();
        }}
      />
    </div>
  );
}
