#!/usr/bin/env node
/**
 * Copy product screenshots from docs/screenshots/ into www/src/assets/screenshots/.
 *
 * Copy only, original names kept, so astro:assets can optimise them at build time. Every file in
 * docs/screenshots/ is copied: the gallery page shows all of them and the check-generated script
 * fails when a copy is missing or differs by a single byte.
 */
import { copyFileSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const source = join(root, 'docs', 'screenshots');
const target = join(root, 'www', 'src', 'assets', 'screenshots');
const captionsSource = join(root, 'docs', 'site', 'reference', 'screenshots.captions.json');
const captionsTarget = join(root, 'www', 'src', 'content', 'screenshot-captions.json');

if (!existsSync(source)) {
  console.error(`sync-screenshots: ${source} does not exist`);
  process.exit(1);
}

mkdirSync(target, { recursive: true });
mkdirSync(dirname(captionsTarget), { recursive: true });

const files = readdirSync(source).filter((name) => /\.(png|jpe?g|webp|gif|avif)$/i.test(name));
let copied = 0;
for (const name of files) {
  const from = join(source, name);
  const to = join(target, name);
  copyFileSync(from, to);
  copied += 1;
}

if (!existsSync(captionsSource)) {
  console.error(`sync-screenshots: ${captionsSource} does not exist`);
  process.exit(1);
}
copyFileSync(captionsSource, captionsTarget);
console.log(
  `sync-screenshots: copied ${copied} files to ${target} and the captions file to ${captionsTarget}`,
);
