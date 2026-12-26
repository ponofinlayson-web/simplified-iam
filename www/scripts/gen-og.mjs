/**
 * Render src/og/home.html to public/og.png (1200 × 630) with Playwright's Chromium.
 *
 * Usage: node scripts/gen-og.mjs [--browser <path-to-chromium>]
 *
 * Playwright is not a dependency of the site; the container has it in /tmp/pw. The script
 * accepts a browser executable so any Chromium works (CHROME_PATH, playwright's, system).
 */
import { existsSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { spawnSync } from 'node:child_process';

const here = dirname(fileURLToPath(import.meta.url));
const www = resolve(here, '..');
const source = join(www, 'src', 'og', 'home.html');
const target = join(www, 'public', 'og.png');

if (!existsSync(source)) {
  console.error(`gen-og: ${source} does not exist`);
  process.exit(1);
}

const args = process.argv.slice(2);
const browserArg = args.includes('--browser') ? args[args.indexOf('--browser') + 1] : null;
const browser = browserArg ?? process.env.CHROME_PATH ?? null;

if (!browser) {
  console.error(
    'gen-og: no browser. Pass --browser <chromium> or set CHROME_PATH (e.g. the Playwright Chromium under ~/.cache/ms-playwright).',
  );
  process.exit(1);
}

const script = `
import json, sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=sys.argv[1])
    page = b.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
    page.goto(sys.argv[2])
    page.wait_for_function("document.fonts.status === 'loaded'")
    page.screenshot(path=sys.argv[3], clip={"x": 0, "y": 0, "width": 1200, "height": 630})
    b.close()
print("ok")
`;

const py = spawnSync(
  '/tmp/pw/bin/python',
  ['-c', script, browser, pathToFileURL(source).href, target],
  {
    encoding: 'utf8',
  },
);
if (py.status !== 0) {
  console.error(py.stderr || py.stdout);
  console.error('gen-og: Playwright render failed (needs /tmp/pw with playwright + chromium).');
  process.exit(1);
}
if (!existsSync(target)) {
  console.error(`gen-og: expected ${target} but it was not written`);
  process.exit(1);
}
mkdirSync(dirname(target), { recursive: true });
console.log(`gen-og: wrote ${target} (1200x630)`);
