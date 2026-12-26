import { useEffect, useState } from 'react';
import { UserCog } from 'lucide-react';
import { reviewsApi, routingApi } from '../../api';
import type { CampaignItem, RoutingIdentity } from '../../api/types';
import { identityLabel } from '../governance/RoutingCard';
import { errorMessage } from '../../hooks/useAsync';
import { Button, Field, Modal, Select, Textarea, useToast } from '../ui';

interface Props {
  campaignId: number | null;
  campaignName: string;
  items: CampaignItem[];
  onClose: () => void;
  onDone: () => void;
}

const ROLE_LABEL: Record<string, string> = {
  manager: 'Manager',
  source_owner: 'Source owner',
  technician: 'Technician',
  administrator: 'Administrators',
  other: 'Other (specific identity)',
};

/**
 * Reassign review items by role (manager / source owner / technician / other).
 * The backend resolves the role and refuses a target who is the person under review.
 */
export function ReassignModal({ campaignId, campaignName, items, onClose, onDone }: Props) {
  const { toast } = useToast();
  const [role, setRole] = useState('manager');
  const [targetId, setTargetId] = useState<number | null>(null);
  const [reason, setReason] = useState('');
  const [identities, setIdentities] = useState<RoutingIdentity[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    routingApi
      .identities()
      .then(setIdentities)
      .catch(() => setIdentities([]));
  }, []);

  if (campaignId === null) return null;

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const result = await reviewsApi.reassign({
        item_ids: items.map((item) => item.id),
        target_role: role as 'manager' | 'source_owner' | 'technician' | 'other',
        target_identity_id: role === 'other' ? targetId : undefined,
        reason: reason.trim(),
      });
      toast(
        'success',
        'Items reassigned',
        `${result.reassigned} item${result.reassigned === 1 ? '' : 's'} now with a new assignee.`,
      );
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={items.length > 0}
      onClose={onClose}
      title="Reassign item(s)"
      description={`${items.length} item${items.length === 1 ? '' : 's'} · ${campaignName}`}
      footer={
        <>
          {error ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{error}</span> : null}
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => void save()} loading={saving} disabled={(role === 'other' && targetId === null) || !reason.trim()} icon={<UserCog className="h-4 w-4" />} data-testid="reassign-submit">
            Reassign
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <ul className="max-h-28 overflow-y-auto rounded-lg border border-slate-200 text-xs dark:border-slate-800">
          {items.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-3 px-3 py-1.5">
              <span className="truncate text-slate-700 dark:text-slate-200">
                {item.identity_name || item.identity_username} · {item.entitlement_name}
              </span>
              {/* The assignee equals the person under review on a locked item: saying so again
                  would just repeat the name at both ends of the row. */}
              {item.assignee_name && item.assignee_name !== (item.identity_name || item.identity_username) ? (
                <span className="shrink-0 text-slate-400">assigned to {item.assignee_name}</span>
              ) : null}
            </li>
          ))}
        </ul>
        <Field label="Reassign to" hint="The role is resolved per item; a result equal to the person under review is refused.">
          <Select value={role} onChange={(event) => setRole(event.target.value)} data-testid="reassign-role">
            {Object.entries(ROLE_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        {role === 'other' ? (
          <Field label="Identity">
            <Select value={targetId === null ? '' : String(targetId)} onChange={(event) => setTargetId(event.target.value ? Number(event.target.value) : null)} data-testid="reassign-other">
              <option value="">Select identity</option>
              {identities.map((row) => (
                <option key={row.id} value={row.id}>
                  {identityLabel(row)}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        <Field label="Reason (optional)" hint="Recorded in the audit log and shown to the new assignee.">
          <Textarea value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Why is this item being reassigned?" rows={2} />
        </Field>
      </div>
    </Modal>
  );
}
