import { useEffect, useState } from 'react';
import { CalendarClock, ClipboardCheck, Plus, RefreshCw } from 'lucide-react';
import { campaignsApi } from '../api';
import type { Campaign, CampaignStatus } from '../api/types';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, EmptyState, PageSkeleton, Select, useToast } from '../components/ui';
import { CampaignCreateModal } from '../components/campaigns/CampaignCreateModal';
import {
  CampaignLink,
  ProgressBar,
  StatusBadge,
  dueTone,
  formatDue,
} from '../components/campaigns/CampaignBits';

const FILTERS: { value: CampaignStatus | ''; label: string }[] = [
  { value: '', label: 'All statuses' },
  { value: 'active', label: 'Active' },
  { value: 'draft', label: 'Draft' },
  { value: 'completed', label: 'Completed' },
  { value: 'cancelled', label: 'Cancelled' },
];

export function Campaigns() {
  const { toast } = useToast();
  const [status, setStatus] = useState<CampaignStatus | ''>('');
  const [createOpen, setCreateOpen] = useState(false);
  const [items, setItems] = useState<Campaign[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const result = await campaignsApi.list({ status: status || undefined, limit: 100 });
      setItems(result.items);
      setTotal(result.total);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);

  async function generate(campaign: Campaign) {
    setBusy(campaign.id);
    try {
      const result = await campaignsApi.generate(campaign.id);
      toast(
        'success',
        'Review items generated',
        `${result.generated} new item${result.generated === 1 ? '' : 's'} (${result.total} total).`,
      );
      await load();
    } catch (err) {
      toast('error', 'Could not generate items', errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (loading && items.length === 0) return <PageSkeleton />;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
            Campaigns
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Certification campaigns: generate review items, let reviewers decide, export the report.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select
            value={status}
            onChange={(event) => setStatus(event.target.value as CampaignStatus | '')}
            className="w-44"
            aria-label="Filter by status"
          >
            {FILTERS.map((filter) => (
              <option key={filter.value} value={filter.value}>
                {filter.label}
              </option>
            ))}
          </Select>
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreateOpen(true)}>
            New campaign
          </Button>
        </div>
      </header>

      {error ? (
        <Card className="p-6 text-center">
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
          <Button variant="secondary" className="mt-3" onClick={() => void load()}>
            Retry
          </Button>
        </Card>
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ClipboardCheck className="h-5 w-5" />}
          title="No campaigns yet"
          description="Create a certification campaign to let a reviewer approve or revoke access."
          action={
            <Button icon={<Plus className="h-4 w-4" />} onClick={() => setCreateOpen(true)}>
              New campaign
            </Button>
          }
        />
      ) : (
        <>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {total} campaign{total === 1 ? '' : 's'}
          </p>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3">
            {items.map((campaign) => (
              <Card key={campaign.id} className="flex flex-col gap-4 p-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <CampaignLink campaign={campaign} />
                    <p className="mt-0.5 truncate text-xs text-slate-500 dark:text-slate-400">
                      {campaign.description || 'No description'}
                    </p>
                  </div>
                  <StatusBadge status={campaign.status} />
                </div>
                <div>
                  <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                    <span>
                      {campaign.metrics.total - campaign.metrics.pending} of {campaign.metrics.total}{' '}
                      decided
                    </span>
                    <span>{campaign.metrics.completion_percent}%</span>
                  </div>
                  <ProgressBar percent={campaign.metrics.completion_percent} className="mt-1.5" />
                </div>
                <dl className="grid grid-cols-2 gap-2 text-xs">
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Reviewer</dt>
                    <dd className="font-medium text-slate-700 dark:text-slate-300">
                      {campaign.reviewer_name || 'Unassigned'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Due</dt>
                    <dd>
                      <Badge tone={dueTone(campaign.due_at, campaign.status)}>
                        {formatDue(campaign.due_at)}
                      </Badge>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Approved</dt>
                    <dd className="font-medium text-emerald-600 dark:text-emerald-400">
                      {campaign.metrics.approved}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-400 dark:text-slate-500">Revoked</dt>
                    <dd className="font-medium text-rose-600 dark:text-rose-400">
                      {campaign.metrics.revoked}
                    </dd>
                  </div>
                </dl>
                {campaign.status === 'draft' ? (
                  <Button
                    variant="secondary"
                    
                    loading={busy === campaign.id}
                    icon={<RefreshCw className="h-4 w-4" />}
                    onClick={() => void generate(campaign)}
                  >
                    Generate items
                  </Button>
                ) : null}
                {campaign.status === 'active' && campaign.due_at ? (
                  <p className="flex items-center gap-1.5 text-xs text-slate-400">
                    <CalendarClock className="h-3.5 w-3.5" />
                    Reviewers decide until {formatDue(campaign.due_at)}
                  </p>
                ) : null}
              </Card>
            ))}
          </div>
        </>
      )}

      <CampaignCreateModal open={createOpen} onClose={() => setCreateOpen(false)} onCreated={() => void load()} />
    </div>
  );
}
