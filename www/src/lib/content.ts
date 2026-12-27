import { REPO_URL } from '../data/site';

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
 * Link to a documentation page. The docs are Mintlify sources in docs/site/; until they are
 * hosted on their own domain the stable public URL is the file in the repository, so every link
 * resolves today and keeps resolving when the docs move.
 */
export function docsHref(...segments: string[]): string {
  const route = segments.join('/');
  return `${REPO_URL}/blob/main/docs/site/${route}.mdx`;
}

/** Inline markdown the content files use inside frontmatter strings: **bold**, *italic*, `code`, [text](href). */
export function inlineMarkdown(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*\s][^*]*?)\*/g, '<em>$1</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, '<a href="$2">$1</a>');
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
