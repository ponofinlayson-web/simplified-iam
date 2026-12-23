# Simplified-IAM

**Open-source, self-hosted identity governance & administration — the simple alternative to
enterprise IGA.** Connect your directories, files, and APIs; correlate accounts to identities;
govern access with certifications and a tamper-evident audit trail.

> Clean-room project inspired by the concepts of SailPoint IdentityNow. No SailPoint code or
> assets. MIT licensed. [simplified-iam.com](https://simplified-iam.com)

## Why

Enterprise IGA is powerful but heavy: appliances, consultants, six-figure licenses. Most teams
need the core loop — **connect → correlate → govern** — in something they can run on a laptop or a
small server and actually read the source of. That is Simplified-IAM.

## Features (v1 target)

- **Sources & connectors**: delimited files (CSV/TSV/XLSX), LDAP / Active Directory, Microsoft
  Entra ID, and generic REST/Web APIs.
- **Authentication**: local passwords, **LDAP/AD pass-through** (bind with your directory
  password), **Microsoft Entra OIDC SSO**.
- **Aggregation**: scheduled or manual sync with run history, stats, and a deletion guard.
- **Correlation**: ordered attribute criteria linking accounts to identities, with an
  uncorrelated-accounts worklist.
- **Identity profiles**: authoritative sources, attribute mappings, lifecycle states.
- **Access model**: entitlements (groups, roles, permissions, app roles) and access profiles.
- **Governance**: certification campaigns with approve/revoke decisions and reports.
- **Audit**: append-only hash-chained log with verification and CSV export.
- **Beautiful UI**: calm, dense-where-it-helps dashboard and wizards; light + dark themes.

## Quick start

```bash
# with Docker
docker compose up -d --build        # http://localhost:8095

# or local development
cd backend && uv sync && uv run uvicorn app.main:app --reload --port 8095
cd frontend && npm install && npm run dev   # http://localhost:5173
```

First run: open the app, create the bootstrap admin (or set `SIA_BOOTSTRAP_ADMIN_PASSWORD`).

## Documentation

- [Product specification](docs/SPEC.md) — domain model, features, architecture, API, security.
- [SailPoint IdentityNow research](docs/research/sailpoint-identitynow-research.md) — the domain
  study behind the design.
- [Changelog](CHANGELOG.md)

## Status

v0.1.0 — foundation. See [TASKS.md](TASKS.md) for the roadmap.

## License

MIT — see [LICENSE](LICENSE).
