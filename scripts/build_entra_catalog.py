#!/usr/bin/env python3
"""Build ``backend/app/data/role_catalog/microsoft-entra-id.json`` from the Microsoft page.

The catalog is shipped data: a human runs this script when Microsoft changes the page, never
the application. It parses the saved HTML of
https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/permissions-reference
with the standard library only and writes the vendor file with ``privileged: null`` for every
role, so the loader computes the flag from the shipped sensitive-action rules and the rule stays
the single source of truth.

Usage::

    curl -sL -A "Mozilla/5.0" -o /tmp/permissions-reference.html \\
      https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/permissions-reference
    python3 scripts/build_entra_catalog.py /tmp/permissions-reference.html
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

DOCS_URL = (
    "https://learn.microsoft.com/en-us/entra/identity/"
    "role-based-access-control/permissions-reference"
)

# ``<h2>`` sections on the page that are not role definitions.
NON_ROLE_SECTIONS = {
    "ms--in-this-article": "page table of contents",
    "all-roles": "summary table of every role (each role also has its own section)",
    "deprecated-roles": "retired role names",
    "roles-not-shown-in-the-portal": "API name vs. admin-center name table",
    "next-steps": "links to other articles",
    "ms--feedback": "page rating widget",
    "ms--additional-resources-mobile-heading": "page chrome",
}

PRIVILEGED_ICON = "permissions-reference/privileged-label.png"
ICON_ALT = "Privileged label icon."
GUID = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")

# Category keywords, matched against the slugified role name (longest match wins).
CATEGORY_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("azure-information-protection", "Security"),
    ("information-protection", "Security"),
    ("attack-simulation", "Security"),
    ("attack-payload", "Security"),
    ("conditional-access", "Security"),
    ("privileged", "Security"),
    ("identity-governance", "Security"),
    ("permissions-management", "Security"),
    ("customer-lockbox", "Security"),
    ("global-secure-access", "Security"),
    ("security", "Security"),
    ("cloud-app-security", "Security"),
    ("application", "Application"),
    ("cloud-application", "Application"),
    ("app", "Application"),
    ("agent", "Identity"),
    ("authentication", "Identity"),
    ("attribute", "Identity"),
    ("external", "Identity"),
    ("guest", "Identity"),
    ("b2c", "Identity"),
    ("user", "Identity"),
    ("groups", "Identity"),
    ("directory", "Identity"),
    ("hybrid", "Identity"),
    ("lifecycle", "Identity"),
    ("domain", "Identity"),
    ("organizational", "Identity"),
    ("password", "Identity"),
    ("helpdesk", "Identity"),
    ("service-support", "Identity"),
    ("partner", "Identity"),
    ("tenant", "Identity"),
    ("kaizala", "Identity"),
    ("entra", "Identity"),
    ("role", "Identity"),
    ("billing", "Other"),
    ("resource-policy", "Other"),
    ("customer-delegated", "Other"),
    ("azure-devops", "Other"),
    ("license", "Compliance"),
    ("compliance", "Compliance"),
    ("purview", "Compliance"),
    ("backup", "Compliance"),
    ("usage-summary", "Compliance"),
    ("organizational-messages", "Compliance"),
    ("message-center", "Collaboration"),
    ("exchange", "Collaboration"),
    ("teams", "Collaboration"),
    ("skype", "Collaboration"),
    ("sharepoint", "Collaboration"),
    ("yammer", "Collaboration"),
    ("viva", "Collaboration"),
    ("knowledge", "Collaboration"),
    ("search", "Collaboration"),
    ("places", "Collaboration"),
    ("office", "Collaboration"),
    ("virtual-visits", "Collaboration"),
    ("microsoft-365", "Collaboration"),
    ("intune", "Devices"),
    ("cloud-device", "Devices"),
    ("windows", "Devices"),
    ("desktop", "Devices"),
    ("edge", "Devices"),
    ("iot", "Devices"),
    ("printer", "Devices"),
    ("network", "Devices"),
    ("hardware", "Devices"),
    ("fabric", "Data"),
    ("insights", "Data"),
    ("organizational-data-source", "Data"),
    ("microsoft-graph-data-connect", "Data"),
    ("dynamics", "Data"),
    ("power-platform", "Data"),
    ("ai", "Data"),
    ("global", "Identity"),
)

ADMIN_KEYWORDS = (
    "administrator",
    "admin",
    "author",
    "writer",
    "creator",
    "owner",
    "approver",
    "manager",
    "responder",
    "specialist",
)

READER_SUFFIXES = ("reader", "readers")

# The one role that owns the whole tenant (same tier as Slack Primary Owner or GitHub org owner).
OWNER_ROLES = frozenset({"global-administrator"})

# Roles with no sensitive ``microsoft.directory`` action that still grant broad access. Each
# carries the vendor sentence that justifies the flag (brief: curated set, <= 10 roles, listed
# in docs/decisions.md). The build script re-applies them on every regeneration.
CURATED_PRIVILEGED: dict[str, str] = {
    "Exchange Administrator": (
        "Users with this role have global permissions within Microsoft Exchange Online, when "
        "the service is present."
    ),
    "SharePoint Administrator": (
        "Users with this role have global permissions within Microsoft SharePoint Online, when "
        "the service is present, as well as the ability to create and manage all Microsoft 365 "
        "groups, manage support tickets, and monitor service health."
    ),
    "Intune Administrator": (
        "Users with this role have global permissions within Microsoft Intune Online, when the "
        "service is present."
    ),
    "Teams Administrator": (
        "Users in this role can manage all aspects of the Microsoft Teams workload via the "
        "Microsoft Teams & Skype for Business admin center and the respective PowerShell modules."
    ),
    "Dynamics 365 Administrator": (
        "Assign the Dynamics 365 Administrator role to users who need to manage all aspects of "
        "Dynamics 365 services, including configuration, user management, and support tickets."
    ),
    "Power Platform Administrator": (
        "Users in this role can create and manage all aspects of environments, Power Apps, Flows, "
        "Data Loss Prevention policies."
    ),
    "Windows 365 Administrator": (
        "Users with this role have global permissions on Windows 365 resources, when the service "
        "is present."
    ),
    "Domain Name Administrator": (
        "Users with this role can manage (read, add, verify, update, and delete) domain names."
    ),
}


class _Blocks(HTMLParser):
    """Collect paragraph/list-item blocks from a role section's prose."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.privileged_marked = False
        self._kind: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "img":
            if PRIVILEGED_ICON in (attributes.get("src") or ""):
                self.privileged_marked = True
            return
        if self._kind is None and tag in {"p", "li"}:
            self._kind = tag
            self._buf = []
        elif tag == "br" and self._kind is not None:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._kind is not None and tag == self._kind:
            text = _collapse("".join(self._buf))
            if text and text != ICON_ALT:
                self.blocks.append(text)
            self._kind = None
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._kind is not None:
            self._buf.append(data)


