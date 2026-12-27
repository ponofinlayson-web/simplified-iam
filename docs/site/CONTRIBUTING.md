# Contributing to the documentation

How to write a page, caption a screenshot, and keep the generated reference in sync. The
reader-facing rules live in `contributing/docs-site.mdx`; this is the authoring contract.

## Page template

Every page that describes a UI flow follows this order. Landing pages open with "What you can do
here" as a `CardGroup` of task cards.

1. **Frontmatter** — `title`, `description`, `icon`. The description drives search: write it as
   the sentence a reader would type.
2. **One paragraph of purpose** — what the reader can do after reading.
3. **Prerequisites** — when something must exist first (a synced source, an identity, a role).
4. **`Steps` with the real UI labels in bold** — the label exactly as it appears in the app.
   Open the React view (`frontend/src/views/*.tsx`) and copy it; never guess a menu name.
5. **A screenshot in a `Frame`** — with a caption that matches the picture.
6. **Pitfalls as `Note` / `Warning`** — the things a user actually hits (many come from the
   gotchas in `AGENTS.md`).
7. **Related** — a `CardGroup` of the next pages.

Reference pages put the table first: the reader wants a fact, not a tutorial.

## Accuracy

Every statement about behaviour comes from the code or the docs on the branch: routers, schemas,
`docs/admin-guide.md`, `docs/SPEC.md`, `CHANGELOG.md`, the compose files. Do not invent features,
menu names, ports or environment variables. Never publish a secret, a token or a password other
than the documented default `admin/admin`, and never internal agent instructions.

## Screenshots

- Sources are `docs/screenshots/*.png`, captured by `scripts/*screenshots*.py` at 1440 px wide
  (the height fits the page). They are copied into `docs/site/images/` **with their original
  names**.
- **Caption from the picture, not the file name.** Derive a file's meaning from the script that
  produced it and the matching brief, and **view the image** before captioning it. A wrong
  caption is worse than none.
- Every file needs an entry in `reference/screenshots.captions.json`; the generator refuses to
  run when one is missing, or when a caption has no file.

To add one: capture → copy to `docs/site/images/` → caption in the JSON → regenerate → use it in
a `<Frame>` → commit both.

## Regenerate the reference pages

```bash
cd backend && uv run python ../scripts/gen_docs_reference.py          # regenerate
cd backend && uv run python ../scripts/gen_docs_reference.py --check  # exit 1 on drift
```

| File | Generated from |
|---|---|
| `reference/env-vars.mdx` | the `Settings` class (`backend/app/core/settings.py`) + `.env.example` |
| `reference/screenshots.mdx` | `docs/screenshots/` + `reference/screenshots.captions.json` |
| `reference/rbac.mdx` | the FastAPI dependency graph |
| `openapi.json` | `app.openapi()` — the REST API tab |

**Add a `Settings` field → describe it in the generator's `ENV_GROUPS` → run it → commit both.**
The generator fails when a field has no description, so a new setting cannot ship undocumented.
`backend/tests/test_docs_reference.py` and the `docs` CI job run the same check.

## Gates

```bash
cd docs/site && mint validate && mint broken-links && mint a11y
python scripts/check_docs_site.py http://localhost:3000 --dark
```

`mint validate` runs the content checks, the OpenAPI validation and a strict build. The crawler
(needs Playwright) proves every page is 200, every image loads and the internal documents are not
served; `--output-dir <dir>` additionally writes a full-page screenshot of every page there.

## Internal documents never publish

`docs/briefs/`, `docs/research/`, `docs/adr/`, `docs/SPEC.md`, `docs/decisions.md`, `AGENTS.md`
and `TASKS.md` live outside the content root and are listed in `.mintignore` (Mintlify's exclude
mechanism, gitignore syntax, next to `docs.json`). The checker asserts each answers 404.
