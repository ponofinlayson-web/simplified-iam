#!/usr/bin/env node
/**
 * Turn ../CHANGELOG.md into src/content/changelog.json at build time.
 *
 * The marketing site needs structure, not markdown: one entry per version with its date and its
 * sections, and each bullet as an item whose bold lead-in is split out as a title. No dates are
 * invented and no wording is changed — the text is the changelog's own.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const source = join(root, 'CHANGELOG.md');
const target = join(root, 'www', 'src', 'content', 'changelog.json');

const raw = readFileSync(source, 'utf8').replace(/\r\n/g, '\n');
const lines = raw.split('\n');

/** @typedef {{ version: string, date: string | null, sections: { title: string, items: { title: string | null, text: string }[] }[] }} Entry */

/** @type {Entry[]} */
const entries = [];
let current = null;
let section = null;
let paragraph = null;
let bulletText = null; // the bullet being collected, before its indented continuation lines
let sectionTitle = null; // the last ### heading: the parent of a #### sub-heading

const VERSION_RE = /^## \[([^\]]+)\](?:\s*-\s*(\d{4}-\d{2}-\d{2}))?\s*$/;
const SECTION_RE = /^### (.+)$/;
const SUBSECTION_RE = /^#### (.+)$/;
const BULLET_RE = /^- (.+)$/;
const BOLD_LEAD_RE = /^\*\*(.+?)\*\*\s*(?:[:—-]\s*)?(.*)$/;

function flushParagraph() {
  flushBullet();
  if (paragraph && section) {
    const text = paragraph.replace(/\s+/g, ' ').trim();
    if (text) section.items.push({ title: null, text });
  }
  paragraph = null;
}

/** Close the bullet being collected (a bullet's indented continuation lines belong to it). */
function flushBullet() {
  if (bulletText !== null && section) {
    const text = bulletText.replace(/\s+/g, ' ').trim();
    const lead = BOLD_LEAD_RE.exec(text);
    if (lead) section.items.push({ title: lead[1].trim(), text: lead[2].trim() });
    else section.items.push({ title: null, text });
  }
  bulletText = null;
}

function flushSection() {
  flushParagraph();
  section = null;
}

function openSection(title, isHeading = false) {
  flushSection();
  if (!current) return;
  if (isHeading) sectionTitle = title.trim();
  section = { title: title.trim(), items: [] };
  current.sections.push(section);
}

for (const line of lines) {
  const version = VERSION_RE.exec(line);
  if (version) {
    flushSection();
    current = {
      version: version[1],
      date: version[2] ?? null,
      sections: [],
    };
    entries.push(current);
    continue;
  }

  if (!current) continue; // preamble

  const heading = SECTION_RE.exec(line);
  if (heading) {
    openSection(heading[1], true);
    continue;
  }

  // A phase block uses #### Added / #### Fixed under its ### heading: keep it as a section
  // named after both ("Phase O - connector pack (run 1) - Added") instead of a raw bullet.
  const sub = SUBSECTION_RE.exec(line);
  if (sub) {
    openSection(sectionTitle ? `${sectionTitle} - ${sub[1].trim()}` : sub[1].trim());
    continue;
  }

  if (line.startsWith('## ')) {
    flushSection();
    continue;
  }

  if (!section) {
    // Text directly under a version heading becomes a section named after the phase line.
    if (line.trim()) openSection('Summary');
    else continue;
  }

  const bullet = BULLET_RE.exec(line);
  if (bullet) {
    flushParagraph();
    bulletText = bullet[1].trim();
    continue;
  }

  if (!line.trim()) {
    flushParagraph();
    continue;
  }

  // An indented line that is not a bullet continues the bullet above it (markdown: a list item
  // can wrap); joined before the bold lead-in is split, so a chip split across the line break
  // stays whole.
  if (bulletText !== null && /^\s/.test(line)) {
    bulletText = `${bulletText} ${line.trim()}`;
    continue;
  }

  paragraph = paragraph ? `${paragraph} ${line.trim()}` : line.trim();
}

flushSection();

const out = {
  generatedFrom: 'CHANGELOG.md',
  // A heading followed directly by a sub-heading owns no items: drop the empty section.
  entries: entries.map((entry) => ({
    ...entry,
    sections: entry.sections.filter((s) => s.items.length > 0),
  })),
};

const json = `${JSON.stringify(out, null, 2)}\n`;

if (process.argv.includes('--stdout')) {
  // Used by check-generated.mjs to compare against the committed file without touching it.
  process.stdout.write(json);
} else {
  writeFileSync(target, json);
  console.log(
    `gen-changelog: wrote ${entries.length} versions, ${entries.reduce((n, e) => n + e.sections.length, 0)} sections to ${target}`,
  );
}
