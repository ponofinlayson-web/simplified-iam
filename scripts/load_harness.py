#!/usr/bin/env python3
"""Phase U load harness: report p50/p95 latency for the hot endpoints at scale.

Run against a live instance whose database holds the 100k fixture (see ``seed_100k.py``):

    python3 scripts/load_harness.py [base_url] [--iterations 50]

Targets (p95, Postgres, 100k identities): list < 200 ms, search < 300 ms, dashboard < 500 ms.
The harness measures server round-trip latency and reports the p95; it does not fail the process
on a miss — it prints PASS/FAIL against the targets for the evidence log.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

TARGETS = {
    "list": 0.200,
    "search": 0.300,
    "dashboard": 0.500,
}


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = (len(ordered) - 1) * p
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", nargs="?", default="http://localhost:8095")
    parser.add_argument("--iterations", type=int, default=50)
    args = parser.parse_args()

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def req(method: str, path: str, body=None):
        data = None
        hdrs = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        request = urllib.request.Request(
            args.base_url + path, data=data, method=method, headers=hdrs
        )
        with opener.open(request, timeout=60) as resp:
            return resp.status

    status = req("POST", "/api/auth/login", {"username": USERNAME, "password": PASSWORD})
    if status != 200:
        print(f"login failed (HTTP {status})")
        raise SystemExit(1)

    cases = [
        ("list", "GET /api/identities?limit=50", "/api/identities?limit=50"),
        ("search", "GET /api/search?q=load-0001&limit=10", "/api/search?q=load-0001&limit=10"),
        ("dashboard", "GET /api/dashboard", "/api/dashboard"),
    ]

    print(f"load harness → {args.base_url} (n={args.iterations})")
    for key, label, path in cases:
        latencies: list[float] = []
        for _ in range(args.iterations):
            started = time.perf_counter()
            req("GET", path)
            latencies.append(time.perf_counter() - started)
        p50 = percentile(latencies, 0.50) * 1000
        p95 = percentile(latencies, 0.95) * 1000
        target_ms = TARGETS[key] * 1000
        verdict = "PASS" if p95 < target_ms else "FAIL"
        print(
            f"  {verdict}  {label:38s} p50={p50:7.1f}ms  "
            f"p95={p95:7.1f}ms  target<{target_ms:5.0f}ms"
        )
        if verdict == "FAIL":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