class _Tables(HTMLParser):
    """Collect every table in a section as a list of rows of cell strings."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(_collapse("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


class _AllRoles(HTMLParser):
    """Read the ``All roles`` table: section anchor → template id, name and short description."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.template_ids: dict[str, str] = {}
        self.names: dict[str, str] = {}
        self.descriptions: dict[str, str] = {}
        self._anchor: str | None = None
        self._cells: list[str] = []
        self._cell: list[str] | None = None
        self._in_row = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "tr":
            self._in_row = True
            self._cells = []
            self._anchor = None
        elif tag == "a" and self._in_row and (attributes.get("href") or "").startswith("#"):
            self._anchor = (attributes.get("href") or "")[1:]
        elif tag in {"td", "th"} and self._in_row:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None:
            self._cells.append(_collapse("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._in_row:
            if self._anchor and len(self._cells) >= 3 and GUID.match(self._cells[2]):
                self.template_ids[self._anchor] = self._cells[2]
                self.descriptions[self._anchor] = self._cells[1]
                name = _collapse(re.sub(r"<[^>]+>", "", self._cells[0]))
                if name:
                    self.names[self._anchor] = name
            self._in_row = False

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _collapse(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "role"


def _split_sections(html: str) -> list[tuple[str, str, str]]:
    """Return ``(anchor, heading, section_html)`` for every ``<h2 id=...>``."""
    matches = list(re.finditer(r"<h2[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</h2>", html, re.S))
    out: list[tuple[str, str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(html)
        heading = _collapse(re.sub(r"<[^>]+>", "", match.group(2)))
        out.append((match.group(1), heading, html[match.end() : end]))
    return out


def _split_subsections(html: str, tag: str = "h3") -> list[tuple[str, str, str]]:
    """Return ``(anchor, heading, section_html)`` for every ``<h3 id=...>``."""
    pattern = rf"<{tag}[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</{tag}>"
    matches = list(re.finditer(pattern, html, re.S))
    out: list[tuple[str, str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(html)
        heading = _collapse(re.sub(r"<[^>]+>", "", match.group(2)))
        out.append((match.group(1), heading, html[match.end() : end]))
    return out


def _category(name: str) -> str:
    slug = _slugify(name)
    for keyword, category in sorted(CATEGORY_KEYWORDS, key=lambda item: len(item[0]), reverse=True):
        if slug == keyword or keyword in slug:
            return category
    return "Other"


def _tier(name: str) -> str:
    slug = _slugify(name)
    if slug in OWNER_ROLES:
        return "owner"
    if slug.endswith(READER_SUFFIXES):
        return "other"
    if any(keyword in slug for keyword in ADMIN_KEYWORDS):
        return "admin"
    return "other"


def _actions(tables: list[list[list[str]]]) -> list[str]:
    """First column of every ``Actions`` table, in page order, without duplicates."""
    actions: list[str] = []
    for table in tables:
        if not table:
            continue
        header = [cell.lower() for cell in table[0]]
        if not header or "action" not in header[0]:
            continue
        for row in table[1:]:
            if not row:
                continue
            action = row[0].strip()
            if action and action not in actions:
                actions.append(action)
    return actions


def _curated(name: str, description: str) -> tuple[bool | None, str | None, str | None]:
    """Curated flag for a role, or ``(None, None, None)`` when the loader computes it.

    The rationale must be a verbatim sentence of the vendor description; if Microsoft
    rewords the page the build fails loudly instead of shipping an invented quote.
    """
    rationale = CURATED_PRIVILEGED.get(name)
    if rationale is None:
        return None, None, None
    if rationale not in description:
        raise SystemExit(
            f"curated rationale for {name!r} is no longer a verbatim sentence of its "
            "description; update CURATED_PRIVILEGED in scripts/build_entra_catalog.py"
        )
    return True, "curated", rationale


def parse_page(html: str) -> tuple[str, list[dict], dict]:
    """Return ``(reviewed_at, roles, counts)`` parsed from the saved page."""
    date = re.search(r'<meta name="ms.date" content="(\d{4}-\d{2}-\d{2})', html)
    reviewed_at = date.group(1) if date else "1970-01-01"
    all_roles = _AllRoles()
    start = html.find('id="all-roles"')
    if start >= 0:
        all_roles.feed(html[start:])
    roles: list[dict] = []
    excluded: dict[str, int] = {}
    marked = 0
    sections = _split_sections(html)
    # The hidden-role table lists roles that only exist in Graph/PowerShell; three of them have
    # their own <h3> section with a template id and actions. They are real role definitions,
    # so they ship too, under the same anchor their source link uses.
    hidden_anchor = next(
        (anchor for anchor, _, _ in sections if anchor == "roles-not-shown-in-the-portal"),
        None,
    )
    if hidden_anchor:
        excluded["roles-not-shown-in-the-portal (table)"] = 1
        hidden_body = next(body for anchor, _, body in sections if anchor == hidden_anchor)
        sections = [item for item in sections if item[0] != hidden_anchor] + _split_subsections(
            hidden_body
        )
    section_anchors: set[str] = set()
    for anchor, heading, body in sections:
        if anchor in NON_ROLE_SECTIONS:
            excluded[NON_ROLE_SECTIONS[anchor]] = excluded.get(NON_ROLE_SECTIONS[anchor], 0) + 1
            continue
        section_anchors.add(anchor)
        prose_end = body.find("<table")
        prose_html = body if prose_end < 0 else body[:prose_end]
        blocks = _Blocks()
        blocks.feed(prose_html)
        tables = _Tables()
        tables.feed(body)
        template_id = all_roles.template_ids.get(anchor)
        # The summary table at the top carries the name and one-line description of every
        # role, so a role whose own section only holds a permissions table still ships with
        # the vendor's own words instead of being dropped.
        description = "\n\n".join(blocks.blocks).strip() or all_roles.descriptions.get(anchor, "")
        if not description:
            excluded["sections without a description"] = (
                excluded.get("sections without a description", 0) + 1
            )
            continue
        name = heading or all_roles.names.get(anchor) or anchor.replace("-", " ").title()
        marked += 1 if blocks.privileged_marked else 0
        curated = _curated(name, description)
        roles.append(
            {
                "key": template_id or _slugify(name),
                "name": name,
                "description": description,
                "summary": None,
                "category": _category(name),
                "tier": _tier(name),
                "privileged": curated[0],
                "privileged_basis": curated[1],
                "privileged_detail": None,
                "rationale": curated[2],
                "is_default": False,
                "source_url": f"{DOCS_URL}#{anchor}",
                # ``vendor_marked_privileged`` records that Microsoft labels the role
                # "This is a privileged role" in prose. It is *not* the flag: the rule set in
                # sensitive-actions.json is authoritative (Global Reader is labelled privileged
                # by Microsoft but holds no sensitive directory action).
                "attributes": {
                    "role_template_id": template_id,
                    "vendor_marked_privileged": blocks.privileged_marked,
                },
                "actions": _actions(tables.tables),
            }
        )
    for anchor, template_id in all_roles.template_ids.items():
        if anchor in section_anchors:
            continue
        roles.append(
            {
                "key": template_id,
                "name": all_roles.names.get(anchor) or anchor.replace("-", " ").title(),
                "description": all_roles.descriptions.get(anchor, ""),
                "summary": None,
                "category": _category(all_roles.names.get(anchor, anchor)),
                "tier": _tier(all_roles.names.get(anchor, anchor)),
                "privileged": None,
                "privileged_basis": None,
                "privileged_detail": None,
                "rationale": None,
                "is_default": False,
                "source_url": f"{DOCS_URL}#{anchor}",
                "attributes": {
                    "role_template_id": template_id,
                    "vendor_marked_privileged": False,
                },
                "actions": [],
            }
        )
    counts = {
        "sections": len(sections),
        "vendor_marked": marked,
        "curated": sum(1 for role in roles if role["privileged_basis"] == "curated"),
        "with_template_id": sum(1 for role in roles if role["attributes"]["role_template_id"]),
        "excluded": excluded,
    }
    return reviewed_at, roles, counts


def build(html: str) -> tuple[dict, dict]:
    """Build the vendor document (and parse counts) from page HTML."""
    reviewed_at, roles, counts = parse_page(html)
    document = {
        "schema_version": 1,
        "code": "microsoft-entra-id",
        "vendor": "Microsoft",
        "product": "Entra ID",
        "docs_url": DOCS_URL,
        "description_license": "cc-by-4.0",
        "license_note": (
            "Role names, descriptions and permission actions are reproduced verbatim from "
            f"Microsoft Learn, 'Microsoft Entra built-in roles' (ms.date {reviewed_at}). The "
            "page's source repository MicrosoftDocs/entra-docs is MIT licensed and Microsoft "
            "Learn documentation is published under CC BY 4.0; attribution is given here and "
            "per role through source_url."
        ),
        "reviewed_at": reviewed_at,
        "roles": roles,
    }
    return document, counts


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    source = Path(argv[1])
    if not source.is_file():
        print(f"not a file: {source}", file=sys.stderr)
        return 2
    document, counts = build(source.read_text(encoding="utf-8"))
    target = (
        Path(__file__).resolve().parent.parent
        / "backend"
        / "app"
        / "data"
        / "role_catalog"
        / "microsoft-entra-id.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {target}")
    print(f"  roles: {len(document['roles'])}")
    print(f"  with role_template_id: {counts['with_template_id']}")
    print(f"  vendor-marked privileged: {counts['vendor_marked']}")
    print(f"  curated privileged: {counts['curated']}")
    print(f"  excluded sections: {counts['excluded']}")
    print(f"  reviewed_at: {document['reviewed_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
