import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { SHORTCUTS, useShortcuts } from '../shortcuts/ShortcutsContext';

function groupLabel(group: string): string {
  return group === 'search' ? 'shortcuts.focusSearch' : group === 'goto' ? 'shortcuts.goto' : 'shortcuts.openShortcuts';
}

export function ShortcutsOverlay() {
  const { t } = useTranslation();
  const { overlayOpen, closeOverlay } = useShortcuts();
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!overlayOpen) return;
    dialogRef.current?.focus();
  }, [overlayOpen]);

  if (!overlayOpen) return null;

  const groups = SHORTCUTS.reduce<Record<string, typeof SHORTCUTS>>((acc, item) => {
    (acc[item.group] ??= []).push(item);
    return acc;
  }, {});

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 p-4 pt-[10vh]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) closeOverlay();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="shortcuts-title"
        tabIndex={-1}
        className="w-full max-w-lg rounded-xl border border-slate-200 bg-white p-5 shadow-2xl outline-none dark:border-slate-700 dark:bg-slate-900"
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 id="shortcuts-title" className="text-base font-semibold text-slate-900 dark:text-slate-50">
              {t('shortcuts.title')}
            </h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{t('shortcuts.description')}</p>
          </div>
          <button
            type="button"
            onClick={closeOverlay}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
            aria-label="Close"
          >
            ✕
          </button>
        </div>
        {(['search', 'goto', 'overlay'] as const).map((group) => (
          <div key={group} className="mb-3">
            <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-400">
              {t(groupLabel(group))}
            </p>
            <ul className="space-y-1">
              {(groups[group] ?? []).map((item) => (
                <li key={item.id} className="flex items-center justify-between text-sm">
                  <span className="text-slate-600 dark:text-slate-300">{t(item.description)}</span>
                  <kbd className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    {item.keys.join('  ')}
                  </kbd>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </div>
  );
}
