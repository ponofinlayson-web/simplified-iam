#!/usr/bin/env node
/**
 * Generate public/llms.txt and public/llms-full.txt from the blog content
 * collection, for AI crawlers (llmstxt.org convention).
 *
 *   node scripts/gen-llms.mjs           # write the files
 *   node scripts/gen-llms.mjs --check   # fail if they are stale (CI)
 *
 * Run from www/.
 */
import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE_URL = 'https://simplified-iam.com';
const SITE_NAME = 'Simplified-IAM';
const SUMMARY =
  'Open-source (MIT), self-hosted identity governance & administration (IGA): connect your directories, correlate accounts to identities, certify access, and keep an audit chain you can verify.';

const here = dirname(fileURLToPath(import.meta.url));
const www = resolve(here, '..');
const blogDir = join(www, 'src', 'content', 'blog');
const publicDir = join(www, 'public');

function parsePost(filename) {
  const src = readFileSync(join(blogDir, filename), 'utf8');
  const m = src.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n/);
  const front = m ? m[1] : '';
  const body = m ? src.slice(m[0].length) : src;

  const get = (key) => {
    const line = front.split(/\r?\n/).find((l) => l.startsWith(`${key}:`));
    if (!line) return '';
    const value = line.slice(key.length + 1).trim();
    if (
      (value.startsWith("'") && value.endsWith("'")) ||
      (value.startsWith('"') && value.endsWith('"'))
    ) {
      const quote = value[0];
      const inner = value.slice(1, -1);
      return inner.replace(quote === "'" ? /''/g : /""/g, quote === "'" ? "'" : '"');
    }
    return value;
  };

  const id = filename.replace(/\.md$/, '');
  return {
    id,
    url: `${SITE_URL}/blog/${id}`,
    title: get('title'),
    description: get('description'),
    pubDate: get('pubDate'),
    body,
  };
}

function buildOutputs() {
  const posts = readdirSync(blogDir)
    .filter((f) => f.endsWith('.md'))
    .map(parsePost)
    .sort((a, b) => (a.pubDate < b.pubDate ? 1 : a.pubDate > b.pubDate ? -1 : 0));

  const absolutize = (md) => md.replace(/\]\(\/blog\//g, `](${SITE_URL}/blog/`);

  const keyPages = [
    ['/', 'Home — what Simplified-IAM is'],
    ['/features', 'Features — connect, govern, prove, run'],
    ['/how-it-works', 'How it works — the connect, correlate, govern, prove loop'],
    ['/security', 'Security — audit chain, RBAC and the self-hosted posture'],
    ['/roadmap', 'Roadmap — shipped, next, planned'],
    ['/faq', 'FAQ — the questions an IAM lead asks'],
    ['/blog', 'Blog — IT governance guides and honest comparisons'],
  ];

  const index = [`# ${SITE_NAME}`, '', `> ${SUMMARY}`, ''];
  for (const [path, label] of keyPages) {
    index.push(`- [${label}](${SITE_URL}${path})`);
  }
  index.push('', '## Blog posts', '');
  for (const p of posts) {
    index.push(`- [${p.title}](${p.url}): ${p.description}`);
  }

  const full = [`# ${SITE_NAME}`, '', `> ${SUMMARY}`, ''];
  for (const p of posts) {
    full.push(`# ${p.title}`, '', `URL: ${p.url}`, '', absolutize(p.body.trim()), '');
  }

  return {
    count: posts.length,
    index: `${index.join('\n')}\n`,
    full: `${full.join('\n')}\n`,
  };
}

function main() {
  const { count, index, full } = buildOutputs();
  const indexPath = join(publicDir, 'llms.txt');
  const fullPath = join(publicDir, 'llms-full.txt');

  if (process.argv.includes('--check')) {
    let ok = true;
    for (const [path, content] of [
      [indexPath, index],
      [fullPath, full],
    ]) {
      let current = '';
      try {
        current = readFileSync(path, 'utf8');
      } catch {
        current = '';
      }
      if (current !== content) {
        console.error(`gen-llms: ${path} is stale - run "node scripts/gen-llms.mjs"`);
        ok = false;
      }
    }
    process.exit(ok ? 0 : 1);
  }

  writeFileSync(indexPath, index);
  writeFileSync(fullPath, full);
  console.log(`gen-llms: ${count} posts -> public/llms.txt + public/llms-full.txt`);
}

main();
