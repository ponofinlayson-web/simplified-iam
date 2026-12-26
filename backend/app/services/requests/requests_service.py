"""Access request service — one namespace over the split modules (≤ 400 lines each).

- :mod:`routing`        every role resolves; recipient/requester are ``locked`` rows
- :mod:`submit`         validations, the route, one approval row per role
- :mod:`lifecycle`      parallel decisions, the override hook, recompute
- :mod:`actions`        reassign, cancel, comments
- :mod:`fulfilment`     the grant task (open / done / detected by sync / cancelled)
- :mod:`notifications`  first notices + repeats through Run 1's policies, one-off outcomes
- :mod:`queries`        lists, stats, pending approvals, serialisation, CSV
"""

from __future__ import annotations

from app.services.requests.actions import (
    add_comment,
    cancel_request,
    reassign_approval,
)
from app.services.requests.common import (
    OPEN_STATUSES,
    RequestError,
    actor_identity,
    actor_identity_id,
    excluded_identity_ids,
    get_request,
    grant_task_of,
    identity_holds_all,
    name_of,
    open_request_count,
    participant_identity_ids,
    profile_privileged,
)
from app.services.requests.fulfilment import (
    detect_fulfilment_after_sync,
    ensure_recipient_may_not_close,
    fulfil_from_task,
    grant_checklist_out,
    open_grant_task,
)
from app.services.requests.lifecycle import (
    apply_override_decision,
    approved_override_for,
    decide,
    pending_steps,
    recompute_status,
)
from app.services.requests.queries import (
    CSV_COLUMNS,
    list_requests,
    pending_approvals,
    request_out,
    requests_to_csv,
    stats,
)
from app.services.requests.routing import (
    ADMIN_LABEL,
    LOCK_REASON,
    RequestRoute,
    RouteStep,
    dedupe_assignees,
    resolve_request_route,
    route_sentence,
)
from app.services.requests.submit import (
    create_request,
    effective_route,
    preview_route,
)

__all__ = [
    "ADMIN_LABEL",
    "CSV_COLUMNS",
    "LOCK_REASON",
    "OPEN_STATUSES",
    "RequestError",
    "RequestRoute",
    "RouteStep",
    "actor_identity",
    "actor_identity_id",
    "add_comment",
    "apply_override_decision",
    "approved_override_for",
    "cancel_request",
    "create_request",
    "decide",
    "dedupe_assignees",
    "detect_fulfilment_after_sync",
    "effective_route",
    "ensure_recipient_may_not_close",
    "excluded_identity_ids",
    "fulfil_from_task",
    "get_request",
    "grant_checklist_out",
    "grant_task_of",
    "identity_holds_all",
    "list_requests",
    "name_of",
    "open_grant_task",
    "open_request_count",
    "participant_identity_ids",
    "pending_approvals",
    "pending_steps",
    "preview_route",
    "profile_privileged",
    "reassign_approval",
    "recompute_status",
    "request_out",
    "requests_to_csv",
    "resolve_request_route",
    "route_sentence",
    "stats",
]
