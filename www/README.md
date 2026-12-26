# simplified-iam.com — the marketing site

Astro 5 + Tailwind CSS v4, static output, Cloudflare Pages-ready. Brand-matched to the
Mintlify docs in `docs/site/` (same logo SVGs, same `#4F46E5` primary, Inter).

```
www/
  astro.config.mjs        site + sitemap + mdx + tailwind (vite plugin)
  src/
    layouts/Base.astro    <head>: SEO, OG/Twitter, canonical, JSON-LD, inline theme script
    components/           Header, Footer, Button, Badge, Section, Stat, Step, FeatureCard,
                          ScreenshotFrame (browser chrome + astro:assets <Image>),
                          RoadmapCard, FaqGroup (CSS-only <details>), LoopDiagram (inline SVG)
    pages/                index, features, how-it-works, screenshots, security, roadmap,
                          get-started, changelog, faq, community, privacy, 404
    content/              faq/, features/, roadmap/ (Markdown collections) and the two
                          generated files: changelog.json, screenshot-captions.json
    assets/brand/         logo-light.svg, logo-dark.svg, favicon.svg (copied from docs/site/)
    assets/screenshots/   the docs screenshots (copied, never edited; count = docs/screenshots)
    data/site.ts          SITE_URL, REPO_URL, VERSION, DESCRIPTION — change these in one place
    lib/content.ts        PILLARS, docsHref(), groupBy()
    styles/global.css     Tailwind theme tokens + the semantic surface variables
    og/home.html          the social card, rendered to public/og.png
  public/                 _headers (CSP, HSTS, cache), robots.txt, og.png, logos, favicon
  scripts/                sync-screenshots, gen-changelog, check-generated, gen-og, check_www
```

## Local development

```bash
cd www
npm ci
npm run dev          # http://localhost:4321, /api-less, hot reload
```

The dev server does not always notice a **new** page file; restart it after adding one.
Content collection edits are picked up by HMR.

## Build and check

```bash
npm run check        # astro check (TypeScript, strict) + check-generated
npm run test         # check-generated only
npm run build        # dist/ — static HTML, hashed /_astro/* assets, sitemap-index.xml
npm run preview      # serve dist/ on :4321
npm run lint         # prettier --check .
```

`check-generated` fails when any of these is stale or missing:

| Committed in `www/`                    | Source of truth                                 | Regenerate                          |
| -------------------------------------- | ----------------------------------------------- | ----------------------------------- |
| `src/assets/screenshots/*` (all)       | `docs/screenshots/*`                            | `node scripts/sync-screenshots.mjs` |
| `src/content/screenshot-captions.json` | `docs/site/reference/screenshots.captions.json` | `node scripts/sync-screenshots.mjs` |
| `src/content/changelog.json`           | `CHANGELOG.md`                                  | `node scripts/gen-changelog.mjs`    |

CI runs `npm run check` and `npm run build` on every push and pull request (`.github/workflows/ci.yml`, job `www`).

## Cloudflare Pages

| Setting                | Value                                                             |
| ---------------------- | ----------------------------------------------------------------- |
| Framework preset       | **Astro**                                                         |
| Root directory         | `www`                                                             |
| Build command          | `npm run build`                                                   |
| Build output directory | `dist`                                                            |
| Node version           | 24 (`NODE_VERSION=24`, or the default on the current build image) |
| Environment variables  | none                                                              |

`public/_headers` is served by Pages as-is: HSTS (2 years, preload), `X-Content-Type-Options`,
`X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, a CSP that allows only self
plus the inline styles and the two inline scripts the site actually uses, and a one-year
immutable cache on `/_astro/*`. `public/robots.txt` points at `sitemap-index.xml`. Every page
carries a canonical `https://simplified-iam.com/...` URL (`site` in `astro.config.mjs`).

Custom domain: add `simplified-iam.com` in the Pages project (Custom domains) — the apex and
`www.` — and the canonical URLs, sitemap and OG tags already assume it.

### Docs links until the docs have their own domain

The brief names `https://docs.iam-simplified.com/...` as the owner's docs domain. Until the
docs are deployed there, every docs link on the site points at the real file in the repository
(`https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/<page>.mdx`) through
`docsHref()` in `src/lib/content.ts`. Change that one function when the domain goes live; the
home-page "Get started" CTA points at `REPO_URL#documentation` for the same reason.

## Adding a page

1. `src/pages/<name>.astro` with `<Base title description path="/<name>">`.
2. Add it to `Header.astro` (desktop nav and mobile menu) and/or `Footer.astro`.
3. Restart the dev server; open it at 360 px and 1440 px in both themes.
4. `npm run check && npm run build` — the sitemap picks the page up from `site` + the route.

## Adding or changing a screenshot

Screenshots are produced by `scripts/*screenshots*.py` in the repository root, never edited by
hand, and captioned once in `docs/site/reference/screenshots.captions.json`.

```bash
node scripts/sync-screenshots.mjs     # copies docs/screenshots/* and the captions file
node scripts/check-generated.mjs      # must print "byte-identical" twice
```

The home page tour and the feature/how-it-works pages import specific files statically
(`import x from '../assets/screenshots/NN-name.png'`), which is what `astro:assets` needs to
produce width-constrained `srcset`s. The screenshots gallery uses an eager `import.meta.glob`.

## Regenerating the social card

```bash
CHROME_PATH=/path/to/chrome node scripts/gen-og.mjs     # writes public/og.png (1200×630)
```

`src/og/home.html` is plain HTML + CSS with the Inter file from `node_modules`; the script
renders it with Playwright's Chromium (`/tmp/pw` in the dev container). Re-run it after
changing the brand tokens or the tagline.

## Crawl check

```bash
npm run build
npm run preview                            # serves dist/ on :4322 — crawl the production build
/tmp/pw/bin/python scripts/check_www.py http://127.0.0.1:4322
```

Discovers every same-origin page from the home page, asserts 200 on each and on every internal
link, checks every `<img>` decoded (it scrolls each page and waits for `decode()` before
judging — a lazy image that has not been asked for yet is not a broken image), checks
horizontal overflow at 1440 and 360 in light and dark, and writes full-page screenshots to
`/projects/scratch/www-review/`.

## Accessibility and Lighthouse

Lighthouse (`npx lighthouse http://127.0.0.1:4322 --preset=desktop`; omit the preset for the
default mobile run) must stay at 100 / 100 / 100 / 100 on every page. The 404 page scores
SEO 66 because it is `noindex` on purpose. axe-core in both themes and at both widths, plus
the open mobile menu and every gallery filter, must report 0 violations — Lighthouse only
runs the light theme, and the dark `ink-*` tokens are a separate contrast calculation.

Every `text-fg-muted` / `text-fg-faint` must clear 4.5:1 on `surface`, `surface-subtle`,
`surface-sunken` **and** `brand-50` (the filter chips): change the token in `global.css`,
never the class on one element.

## What this site does not do

No analytics, no tag manager, no cookies, no third-party requests. The only JavaScript is the
inline theme toggle (before first paint, no flash), the header's mobile-menu toggle, and the
gallery's filter buttons. No React island; nothing ships a framework runtime.
