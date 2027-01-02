import { CircleCheck, CircleDashed, CircleX, SkipForward } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { StageProgress } from '../../api/types';

const TONE: Record<StageProgress['kind'], string> = {
  manager: 'bg-indigo-500',
  entitlement_owner: 'bg-violet-500',
  source_owner: 'bg-sky-500',
};

const STATE = {
  pending: { icon: CircleDashed, ring: 'border-slate-300 dark:border-slate-700', text: 'text-slate-500 dark:text-slate-400' },
  approved: { icon: CircleCheck, ring: 'border-emerald-400 dark:border-emerald-600', text: 'text-emerald-600 dark:text-emerald-400' },
  revoked: { icon: CircleX, ring: 'border-rose-400 dark:border-rose-600', text: 'text-rose-600 dark:text-rose-400' },
  skipped: { icon: SkipForward, ring: 'border-amber-300 dark:border-amber-700', text: 'text-amber-600 dark:text-amber-400' },
} as const;

function stateOf(stage: StageProgress): keyof typeof STATE {
  if (stage.revoked > 0) return 'revoked';
  if (stage.approved > 0 && stage.pending === 0) return 'approved';
  if (stage.skipped > 0 && stage.pending === 0) return 'skipped';
  return 'pending';
}

/** The per-stage timeline strip on a multi-stage campaign (nothing renders for a legacy one). */
export function StageTimeline({ stages }: { stages: StageProgress[] }) {
  const { t } = useTranslation();
  if (stages.length === 0) return null;
  return (
    <div data-testid="stage-timeline" className="space-y-2">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-slate-700 dark:text-slate-300">{t('phaseP.stagesTitle')}</p>
        <p className="text-xs text-slate-500 dark:text-slate-400">{t('phaseP.stagesHint')}</p>
      </div>
      <ol className="flex flex-wrap items-stretch gap-2">
        {stages.map((stage, index) => {
          const state = stateOf(stage);
          const Icon = STATE[state].icon;
          return (
            <li key={stage.position} className="min-w-40 flex-1" data-testid={`stage-chip-${stage.position}`}>
              <div
                className={`flex h-full flex-col gap-1.5 rounded-lg border bg-white p-3 dark:bg-slate-900 ${STATE[state].ring}`}
              >
                <div className="flex items-center gap-2">
                  <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${TONE[stage.kind]}`} aria-hidden />
                  <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-800 dark:text-slate-200">
                    {stage.label}
                  </span>
                  <Icon className={`h-4 w-4 shrink-0 ${STATE[state].text}`} aria-label={state} />
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {t('phaseP.stageOf', { position: stage.position, total: stages.length })}
                  {index < stages.length - 1 ? <span aria-hidden> · →</span> : null}
                </p>
                <p className={`text-xs ${STATE[state].text}`} data-testid={`stage-count-${state}`}>
                  {t(`phaseP.stage${state[0].toUpperCase()}${state.slice(1)}` as const, { count: stage[state] })}
                </p>
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
