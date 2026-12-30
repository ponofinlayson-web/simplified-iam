import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight } from 'lucide-react';

export interface Column<T> {
  key: string;
  header: string;
  render?: (row: T) => ReactNode;
  sortValue?: (row: T) => string | number;
  className?: string;
  sortable?: boolean;
}

interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  onRowClick?: (row: T) => void;
  loading?: boolean;
  emptyTitle?: string;
  emptyDescription?: string;
  emptyAction?: ReactNode;
  pageSize?: number;
  maxHeight?: string;
  /** Row selection (checkbox column). Controlled by the parent. */
  selectable?: boolean;
  selected?: Set<string | number>;
  onSelectionChange?: (selected: Set<string | number>) => void;
}

function compare(a: string | number | undefined, b: string | number | undefined): number {
  if (a === undefined || b === undefined) return 0;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b));
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  loading = false,
  emptyTitle = 'Nothing here yet',
  emptyDescription,
  emptyAction,
  pageSize = 25,
  maxHeight,
  selectable = false,
  selected,
  onSelectionChange,
}: DataTableProps<T>) {
  const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null);
  const [page, setPage] = useState(0);

  const toggleRow = (key: string | number, checked: boolean) => {
    if (!onSelectionChange) return;
    const next = new Set(selected ?? []);
    if (checked) next.add(key);
    else next.delete(key);
    onSelectionChange(next);
  };

  const togglePage = (checked: boolean) => {
    if (!onSelectionChange) return;
    const next = new Set(selected ?? []);
    for (const row of rows) {
      const key = rowKey(row);
      if (checked) next.add(key);
      else next.delete(key);
    }
    onSelectionChange(next);
  };
  const allSelected = rows.length > 0 && rows.every((row) => selected?.has(rowKey(row)));
  const someSelected = !allSelected && rows.some((row) => selected?.has(rowKey(row)));

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const column = columns.find((item) => item.key === sort.key);
    if (!column?.sortValue) return rows;
    const copy = [...rows];
    copy.sort((a, b) => {
      const result = compare(column.sortValue?.(a), column.sortValue?.(b));
      return sort.dir === 'asc' ? result : -result;
    });
    return copy;
  }, [rows, sort, columns]);

  const pageCount = Math.max(1, Math.ceil(sorted.length / pageSize));
  const current = Math.min(page, pageCount - 1);
  const visible = sorted.slice(current * pageSize, (current + 1) * pageSize);

  const toggleSort = (key: string) => {
    setSort((prev) => {
      if (prev?.key !== key) return { key, dir: 'asc' };
      if (prev.dir === 'asc') return { key, dir: 'desc' };
      return null;
    });
    setPage(0);
  };

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div className={`overflow-auto ${maxHeight ?? ''}`}>
        <table className="table-base">
          <thead>
            <tr>
              {selectable ? (
                <th className="w-10">
                  <input
                    type="checkbox"
                    aria-label="Select all rows"
                    data-testid="select-all"
                    checked={allSelected}
                    ref={(node) => {
                      if (node) node.indeterminate = someSelected;
                    }}
                    onChange={(event) => togglePage(event.target.checked)}
                    onClick={(event) => event.stopPropagation()}
                    className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                </th>
              ) : null}
              {columns.map((column) => {
                const active = sort?.key === column.key;
                const Icon = !active ? ArrowUpDown : sort?.dir === 'asc' ? ArrowUp : ArrowDown;
                const SortIcon = Icon;
                const sortable = column.sortable !== false && !!column.sortValue;
                return (
                  <th
                    key={column.key}
                    className={column.className}
                    aria-sort={sortable ? (active ? (sort?.dir === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}
                  >
                    {sortable ? (
                      <button
                        type="button"
                        onClick={() => toggleSort(column.key)}
                        className="inline-flex items-center gap-1 uppercase tracking-wider hover:text-slate-700 dark:hover:text-slate-200"
                        aria-label={`Sort by ${column.header}`}
                      >
                        {column.header}
                        <SortIcon className={`h-3 w-3 ${active ? 'text-indigo-500' : 'opacity-40'}`} />
                      </button>
                    ) : (
                      column.header || <span className="sr-only">Actions</span>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {loading
              ? Array.from({ length: 6 }).map((_, index) => (
                  <tr key={index}>
                    {columns.map((column) => (
                      <td key={column.key}>
                        <div className="h-4 animate-pulse rounded bg-slate-200 dark:bg-slate-800" />
                      </td>
                    ))}
                  </tr>
                ))
              : visible.map((row) => (
                  <tr
                    key={rowKey(row)}
                    onClick={onRowClick ? () => onRowClick(row) : undefined}
                    className={onRowClick ? 'cursor-pointer' : undefined}
                  >
                    {selectable ? (
                      <td className="w-10">
                        <input
                          type="checkbox"
                          aria-label={`Select row ${rowKey(row)}`}
                          data-testid="select-row"
                          checked={Boolean(selected?.has(rowKey(row)))}
                          onChange={(event) => toggleRow(rowKey(row), event.target.checked)}
                          onClick={(event) => event.stopPropagation()}
                          className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                        />
                      </td>
                    ) : null}
                    {columns.map((column) => (
                      <td key={column.key} className={column.className}>
                        {column.render ? column.render(row) : String((row as Record<string, unknown>)[column.key] ?? '')}
                      </td>
                    ))}
                  </tr>
                ))}
          </tbody>
        </table>
        {!loading && visible.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
            <div className="mb-3 rounded-full bg-slate-100 p-3 text-slate-400 dark:bg-slate-800">
              <ArrowUpDown className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">{emptyTitle}</p>
            {emptyDescription ? (
              <p className="mt-1 max-w-sm text-sm text-slate-500 dark:text-slate-400">{emptyDescription}</p>
            ) : null}
            {emptyAction ? <div className="mt-4">{emptyAction}</div> : null}
          </div>
        ) : null}
      </div>
      {sorted.length > pageSize ? (
        <footer className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-sm text-slate-500 dark:border-slate-800 dark:text-slate-400">
          <span>
            {current + 1} / {pageCount} pages · {sorted.length} rows
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setPage(Math.max(0, current - 1))}
              disabled={current === 0}
              className="rounded p-1 hover:bg-slate-100 disabled:opacity-40 dark:hover:bg-slate-800"
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setPage(Math.min(pageCount - 1, current + 1))}
              disabled={current >= pageCount - 1}
              className="rounded p-1 hover:bg-slate-100 disabled:opacity-40 dark:hover:bg-slate-800"
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </footer>
      ) : null}
    </div>
  );
}
