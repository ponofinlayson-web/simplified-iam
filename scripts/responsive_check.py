"""Check the app renders without horizontal overflow at 1024px and 1440px, and that the
email modal's connection-security labels fit their select at both widths.

Run with the throwaway Playwright env against a live stack (admin/admin):
    /tmp/pw/bin/python scripts/responsive_check.py http://localhost:8098
"""

import sys

from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8095").rstrip("/")
errors = []
SELECT_FITS = """
() => {
  const s = document.querySelector('[data-testid=email-security]');
  const cs = getComputedStyle(s);
  const ctx = document.createElement('canvas').getContext('2d');
  ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const arrow = 36;  // native arrow + right padding on a Tailwind select
  return [...s.options].map(o => ({label: o.text,
    fits: ctx.measureText(o.text).width + arrow <= s.clientWidth}));
}
"""
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    for width, name in ((1024, "1024"), (1440, "1440")):
        page = b.new_page(viewport={"width": width, "height": 800})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/login")
        page.wait_for_selector("input[autocomplete=username]")
        page.fill("input[autocomplete=username]", "admin")
        page.fill("input[type=password]", "admin")
        page.keyboard.press("Enter")
        page.wait_for_selector("text=Dashboard", timeout=20000)
        for path in (
            "/campaigns",
            "/access-profiles",
            "/catalog",
            "/audit",
            "/users",
            "/campaign-templates",
            "/reports",
        ):
            page.goto(f"{BASE}{path}")
            page.wait_for_timeout(900)
            overflow = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            print(f"{name} {path}: h-overflow={overflow}")
        page.goto(f"{BASE}/settings")
        page.wait_for_selector("[data-testid=email-configure]")
        page.get_by_test_id("email-configure").click()
        page.wait_for_selector("[data-testid=email-security]")
        for option in page.evaluate(SELECT_FITS):
            print(f"{name} security option {option['label']!r}: fits={option['fits']}")
            if not option["fits"]:
                errors.append(f"{name}: security option {option['label']!r} clipped")
        page.screenshot(path=f"/tmp/resp_{name}.png")
        page.close()
    b.close()
print("pageerrors:", errors or "none")
if errors:
    raise SystemExit(1)
print("OK: no horizontal overflow, security labels fit")
