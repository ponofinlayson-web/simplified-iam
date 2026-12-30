#!/usr/bin/env python3
"""WCAG 2.1 AA gate: run axe-core over every app route in both themes at 360 and 1440.

Reuses Phase W's axe pattern across the SPA (inject ``axe.min.js``, ``axe.run`` with the
``wcag2a/aa + wcag21a/aa + best-practice`` tags). It logs in as admin, visits each route, and
fails the gate on any serious/critical violation (the AA bar). All violations are also written
to ``axe-report.json`` next to this script.

Run with the throwaway Playwright env against a live stack (admin/admin):

    /tmp/pw/bin/python scripts/axe_gate.py http://localhost:8104
    # axe-core must be present: cd frontend && npm install --no-save axe-core
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
AXE = (
    Path(__file__).resolve().parent.parent / "frontend" / "node_modules" / "axe-core" / "axe.min.js"
).read_text()

# List/detail-less routes an admin can reach; detail routes need a concrete id and are covered
# by their list page's shared chrome. The wizard (/sources/new) and role-scoped reviewer pages
# are excluded because an admin lands elsewhere.
ROUTES = [
    "/",
    "/sources",
    "/identities",
    "/identities/profiles",
    "/lifecycle",
    "/entitlements",
    "/access-profiles",
    "/delegations",
    "/catalog",
    "/policies",
    "/violations",
    "/risk",
    "/campaigns",
    "/campaign-templates",
    "/reports",
    "/remediation",
    "/approvals",
    "/requests",
    "/automation",
    "/audit",
    "/users",
    "/settings",
    "/email/log",
    "/syncs",
]

RUN_JS = """
async (src) => {
  if (!window.__axe_injected) {
    eval(src);
    window.__axe_injected = true;
  }
  return await axe.run(document, {
    runOnly: { type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','best-practice'] }
  });
}
"""


def main() -> None:
    violations: dict[tuple, dict] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        for theme in ("light", "dark"):
            for width in (360, 1440):
                context = browser.new_context(
                    viewport={"width": width, "height": 900}, color_scheme=theme
                )
                page = context.new_page()
                page.goto(f"{BASE}/login")
                page.wait_for_selector("input[autocomplete=username]")
                page.fill("input[autocomplete=username]", "admin")
                page.fill("input[type=password]", "admin")
                page.keyboard.press("Enter")
                page.wait_for_selector("text=Dashboard", timeout=20000)
                for path in ROUTES:
                    page.goto(BASE + path, wait_until="networkidle")
                    page.wait_for_timeout(150)
                    try:
                        result = page.evaluate(RUN_JS, AXE)
                    except Exception as exc:  # pragma: no cover - a route 500 is reported loudly
                        violations[(path, theme, width, "evaluate")] = {
                            "impact": "critical",
                            "nodes": [[str(exc), ""]],
                        }
                        continue
                    for item in result["violations"]:
                        key = (item["id"], path, theme, width)
                        nodes = [
                            (
                                (node["target"][0] if node["target"] else ""),
                                (node.get("failureSummary") or "")[:200],
                            )
                            for node in item["nodes"][:3]
                        ]
                        violations[key] = {"impact": item["impact"], "nodes": nodes}
                context.close()
        browser.close()

    report = {
        "|".join(str(part) for part in key): value for key, value in sorted(violations.items())
    }
    (Path(__file__).resolve().parent.parent / "axe-report.json").write_text(
        json.dumps(report, indent=2, default=str)
    )
    serious = {k: v for k, v in report.items() if v["impact"] in ("serious", "critical")}
    if not report:
        print(f"axe: 0 violations across {len(ROUTES)} routes × 2 themes × 2 widths")
    else:
        for key, info in report.items():
            print(f"{key}  [{info['impact']}]")
            for node in info["nodes"]:
                print(f"    {node}")
        print(f"axe: {len(report)} violations ({len(serious)} serious/critical) → axe-report.json")
    if serious:
        sys.exit(1)
    print("axe gate: green (no serious/critical)")


if __name__ == "__main__":
    main()
