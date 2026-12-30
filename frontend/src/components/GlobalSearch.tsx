import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { Search } from 'lucide-react';
import { searchApi } from '../api';
import type { SearchItem, SearchResult } from '../api/types';
import { useShortcuts } from '../shortcuts/ShortcutsContext';

const GROUPS: { key: keyof SearchResult; i18n: string }[] = [
  { key: 'identities', i18n: 'search.groups.identities' },
  { key: 'accounts', i18n: 'search.groups.accounts' },
  { key: 'entitlements', i18n: 'search.groups.entitlements' },
  { key: 'sources', i18n: 'search.groups.sources' },
  { key: 'access_profiles', i18n: 'search.groups.accessProfiles' },
  { key: 'campaigns', i18n: 'search.groups.campaigns' },
  { key: 'catalog_roles', i18n: 'search.groups.catalogRoles' },
  { key: 'requests', i18n: 'search.groups.requests' },
];

interface FlatRow {
  groupKey: keyof SearchResult;
  item: SearchItem;
}

function flatten(results: SearchResult): FlatRow[] {
  const rows: FlatRow[] = [];
  for (const group of GROUPS) {
    for (const item of results[group.key] ?? []) rows.push({ groupKey: group.key, item });
  }
  return rows;
}

export function GlobalSearch() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { registerSearchFocus } = useShortcuts();
  const inputRef = useRef<HTMLInputElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResult | null>(null);
  const [searching, setSearching] = useState(false);
  const [active, setActive] = useState(-1);

  const rows = useMemo(() => (results ? flatten(results) : []), [results]);

  const focusInput = useCallback(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  useEffect(() => {
    registerSearchFocus(focusInput);
    return () => registerSearchFocus(null);
  }, [registerSearchFocus, focusInput]);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setResults(null);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(() => {
      searchApi
        .search(trimmed)
        .then((result) => {
          if (!cancelled) {
            setResults(result);
            setActive(-1);
          }
        })
        .catch(() => {
          if (!cancelled) setResults(null);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query]);

  useEffect(() => {
    if (!results) return;
    const onClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setResults(null);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [results]);

  const go = useCallback(
    (row: FlatRow) => {
      setResults(null);
      setQuery('');
      navigate(row.item.href);
    },
    [navigate],
  );

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      setResults(null);
      return;
    }
    if (!results || rows.length === 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((index) => (index + 1) % rows.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => (index - 1 + rows.length) % rows.length);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const row = rows[Math.max(active, 0)];
      if (row) go(row);
    }
  };

  const total = rows.length;
  const open = query.trim().length >= 2;

  return (
    <div className="relative hidden w-80 md:block" ref={rootRef}>
      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500 dark:text-slate-400" />
      <input
        ref={inputRef}
        type="search"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={t('search.placeholder')}
        className="input pl-9"
        aria-label={t('search.ariaLabel')}
        role="combobox"
        aria-expanded={open}
        aria-autocomplete="list"
        aria-controls="global-search-results"
      />
      {open ? (
        <div
          id="global-search-results"
          role="listbox"
          className="absolute left-0 right-0 top-full z-30 mt-2 max-h-[70vh] overflow-y-auto rounded-xl border border-slate-200 bg-white py-1 shadow-pop dark:border-slate-800 dark:bg-slate-900"
        >
          {searching && !results ? (
            <p className="px-4 py-2 text-xs text-slate-500">{t('search.searching')}</p>
          ) : results && total === 0 ? (
            <p className="px-4 py-2 text-xs text-slate-500">{t('search.noMatches')}</p>
          ) : (
            GROUPS.map((group) => {
              const items = results?.[group.key] ?? [];
              if (items.length === 0) return null;
              return (
                <div key={group.key}>
                  <p className="px-4 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    {t(group.i18n)}
                  </p>
                  {items.map((item) => {
                    const flatIndex = rows.findIndex((row) => row.item === item);
                    return (
                      <Link
                        key={`${group.key}-${item.id}`}
                        to={item.href}
                        role="option"
                        aria-selected={flatIndex === active}
                        onClick={() => go({ groupKey: group.key, item })}
                        onMouseEnter={() => setActive(flatIndex)}
                        className={`flex items-center justify-between px-4 py-2 text-sm ${
                          flatIndex === active
                            ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                            : 'text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
                        }`}
                      >
                        <span className="truncate">{item.label}</span>
                        <span className="ml-2 shrink-0 text-xs text-slate-500 dark:text-slate-400">{t(group.i18n)}</span>
                      </Link>
                    );
                  })}
                </div>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}
