import { Link } from 'react-router-dom';
import { Badge, statusTone } from '@/components/ui';
import type { Campaign, CampaignStatus } from '@/api/types';

export const STATUS_LABEL: Record<CampaignStatus, string> = {
  draft: 'Draft',
  active: 'Active',
  completed: 'Completed',
  cancelled: 'Cancelled',
};

const STATUS_TONE: Record<CampaignStatus, 'slate' | 'sky' | 'emerald' | 'amber'> = {
  draft: 'slate',
  active: 'sky',
  completed: 'emerald',
  cancelled: 'amber',
};

export function StatusBadge({ status }: { status: CampaignStatus | string }) {
  return (
    <Badge tone={STATUS_TONE[status as CampaignStatus] ?? statusTone(status)} dot>
      {STATUS_LABEL[status as CampaignStatus] ?? status}
    </Badge>
  );
}

export function ProgressBar({
  percent,
  className = '',
}: {
  percent: number;
  className?: string;
}) {
  const width = Math.max(0, Math.min(100, percent));
  return (
    <div
      className={`h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800 ${className}`}
    >
      <div
        className="h-full rounded-full bg-indigo-500 transition-[width] duration-500"
        style={{ width: `${width}%` }}
      />
    </div>
  );
}

export function DecisionBadge({ decision }: { decision: string }) {
  if (decision === 'approved') return <Badge tone="emerald">Approved</Badge>;
  if (decision === 'revoked') return <Badge tone="rose">Revoked</Badge>;
  return <Badge tone="sky">Pending</Badge>;
}

export function formatDue(dueAt: string | null): string {
  if (!dueAt) return 'No due date';
  const date = new Date(dueAt);
  if (Number.isNaN(date.getTime())) return 'No due date';
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export function dueTone(dueAt: string | null, status: CampaignStatus): 'slate' | 'amber' | 'rose' {
  if (!dueAt || status !== 'active') return 'slate';
  const due = new Date(dueAt).getTime();
  if (Number.isNaN(due)) return 'slate';
  const now = Date.now();
  if (due < now) return 'rose';
  if (due - now < 7 * 24 * 60 * 60 * 1000) return 'amber';
  return 'slate';
}

export function CampaignLink({ campaign }: { campaign: Pick<Campaign, 'id' | 'name'> }) {
  return (
    <Link
      to={`/campaigns/${campaign.id}`}
      className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
    >
      {campaign.name}
    </Link>
  );
}
