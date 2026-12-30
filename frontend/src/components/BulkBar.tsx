import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';

interface BulkBarProps {
  count: number;
  onClear: () => void;
  children: ReactNode;
}

/** The bulk-action bar shown above a table once rows are selected. */
export function BulkBar({ count, onClear, children }: BulkBarProps) {
  const { t } = useTranslation();
  return (
    <div
      className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 dark:border-indigo-500/30 dark:bg-indigo-500/10"
      role="toolbar"
      aria-label="Bulk actions"
    >
      <span className="text-sm font-medium text-indigo-800 dark:text-indigo-200">
        {t('bulk.selected', { count })}
      </span>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
      <button
        type="button"
        onClick={onClear}
        className="ml-auto rounded p-1 text-indigo-500 hover:bg-indigo-100 hover:text-indigo-700 dark:hover:bg-indigo-500/20"
        aria-label={t('bulk.clear')}
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
