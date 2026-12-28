import { DOCS_DOMAIN } from '../data/site';

export interface Pillar {
  title: string;
  body: string;
  icon: string;
}

/** The four product decisions the home page states as promises. */
export const PILLARS: Pillar[] = [
  {
    title: 'Self-hosted, stand-alone',
    body: 'One container image, SQLite by default, Postgres when you want it. No cloud tenant, no agent, no phone-home.',
    icon: 'server',
  },
  {
    title: 'Read-only against your systems',
    body: 'Connectors bind and search; they never write. A revoke becomes a task for a human, and a later sync proves it is done.',
    icon: 'shield',
  },
  {
    title: 'An audit chain you can verify',
    body: 'Every write is hashed into a chain the app recomputes on demand. Export the CSV for the auditor.',
    icon: 'lock',
  },
  {
    title: 'Open source, MIT',
    body: 'The backend, the frontend, the role catalog and the docs are one MIT repository. Fork it, read it, ship it.',
    icon: 'code',
  },
];

/**
 * Link to a documentation page on the hosted Mintlify docs site.
 */
export function docsHref(...segments: string[]): string {
  const route = segments.join('/');
  return `${DOCS_DOMAIN}/${route}`;
}

/**
 * Inline markdown the content files use inside frontmatter strings: **bold**, *italic*, `code`, [text](href).
 * Every code span is replaced by a placeholder token before the emphasis and link rules run and
 * restored afterwards, so a `*`, `_` or bracket inside a chip is literal, and bold or italic
 * that wraps a chip (`` **`granted`** ``) still closes. The token carries no `*`, `_`, `[` or
 * whitespace, so the prose rules never match inside it.
 */
export function inlineMarkdown(text: string): string {
  const escape = (value: string): string =>
    value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const chips: string[] = [];
  const withTokens = text.replace(/`([^`]+)`/g, (_match, code: string) => {
    chips.push(`<code>${breakableCode(escape(code))}</code>`);
    return `\u0000${chips.length - 1}\u0000`;
  });
  return escape(withTokens)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*\s][^*]*?)\*/g, '<em>$1</em>')
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<a href="$2">$1</a>')
    .replace(/\u0000(\d+)\u0000/g, (_match, index: string) => chips[Number(index)] ?? _match);
}

/**
 * Break opportunities after `/`, `_`, `-`, `,`, `|`, `{` and `}` inside a code chip: a
 * phone-width chip then wraps at a sensible point, and a chip that fits never breaks (a
 * `<wbr/>` is taken only when it must be).
 */
export function breakableCode(code: string): string {
  // A `/` next to another `/` (the `://` of a URL) gets no break: the scheme stays whole.
  return code.replace(/([_,{}|-]|(?<!\/)\/(?!\/))/g, '$1<wbr/>');
}

/** Group a flat list by a key, preserving first-seen order of the keys. */
export function groupBy<T>(items: T[], key: (item: T) => string): Map<string, T[]> {
  const out = new Map<string, T[]>();
  for (const item of items) {
    const k = key(item);
    const bucket = out.get(k);
    if (bucket) bucket.push(item);
    else out.set(k, [item]);
  }
  return out;
}

export interface TocItem {
  depth: number;
  slug: string;
  text: string;
}

/** Sluggify the way the Markdown headings in the content files are linked from the page text. */
export function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/<[^>]+>/g, '')
    .replace(/[^\w\s-]/g, '')
    .trim()
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-');
}

/** Format a Date as "December 28, 2026" in UTC so it never shifts across timezones. */
export function formatDate(date: Date): string {
  return date.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  });
}
