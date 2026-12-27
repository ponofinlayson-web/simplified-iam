#!/usr/bin/env python3
"""Crawl a running Mintlify dev server and prove the documentation site is whole.

Checks, against the base URL given on the command line:

- every page in ``docs.json`` navigation answers 200 and is not the "Page not found" shell;
- every ``<img>`` on every page loads (``naturalWidth > 0`` in Chromium);
- the internal engineering documents (``/briefs/``, ``/research/``, ``/SPEC``, ``/TASKS``,
  ``/AGENTS``) are **not** served (404);
- with ``--output-dir <dir>``, a full-page screenshot of every page is written to that directory
  (``--dark`` adds dark-mode landing pages). Nothing is written by default.

Prints a summary line ``pages=<n> images=<n> broken=<n>`` and exits 1 when anything is broken.

Run with a Python environment that has Playwright and Chromium::

    python scripts/check_docs_site.py http://127.0.0.1:3010 --output-dir <dir outside the repo>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "docs" / "site"
DOCS_JSON = SITE / "docs.json"

# Paths that must never be served: internal engineering documents live outside the content root.
INTERNAL_PATHS = (
    "/briefs/",
    "/briefs/phase-a",
    "/research/",
    "/SPEC",
    "/SPEC.md",
    "/decisions",
    "/decisions.md",
    "/TASKS",
    "/AGENTS",
    "/AGENTS.md",
)

NOT_FOUND_MARKERS = ("Page not found", "Page Not Found")


def nav_pages(config: dict) -> list[str]:
    """Every page in navigation as a ``/slug`` (no ``.mdx`` suffix), in navigation order."""
    pages: list[str] = []
    for tab in config["navigation"]["tabs"]:
        for group in tab.get("groups", []):
            if group.get("root"):
                pages.append("/" + group["root"])
            pages.extend("/" + p for p in group.get("pages", []))
    return pages


def landing_pages(config: dict) -> set[str]:
    """The root page of every group that has one — the tab landing pages."""
    return {
        "/" + group["root"]
        for tab in config["navigation"]["tabs"]
        for group in tab.get("groups", [])
        if group.get("root")
    }


def _http_status(url: str) -> int:
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=15) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:  # noqa: BLE001 - any transport failure counts as not served
        return 0


async def check(base: str, out: Path | None, *, dark: bool) -> int:
    """Crawl every page; write review screenshots only when ``out`` is given."""
    config = json.loads(DOCS_JSON.read_text())
    pages = nav_pages(config)
    landings = landing_pages(config)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    broken: list[str] = []
    image_count = 0

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        themes = ("light", "dark") if dark else ("light",)
        for theme in themes:
            ctx = await browser.new_context(
                viewport={"width": 1440, "height": 900}, color_scheme=theme
            )
            page = await ctx.new_page()
            for slug in pages:
                resp = await page.goto(urljoin(base, slug.lstrip("/")), wait_until="networkidle")
                status = resp.status if resp else 0
                if status != 200:
                    broken.append(f"page {slug}: HTTP {status}")
                    continue
                body = await page.inner_text("body")
                if any(marker in body for marker in NOT_FOUND_MARKERS):
                    broken.append(f"page {slug}: not-found shell")
                    continue
                if theme == "light":
                    imgs = await page.eval_on_selector_all(
                        "img",
                        "els => els.map(e => ({src: e.getAttribute('src'), w: e.naturalWidth}))",
                    )
                    for img in imgs:
                        src = img.get("src") or ""
                        if not src or src.startswith("data:"):
                            continue
                        image_count += 1
                        if (img.get("w") or 0) <= 0:
                            broken.append(f"image {slug}: {src} (naturalWidth=0)")
                if out is not None and (theme == "light" or slug in landings):
                    name = slug.strip("/").replace("/", "-") or "home"
                    if theme == "dark":
                        name += "-dark"
                    await page.screenshot(path=str(out / f"{name}.png"), full_page=True)
            await ctx.close()
        await browser.close()

    for path in INTERNAL_PATHS:
        code = _http_status(urljoin(base, path.lstrip("/")))
        if code != 404:
            broken.append(f"internal {path}: HTTP {code} (expected 404)")

    print(f"pages={len(pages)} images={image_count} broken={len(broken)}")
    for line in broken:
        print("  BROKEN:", line)
    return 1 if broken else 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="http://127.0.0.1:3010")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="write a full-page screenshot of every page here (default: none). Use a directory "
        "outside the repository.",
    )
    parser.add_argument(
        "--no-shots",
        action="store_true",
        help="kept for older callers: no screenshots (already the default without --output-dir)",
    )
    parser.add_argument(
        "--dark", action="store_true", help="also check dark mode and shoot the landing pages"
    )
    args = parser.parse_args()
    base = args.url.rstrip("/") + "/"
    out = None if args.no_shots else args.output_dir
    return await check(base, out, dark=args.dark)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
