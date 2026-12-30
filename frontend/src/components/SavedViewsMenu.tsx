import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bookmark, Check, Pencil, Star, Trash2 } from 'lucide-react';
import { savedViewsApi } from '../api';
import type { SavedView } from '../api/types';
import { useToast } from './ui/Toast';

interface SavedViewsMenuProps {
  page: string;
  /** The live list state, captured verbatim when the user saves a view. */
  filters: Record<string, unknown>;
  columns: string[] | null;
  sort: { key: string; direction: 'asc' | 'desc' } | null;
  onApply: (view: SavedView) => void;
}

export function SavedViewsMenu({ page, filters, columns, sort, onApply }: SavedViewsMenuProps) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [views, setViews] = useState<SavedView[]>([]);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [asDefault, setAsDefault] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);

  const reload = useCallback(async () => {
    try {
      setViews(await savedViewsApi.list(page));
    } catch {
      setViews([]);
    }
  }, [page]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    if (!open) return;
    const onClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open]);

  const save = async () => {
    const trimmed = name.trim();
    if (!trimmed) return;
    try {
      await savedViewsApi.create({
        page,
        name: trimmed,
        filters,
        columns,
        sort,
        is_default: asDefault,
      });
      setName('');
      setAsDefault(false);
      setSaving(false);
      await reload();
      toast('success', 'View saved');
    } catch (error) {
      toast('error', 'Could not save view', error instanceof Error ? error.message : undefined);
    }
  };

  const setDefault = async (view: SavedView) => {
    try {
      await savedViewsApi.update(view.id, { is_default: true });
      await reload();
    } catch {
      toast('error', 'Could not set default view');
    }
  };

  const remove = async (view: SavedView) => {
    try {
      await savedViewsApi.remove(view.id);
      await reload();
    } catch {
      toast('error', 'Could not delete view');
    }
  };

  const commitRename = async (view: SavedView) => {
    const trimmed = editName.trim();
    if (!trimmed || trimmed === view.name) {
      setEditingId(null);
      return;
    }
    try {
      await savedViewsApi.update(view.id, { name: trimmed });
      setEditingId(null);
      await reload();
    } catch (error) {
      toast('error', 'Could not rename view', error instanceof Error ? error.message : undefined);
    }
  };

  return (
    <div className="relative" ref={rootRef}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="btn-secondary"
        data-testid="saved-views-button"
      >
        <Bookmark className="h-4 w-4" /> {t('savedViews.label')}
      </button>
      {open ? (
        <div className="absolute right-0 z-30 mt-2 w-72 rounded-xl border border-slate-200 bg-white p-2 shadow-pop dark:border-slate-800 dark:bg-slate-900">
          {saving ? (
            <div className="p-2">
              <input
                autoFocus
                value={name}
                onChange={(event) => setName(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void save();
                  if (event.key === 'Escape') setSaving(false);
                }}
                placeholder={t('savedViews.namePlaceholder')}
                className="input mb-2"
                aria-label={t('savedViews.namePlaceholder')}
              />
              <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={asDefault}
                  onChange={(event) => setAsDefault(event.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
                {t('savedViews.setDefault')}
              </label>
              <div className="mt-2 flex justify-end gap-2">
                <button type="button" onClick={() => setSaving(false)} className="btn-ghost">
                  {t('common.cancel')}
                </button>
                <button type="button" onClick={() => void save()} className="btn-primary">
                  {t('common.save')}
                </button>
              </div>
            </div>
          ) : (
            <>
              <button
                type="button"
                onClick={() => setSaving(true)}
                className="mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-2 text-sm text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-500/10"
                data-testid="saved-views-save"
              >
                <Bookmark className="h-4 w-4" /> {t('savedViews.saveCurrent')}
              </button>
              {views.length === 0 ? (
                <p className="px-2 py-3 text-center text-sm text-slate-500">{t('savedViews.noViews')}</p>
              ) : (
                <ul className="max-h-64 overflow-y-auto">
                  {views.map((view) => (
                    <li key={view.id} className="group flex items-center gap-1 rounded-lg px-1 hover:bg-slate-50 dark:hover:bg-slate-800">
                      {editingId === view.id ? (
                        <input
                          autoFocus
                          value={editName}
                          onChange={(event) => setEditName(event.target.value)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter') void commitRename(view);
                            if (event.key === 'Escape') setEditingId(null);
                          }}
                          className="input flex-1"
                          aria-label={t('savedViews.rename')}
                        />
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            setOpen(false);
                            onApply(view);
                          }}
                          className="flex flex-1 items-center gap-2 px-2 py-2 text-left text-sm text-slate-700 hover:text-slate-900 dark:text-slate-300"
                        >
                          <span className="truncate">{view.name}</span>
                          {view.is_default ? <Check className="h-3.5 w-3.5 text-indigo-500" /> : null}
                        </button>
                      )}
                      <button
                        type="button"
                        title={t('savedViews.setDefault')}
                        aria-label={t('savedViews.setDefault')}
                        onClick={() => void setDefault(view)}
                        className={`rounded p-1 text-slate-400 hover:text-indigo-500 ${view.is_default ? 'text-indigo-500' : ''}`}
                      >
                        <Star className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={t('savedViews.rename')}
                        aria-label={t('savedViews.rename')}
                        onClick={() => {
                          setEditingId(view.id);
                          setEditName(view.name);
                        }}
                        className="rounded p-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={t('common.delete')}
                        aria-label={t('common.delete')}
                        onClick={() => void remove(view)}
                        className="rounded p-1 text-slate-400 hover:text-rose-500"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
