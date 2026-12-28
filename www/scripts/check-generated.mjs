#!/usr/bin/env node
/**
 * Fail when a generated artefact is not what a fresh generation would produce:
 *
 *  - src/content/changelog.json must equal scripts/gen-changelog.mjs run against ../CHANGELOG.md
 *  - every file in src/assets/screenshots/ must be byte-identical to docs/screenshots/, and no
 *    screenshot may be missing (the gallery shows all of them)
 *
 * CI runs this (npm run check / npm run test); nothing is written.
 */
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const www = resolve(here, '..');
const root = resolve(www, '..');

let failed = false;
const fail = (message) => {
  console.error(`check-generated: ${message}`);
  failed = true;
};

const sha = (file) => createHash('sha256').update(readFileSync(file)).digest('hex');

// 1. changelog.json ---------------------------------------------------------------------------

const changelogTarget = join(www, 'src', 'content', 'changelog.json');
if (!existsSync(changelogTarget)) {
  fail(`${changelogTarget} is missing - run "node scripts/gen-changelog.mjs"`);
} else {
  const committed = JSON.parse(readFileSync(changelogTarget, 'utf8'));
  const fresh = spawnSync(process.execPath, [join(here, 'gen-changelog.mjs'), '--stdout'], {
    encoding: 'utf8',
    cwd: www,
  });
  if (fresh.status !== 0) {
    fail(`gen-changelog.mjs exited ${fresh.status}: ${fresh.stderr}`);
  } else {
    const freshJson = JSON.stringify(JSON.parse(fresh.stdout));
    if (JSON.stringify(committed) !== freshJson) {
      fail(
        'src/content/changelog.json is stale - run "node scripts/gen-changelog.mjs" and commit it',
      );
    }
  }
}

// 2. screenshots -----------------------------------------------------------------------------

const sourceDir = join(root, 'docs', 'screenshots');
const targetDir = join(www, 'src', 'assets', 'screenshots');

if (!existsSync(sourceDir)) {
  fail(`${sourceDir} does not exist`);
} else {
  const images = (dir) =>
    readdirSync(dir)
      .filter((name) => /\.(png|jpe?g|webp|gif|avif)$/i.test(name))
      .sort();
  const sources = images(sourceDir);
  const targets = existsSync(targetDir) ? images(targetDir) : [];

  let identical = 0;
  for (const name of sources) {
    const from = join(sourceDir, name);
    const to = join(targetDir, name);
    if (!existsSync(to)) {
      fail(
        `www/src/assets/screenshots/${name} is missing - run "node scripts/sync-screenshots.mjs"`,
      );
      continue;
    }
    const a = sha(from);
    const b = sha(to);
    if (a !== b) {
      fail(
        `www/src/assets/screenshots/${name} differs from docs/screenshots/${name} - re-run sync-screenshots.mjs`,
      );
    } else {
      identical += 1;
    }
  }
  for (const name of targets) {
    if (!sources.includes(name)) {
      fail(`www/src/assets/screenshots/${name} has no counterpart in docs/screenshots/`);
    }
  }
  console.log(
    `check-generated: ${identical}/${sources.length} screenshots byte-identical to docs/screenshots/`,
  );
}

// 3. screenshot captions -----------------------------------------------------------------------

const captionsSource = join(root, 'docs', 'site', 'reference', 'screenshots.captions.json');
const captionsTarget = join(www, 'src', 'content', 'screenshot-captions.json');
if (!existsSync(captionsSource)) {
  fail(`${captionsSource} does not exist`);
} else if (!existsSync(captionsTarget)) {
  fail('src/content/screenshot-captions.json is missing - run "node scripts/sync-screenshots.mjs"');
} else if (sha(captionsSource) !== sha(captionsTarget)) {
  fail(
    'src/content/screenshot-captions.json differs from docs/site/reference/screenshots.captions.json - re-run sync-screenshots.mjs',
  );
} else {
  console.log(
    'check-generated: screenshot captions byte-identical to docs/site/reference/screenshots.captions.json',
  );
}

// 4. tracked -----------------------------------------------------------------------------------

// A file that is on disk but ignored (the root .gitignore has `data/`, which once swallowed
// src/data/site.ts) is invisible in `git status`: the build passes locally and fails on a clean
// checkout. Nothing under www/ except bytecode caches may be ignored-but-present.
if (existsSync(join(root, '.git'))) {
  const ignored = spawnSync(
    'git',
    ['ls-files', '--others', '--ignored', '--exclude-standard', '--', 'src', 'public', 'scripts'],
    { encoding: 'utf8', cwd: www },
  );
  if (ignored.status !== 0) {
    fail(`git ls-files exited ${ignored.status}: ${ignored.stderr}`);
  } else {
    const files = ignored.stdout
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line && !line.includes('__pycache__/') && !line.endsWith('.pyc'));
    for (const file of files) {
      fail(
        `${file} is on disk but ignored by .gitignore - a clean checkout lacks it (add a !exception and track it)`,
      );
    }
    if (!files.length)
      console.log('check-generated: no ignored-but-present files under www/src, public, scripts');
  }
}

// 5. llms.txt / llms-full.txt ------------------------------------------------------------------

{
  const gen = spawnSync(process.execPath, [join(here, 'gen-llms.mjs'), '--check'], {
    encoding: 'utf8',
    cwd: www,
  });
  if (gen.status !== 0) {
    fail('llms.txt / llms-full.txt are stale - run "node scripts/gen-llms.mjs" and commit them');
  } else {
    console.log('check-generated: llms.txt and llms-full.txt up to date');
  }
}

if (failed) {
  console.error('check-generated: FAILED');
  process.exit(1);
}
console.log('check-generated: OK');
