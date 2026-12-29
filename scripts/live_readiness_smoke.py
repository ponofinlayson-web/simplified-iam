#!/usr/bin/env python3
"""Live readiness smoke: production validations, readiness card, metrics and security headers.

Run on the host (needs ``docker``) against a built ``simplified-iam:local`` image. The smoke is
self-contained: it boots one-off production containers to prove the refusal-to-start and the
successful boot, then checks the readiness card, the metrics endpoint with and without a token,
and the security headers.

    python3 scripts/live_readiness_smoke.py
    SIA_IMAGE=simplified-iam:local python3 scripts/live_readiness_smoke.py
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

IMAGE = os.environ.get("SIA_IMAGE", "simplified-iam:local")
SECRET = "readiness-smoke-secret-key-0123456789"
PASSWORD = "Readiness-Pass-123"
TOKEN = "readiness-metrics-token-0123456789"

EXPECTED_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "X-Frame-Options": "DENY",
}

READINESS_KEYS = {
    "secret_key",
    "secrets_encrypted",
    "production_env",
    "postgres_database",
    "admin_password",
    "private_urls_disabled",
    "ldap_plaintext_off",
    "scheduler_single",
    "metrics_token",
    "hsts_on",
    "https",
    "last_backup",
}


class Check:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            raise SystemExit(1)
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()


def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sudo", "-n", "docker", *args],
        capture_output=True,
        text=True,
        timeout=120,
    )


def production_env(extra: dict[str, str] | None = None) -> list[str]:
    env = [
        "-e",
        "SIA_ENV=production",
        "-e",
        f"SIA_SECRET_KEY={SECRET}",
        "-e",
        f"SIA_BOOTSTRAP_ADMIN_PASSWORD={PASSWORD}",
        "-e",
        "SIA_TRUSTED_HOSTS=example.com",
    ]
    for key, value in (extra or {}).items():
        env += ["-e", f"{key}={value}"]
    return env


def http_get(url: str, *, headers: dict | None = None, timeout: float = 10.0):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def main() -> None:
    # 1. production mode refuses to start without SIA_TRUSTED_HOSTS
    failed = docker(
        "run",
        "--rm",
        "-e",
        "SIA_ENV=production",
        "-e",
        f"SIA_SECRET_KEY={SECRET}",
        "-e",
        f"SIA_BOOTSTRAP_ADMIN_PASSWORD={PASSWORD}",
        IMAGE,
    )
    check.ok(
        "production boot without trusted hosts fails",
        failed.returncode != 0,
        f"rc={failed.returncode}",
    )
    check.ok(
        "failure names SIA_TRUSTED_HOSTS",
        "SIA_TRUSTED_HOSTS" in (failed.stdout + failed.stderr),
        "message present",
    )

    # 2. production boot with trusted hosts succeeds
    container = "sia-readiness-boot"
    docker("rm", "-f", container)
    started = docker(
        "run",
        "-d",
        "--name",
        container,
        *production_env(),
        IMAGE,
    )
    check.ok(
        "production boot with trusted hosts starts",
        started.returncode == 0,
        started.stderr.strip(),
    )
    host_port = ""
    try:
        port = docker("port", container, "8095")
        host_port = port.stdout.strip().split(":")[-1]
        check.ok("container published a port", bool(host_port), f"port={host_port}")
        base = f"http://127.0.0.1:{host_port}"

        deadline = time.monotonic() + 45
        health_status = None
        while time.monotonic() < deadline:
            health_status, _ = http_get(f"{base}/api/health", timeout=3)
            if health_status == 200:
                break
            time.sleep(1.0)
        check.ok("healthy after successful boot", health_status == 200, f"HTTP {health_status}")

        # 3. readiness card states (production: env pass, secret pass, admin pass)
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def post_json(url: str, payload: dict):
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())

        login_status, _ = post_json(
            f"{base}/api/auth/login", {"username": "admin", "password": PASSWORD}
        )
        check.ok("production admin login", login_status == 200, f"HTTP {login_status}")
        req = urllib.request.Request(f"{base}/api/settings/readiness")
        with opener.open(req, timeout=15) as resp:
            readiness = json.loads(resp.read().decode())
        by_key = {item["key"]: item for item in readiness}
        check.ok(
            "readiness card lists every check",
            set(by_key) >= READINESS_KEYS,
            f"{len(by_key)} items",
        )
        check.ok(
            "production_env / secret_key / admin_password all pass",
            by_key["production_env"]["status"] == "pass"
            and by_key["secret_key"]["status"] == "pass"
            and by_key["admin_password"]["status"] == "pass",
            f"env={by_key['production_env']['status']} "
            f"secret={by_key['secret_key']['status']} "
            f"admin={by_key['admin_password']['status']}",
        )
        check.ok(
            "postgres_database warns on SQLite",
            by_key["postgres_database"]["status"] == "warn",
            by_key["postgres_database"]["detail"],
        )

        # 4. metrics without token
        status, body = http_get(f"{base}/metrics")
        check.ok(
            "metrics endpoint open when no token is set",
            status == 200 and "sia_" in body,
            f"HTTP {status}",
        )

        # 6. security headers on / and /api/health
        for path in ("/", "/api/health"):
            status, _ = http_get(f"{base}{path}")
            # Re-read headers via a raw urlopen so we can inspect them.
            req = urllib.request.Request(f"{base}{path}")
            with urllib.request.urlopen(req, timeout=15) as resp:
                headers = {k.lower(): v for k, v in resp.headers.items()}
            ok = all(headers.get(k.lower()) == v for k, v in EXPECTED_HEADERS.items())
            check.ok(f"security headers on {path}", ok, "all present")
    finally:
        docker("rm", "-f", container)

    # 5. metrics with token
    tok_container = "sia-readiness-token"
    docker("rm", "-f", tok_container)
    docker(
        "run",
        "-d",
        "--name",
        tok_container,
        *production_env({"SIA_METRICS_TOKEN": TOKEN}),
        IMAGE,
    )
    try:
        port = docker("port", tok_container, "8095")
        host_port = port.stdout.strip().split(":")[-1]
        base = f"http://127.0.0.1:{host_port}"
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            status, _ = http_get(f"{base}/api/health", timeout=3)
            if status == 200:
                break
            time.sleep(1.0)
        status, _ = http_get(f"{base}/metrics")
        check.ok("metrics 401 without bearer when token set", status == 401, f"HTTP {status}")
        status, body = http_get(f"{base}/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
        check.ok(
            "metrics 200 with bearer token",
            status == 200 and "sia_" in body,
            f"HTTP {status}",
        )
    finally:
        docker("rm", "-f", tok_container)

    print(f"\n{check.passed} checks passed")


if __name__ == "__main__":
    main()
