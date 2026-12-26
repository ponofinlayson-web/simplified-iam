import { useState } from 'react';
import type { ReactNode } from 'react';
import { Inbox } from 'lucide-react';

export function Tabs<T extends string>({
  tabs,
  defaultTab,
  onChange,
}: {
  tabs: { key: T; label: string; count?: number }[];
  defaultTab: T;
  onChange?: (key: T) => void;
}) {
  const [active, setActive] = useState<T>(defaultTab);
  return (
    <div className="flex gap-1 overflow-x-auto border-b border-slate-200 dark:border-slate-800" role="tablist">
      {tabs.map((tab) => {
        const selected = tab.key === active;
        return (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={selected}
            onClick={() => {
              setActive(tab.key);
              onChange?.(tab.key);
            }}
            className={`-mb-px flex items-baseline gap-2 border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
              selected
                ? 'border-indigo-600 text-indigo-600 dark:border-indigo-400 dark:text-indigo-400'
                : 'border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200'
            }`}
          >
            {tab.label}
            {tab.count !== undefined ? (
              <span
                className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs ${
                  selected
                    ? 'bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300'
                    : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
                }`}
              >
                {tab.count}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`animate-pulse rounded-lg bg-slate-200 dark:bg-slate-800 ${className}`} />;
}

export function PageSkeleton() {
  return (
    <div className="space-y-6">
      <Skeleton className="h-8 w-64" />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }).map((_, index) => (
          <Skeleton key={index} className="h-28" />
        ))}
      </div>
      <Skeleton className="h-72" />
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center dark:border-slate-700 dark:bg-slate-900">
      <div className="mb-3 rounded-full bg-slate-100 p-3 text-slate-400 dark:bg-slate-800">
        {icon ?? <Inbox className="h-5 w-5" />}
      </div>
      <p className="text-sm font-medium text-slate-700 dark:text-slate-300">{title}</p>
      {description ? <p className="mt-1 max-w-sm text-sm text-slate-500 dark:text-slate-400">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

export function Stat({
  label,
  value,
  hint,
  icon,
  tone = 'indigo',
  testId,
  reserveLabelLines = 1,
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon?: ReactNode;
  tone?: 'indigo' | 'emerald' | 'amber' | 'rose' | 'sky' | 'violet';
  testId?: string;
  /** Lines of label to reserve, so a row of stats keeps their values on one baseline. */
  reserveLabelLines?: number;
}) {
  const tones: Record<string, string> = {
    indigo: 'bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400',
    emerald: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400',
    amber: 'bg-amber-50 text-amber-600 dark:bg-amber-500/10 dark:text-amber-400',
    rose: 'bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-400',
    sky: 'bg-sky-50 text-sky-600 dark:bg-sky-500/10 dark:text-sky-400',
    violet: 'bg-violet-50 text-violet-600 dark:bg-violet-500/10 dark:text-violet-400',
  };
  const labelHeight = { 1: 'min-h-5', 2: 'min-h-10', 3: 'min-h-[60px]' }[reserveLabelLines] ?? 'min-h-5';
  return (
    <div className="card flex items-start justify-between gap-4 p-5" data-testid={testId}>
      <div className="min-w-0">
        <p className={`${labelHeight} text-sm font-medium leading-5 text-slate-500 dark:text-slate-400`}>{label}</p>
        <p className="mt-1 text-3xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">{value}</p>
        {hint ? <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{hint}</p> : null}
      </div>
      {icon ? <div className={`rounded-xl p-3 ${tones[tone]}`}>{icon}</div> : null}
    </div>
  );
}
