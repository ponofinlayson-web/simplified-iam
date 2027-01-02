import { useState } from 'react';
import { FileSignature } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { campaignsApi } from '../../api';
import type { Campaign, CampaignSignoff } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Button, Card, Field, Textarea, useToast } from '../ui';
import { formatDateTime } from '../../utils/format';

/** Compliance sign-off card (statement + sign action) and the recorded sign-off list. */
export function SignoffPanel({
  campaign,
  canSign,
  onChanged,
}: {
  campaign: Campaign;
  canSign: boolean;
  onChanged: (campaign: Campaign, signoffs: CampaignSignoff[]) => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [statement, setStatement] = useState('');
  const [busy, setBusy] = useState(false);
  const signoffs = campaign.signoffs ?? [];
  const decided = campaign.metrics.pending === 0 && campaign.metrics.total > 0;

  const sign = async () => {
    if (!statement.trim()) return;
    setBusy(true);
    try {
      const updated = await campaignsApi.signOff(campaign.id, statement.trim());
      const fresh = await campaignsApi.signoffs(campaign.id);
      setStatement('');
      onChanged(updated, fresh);
      toast('success', t('phaseP.signoffTitle'), t('phaseP.signoffSummaryHash'));
    } catch (err) {
      toast('error', 'Sign-off failed', errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4" data-testid="signoff-panel">
      <Card title={t('phaseP.signoffTitle')} description={t('phaseP.signoffHint')}>
        {canSign ? (
          <div className="space-y-3">
            <Field label={t('phaseP.signoffStatementLabel')}>
              <Textarea
                value={statement}
                onChange={(event) => setStatement(event.target.value)}
                placeholder={t('phaseP.signoffStatementPlaceholder')}
                rows={3}
                disabled={!decided}
                data-testid="signoff-statement"
              />
            </Field>
            {!decided ? (
              <p className="text-xs text-amber-700 dark:text-amber-400">
                {campaign.metrics.pending} pending — every item must be decided before signing.
              </p>
            ) : null}
            <div className="flex items-center gap-2">
              <Button
                icon={<FileSignature className="h-4 w-4" />}
                loading={busy}
                disabled={!decided || !statement.trim()}
                onClick={() => void sign()}
                data-testid="signoff-submit"
              >
                {t('phaseP.signoffSign')}
              </Button>
              <a
                className="btn-secondary"
                href={campaignsApi.summaryPdfUrl(campaign.id)}
                target="_blank"
                rel="noreferrer"
                data-testid="signoff-pdf"
              >
                {t('phaseP.signoffDownloadPdf')}
              </a>
            </div>
          </div>
        ) : (
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Only an administrator or the campaign reviewer can sign. The signed summary binds the
            campaign's decisions to an audit-chain-verifiable PDF.
          </p>
        )}
      </Card>

      <Card title={`${t('phaseP.signoffList')} (${signoffs.length})`}>
        {signoffs.length === 0 ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">{t('phaseP.signoffNone')}</p>
        ) : (
          <ul className="space-y-3">
            {signoffs.map((row) => (
              <li key={row.id} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800" data-testid={`signoff-row-${row.id}`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-200">
                    {row.signer_name || row.created_by || '—'}
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">{formatDateTime(row.signed_at)}</p>
                </div>
                <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">{row.statement}</p>
                <p className="mt-1.5 font-mono text-xs text-slate-500 dark:text-slate-400">
                  {t('phaseP.signoffSummaryHash')}: {row.summary_sha256.slice(0, 16)}…
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
