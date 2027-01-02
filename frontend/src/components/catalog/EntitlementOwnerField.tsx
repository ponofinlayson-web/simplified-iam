import { useEffect, useState } from 'react';
import { Lock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { entitlementsApi, routingApi } from '../../api';
import type { Entitlement } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { useToast } from '../ui';

/** Phase P: set / clear the entitlement's designated owner (the entitlement_owner stage). */
export function EntitlementOwnerField({
  entitlement,
  canWrite,
  onChanged,
}: {
  entitlement: Entitlement;
  canWrite: boolean;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [identities, setIdentities] = useState<{ id: number; label: string }[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    routingApi
      .identities()
      .then((rows) =>
        setIdentities(
          rows.map((row) => ({ id: row.id, label: row.display_name || row.username })),
        ),
      )
      .catch(() => setIdentities([]));
  }, []);

  const setOwner = async (value: number | null) => {
    setBusy(true);
    try {
      await entitlementsApi.update(entitlement.id, { owner_identity_id: value });
      toast('success', t('phaseP.ownerSaved'));
      onChanged();
    } catch (err) {
      toast('error', 'Could not set the owner', errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-1" data-testid="entitlement-owner-field">
      <label className="flex items-center gap-1.5 text-sm font-medium text-slate-700 dark:text-slate-300">
        {t('phaseP.ownerLabel')}
        {entitlement.owner_locked ? (
          <span title={t('phaseP.ownerLockedHint')} className="text-slate-400">
            <Lock className="h-3.5 w-3.5" />
          </span>
        ) : null}
      </label>
      <select
        className="input"
        value={entitlement.owner_identity_id ?? ''}
        disabled={!canWrite || busy || entitlement.owner_locked}
        aria-label={t('phaseP.ownerLabel')}
        onChange={(event) => void setOwner(event.target.value ? Number(event.target.value) : null)}
      >
        <option value="">{t('phaseP.ownerUnassigned')}</option>
        {identities.map((row) => (
          <option key={row.id} value={row.id}>
            {row.label}
          </option>
        ))}
      </select>
      <p className="text-xs text-slate-500 dark:text-slate-400">{t('phaseP.ownerHint')}</p>
    </div>
  );
}
