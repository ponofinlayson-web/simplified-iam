"""Inspect the live Q-stack volume: alembic version, Q tables, external columns."""

import sqlite3

conn = sqlite3.connect("/app/data/simplified-iam.db")
print("alembic version:", conn.execute("SELECT version_num FROM alembic_version").fetchall())
tables = [
    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
]
qtables = [
    t
    for t in tables
    if t
    in (
        "webhooks",
        "webhook_events",
        "api_keys",
        "syslog_settings",
        "integration_state",
        "itsm_configs",
        "itsm_sync_queue",
        "ingestion_connectors",
        "ingested_events",
        "launch_links",
        "launch_link_launches",
    )
]
print("Q tables present:", len(qtables), qtables)
cols = [r[1] for r in conn.execute("PRAGMA table_info(remediation_tasks)")]
print("external cols on remediation_tasks:", [c for c in cols if c.startswith("external")])
print("identities:", conn.execute("SELECT COUNT(*) FROM identities").fetchone()[0])
print("audit entries:", conn.execute("SELECT COUNT(*) FROM audit_entries").fetchone()[0])
