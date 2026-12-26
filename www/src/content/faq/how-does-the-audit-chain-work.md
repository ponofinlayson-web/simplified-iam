---
id: how-does-the-audit-chain-work
question: How does the audit chain work?
group: Security
order: 0
---

Every write in the app appends an audit row **in the same database transaction**: actor, action, entity, IP, before/after details, the previous entry's hash and its own hash, computed as `sha256(prev_hash + canonical_json(entry))`. Change any row and every hash after it stops matching.

**Verify chain** in the Audit Log (and `GET /api/audit/verify`) recomputes the chain from the first entry and reports how many entries were checked. The log exports to CSV. Under concurrent writers the chain head is claimed with a compare-and-swap before insert, so parallel writes cannot fork the chain.
