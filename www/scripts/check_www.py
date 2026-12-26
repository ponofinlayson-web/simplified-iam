#!/usr/bin/env python3
"""Crawl the built site (dev or preview) and check every internal link and image.

    /tmp/pw/bin/python scripts/check_www.py http://127.0.0.1:4321 [--out DIR] [--pages N]

For every page reachable from the home page through same-origin links:
  * the response is 200;
  * every <img> has a natural size (the file loaded and decoded);
  * no element makes the document wider than the viewport at 1440 and 360 (light and dark).
Writes full-page screenshots to --out (default /projects/scratch/www-review/) and prints a
summary. Exit status is non-zero when anything failed.

Playwright only; nothing here is installed into the site's package.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Browser, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

ALLOW_404 = {"/404", "/404.html"}


def same_origin(url: str, base: str) -> bool:
    return urlparse(url).netloc == urlparse(base).netloc


def normalise(url: str) -> str:
    """Strip fragment and trailing slash so /a and /a/#x are one page."""
    parts = urlparse(url)
    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return f"{parts.scheme}://{parts.netloc}{path}"


def discover(page: Page, base: str) -> set[str]:
    """Breadth-first over same-origin links, starting at base."""
    seen: set[str] = set()
    queue: deque[str] = deque([normalise(base)])
    while queue and len(seen) < 200:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        response = page.goto(url, wait_until="networkidle")
        if response is None or response.status >= 400:
            continue
        for href in page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)"):
            absolute = normalise(urljoin(url, href))
            if (
                same_origin(absolute, base)
                and not urlparse(absolute).path.startswith("/_")
                and not absolute.endswith((".png", ".svg", ".xml", ".ico", ".txt"))
            ):
                queue.append(absolute)
    return seen


def settle_images(page: Page, timeout_ms: int = 30_000) -> None:
    """Scroll through the page so lazy images are requested, waiting at each step until every
    image requested so far has decoded. Without this, `loading="lazy"` images far below the fold
    are counted as broken."""
    height = page.evaluate("document.body.scrollHeight")
    step = 600
    y = 0
    while y < height:
        page.evaluate(f"window.scrollTo(0, {y})")
        try:
            page.wait_for_function(
                "() => Array.from(document.images).every(i => i.complete)", timeout=timeout_ms
            )
        except PlaywrightTimeoutError:
            pass
        height = page.evaluate("document.body.scrollHeight")
        y += step
    page.evaluate("window.scrollTo(0, 0)")
    try:
        page.wait_for_function(
            "() => Array.from(document.images).every(i => i.complete)", timeout=timeout_ms
        )
    except PlaywrightTimeoutError:
        pass


def check_page(page: Page, url: str, viewport: dict, dark: bool) -> tuple[list[str], bool]:
    """Return (problems, horizontal_overflow)."""
    page.set_viewport_size(viewport)
    page.goto(url, wait_until="networkidle")
    page.evaluate("dark => document.documentElement.classList.toggle('dark', dark)", dark)
    settle_images(page)
    problems: list[str] = []

    broken = page.evaluate(
        """() => Array.from(document.images).filter(img => !img.complete || img.naturalWidth === 0)
             .map(img => img.currentSrc || img.src)"""
    )
    for src in broken:
        problems.append(f"broken image: {src}")

    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"
    )
    if overflow:
        width = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        problems.append(f"horizontal overflow: scrollWidth={width[0]} clientWidth={width[1]}")
    return problems, overflow


def shoot(page: Page, url: str, slug: str, out: Path, viewport: dict, dark: bool) -> Path:
    page.set_viewport_size(viewport)
    page.goto(url, wait_until="networkidle")
    page.evaluate("dark => document.documentElement.classList.toggle('dark', dark)", dark)
    page.evaluate("async () => await document.fonts.ready")
    settle_images(page)
    page.wait_for_timeout(200)
    target = out / f"{slug}-{'dark' if dark else 'light'}-{viewport['width']}.png"
    page.screenshot(path=str(target), full_page=True)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", help="e.g. http://127.0.0.1:4321")
    parser.add_argument("--out", default="/projects/scratch/www-review")
    parser.add_argument("--pages", type=int, default=50, help="max pages to check")
    args = parser.parse_args()

    base = normalise(args.base)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    failed = False
    with sync_playwright() as p:
        browser: Browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        pages = discover(page, base)
        pages = {u for u in pages if urlparse(u).path not in ALLOW_404}
        print(f"check_www: discovered {len(pages)} pages from {base}")

        # 1. status + link check on every discovered page
        for url in sorted(pages)[: args.pages]:
            response = page.goto(url, wait_until="networkidle")
            status = response.status if response else 0
            if status != 200:
                print(f"  FAIL {status} {url}")
                failed = True
                continue
            bad_links = page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]'))
                     .map(a => a.href)
                     .filter(h => h.startsWith(location.origin) && h.endsWith('#') === false)"""
            )
            for href in bad_links:
                r = page.request.get(href, max_redirects=5)
                if r.status >= 400:
                    print(f"  FAIL link {r.status} {href} (on {url})")
                    failed = True

        # 2. images + overflow, light and dark, 1440 and 360
        viewports = ({"width": 1440, "height": 900}, {"width": 360, "height": 800})
        broken_total = 0
        overflow_total = 0
        for url in sorted(pages):
            slug = urlparse(url).path.strip("/").replace("/", "-") or "home"
            for viewport in viewports:
                for dark in (False, True):
                    problems, overflow = check_page(page, url, viewport, dark)
                    broken_total += sum(1 for q in problems if "broken image" in q)
                    overflow_total += int(overflow)
                    for problem in problems:
                        print(f"  {viewport['width']}px {'dark' if dark else 'light'} {slug}: {problem}")
                        failed = True
                    if viewport["width"] in (1440, 360):
                        path = shoot(page, url, slug, out, viewport, dark)
                        if slug == "home":
                            print(f"  shot {path}")

        print(
            f"check_www: {len(pages)} pages, broken images {broken_total}, "
            f"overflowing (page, viewport, theme) combos {overflow_total}, "
            f"screenshots in {out}"
        )
        browser.close()

    print("check_www: OK" if not failed else "check_www: FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
