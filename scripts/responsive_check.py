"""Check the app renders without horizontal overflow at 1024px and 1440px.

Run with the throwaway Playwright env against a live stack (admin/admin):
    /tmp/pw/bin/python scripts/responsive_check.py
"""

from playwright.sync_api import sync_playwright

BASE = "http://localhost:8095"
errors = []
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
        for path in ("/campaigns", "/access-profiles", "/catalog", "/audit", "/users"):
            page.goto(f"{BASE}{path}")
            page.wait_for_timeout(900)
            overflow = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            print(f"{name} {path}: h-overflow={overflow}")
        page.screenshot(path=f"/tmp/resp_{name}.png")
        page.close()
    b.close()
print("pageerrors:", errors or "none")
