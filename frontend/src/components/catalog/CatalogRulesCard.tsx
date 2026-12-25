import { useState } from 'react';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import { catalogApi } from '../../api';
import { useAsync } from '../../hooks/useAsync';
import { Card } from '../ui';

function PatternList({ title, patterns }: { title: string; patterns: string[] }) {
  return (
    <>
      <p className="mt-3 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">{title}</p>
      <ul className="mt-1 grid gap-1 font-mono text-xs text-slate-700 dark:text-slate-300 sm:grid-cols-2">
        {patterns.map((pattern) => (
          <li key={pattern} className="truncate" title={pattern}>
            {pattern}
          </li>
        ))}
      </ul>
    </>
  );
}

/** The shipped privileged rule set, visible so an auditor can disagree with a specific pattern. */
export function CatalogRulesCard() {
  const rules = useAsync(() => catalogApi.rules(), []);
  const [open, setOpen] = useState(false);

  const data = rules.data;
  if (!data) return null;

  return (
    <Card padded={false}>
      <button
        type="button"
        className="flex w-full items-center gap-2 px-4 py-3 text-left"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        {open ? <ChevronDown className="h-4 w-4 text-slate-500" /> : <ChevronRight className="h-4 w-4 text-slate-500" />}
        <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">Sensitive-action rule</span>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          · {data.include.length} include / {data.exclude.length} exclude patterns (schema {data.schema_version})
        </span>
      </button>
      {open ? (
        <div className="border-t border-slate-200 px-4 py-3 text-sm dark:border-slate-800">
          <p className="text-slate-600 dark:text-slate-300">{data.description}</p>
          <PatternList title="Include patterns" patterns={data.include} />
          <PatternList title="Exclude patterns" patterns={data.exclude} />
          {data.source_url ? (
            <a
              href={data.source_url}
              target="_blank"
              rel="noreferrer noopener"
              className="mt-3 inline-flex items-center gap-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400"
            >
              Microsoft's definition of a privileged role <ExternalLink className="h-3 w-3" />
            </a>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
