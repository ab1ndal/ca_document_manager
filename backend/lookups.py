"""Lookups: ACC user id -> name, location id -> path name (pure helpers + the API payload).

Sources (read-only for a plain project member; the ACC admin users API and RFI `attributes`
return 403 and are never called):
- people: RFI attachment folders (`createUserId/Name`, `lastModifiedUserId/Name`) give exact
  id -> name pairs; names known before (v1) are stored per project as "seed" rows (lowest rank)
  when an existing project is registered. No names live in code.
- locations: the project's default locations tree, flattened to "Level 1 › Area A" paths.
Response-text "Name (Company):" prefixes are unreliable and deliberately not used.
"""
from __future__ import annotations

import hashlib
import json

PATH_SEPARATOR = " › "

_USER_PAIRS = (("createUserId", "createUserName"), ("lastModifiedUserId", "lastModifiedUserName"))


def people_from_items(items) -> dict[str, str]:
    """id -> name from Data Management folder items. Blank names, or a "name" equal to the id,
    are skipped."""
    out: dict[str, str] = {}
    for item in items or []:
        attrs = item.get("attributes") if isinstance(item, dict) else None
        if not isinstance(attrs, dict):
            continue
        for id_key, name_key in _USER_PAIRS:
            uid = str(attrs.get(id_key) or "").strip()
            name = str(attrs.get(name_key) or "").strip()
            if uid and name and name != uid:
                out[uid] = name
    return out


def item_names(items) -> list[str]:
    """Display names of the files in a Data Management folder listing (sub-folders skipped)."""
    out: list[str] = []
    for item in items or []:
        if not isinstance(item, dict) or str(item.get("type") or "") == "folders":
            continue
        attrs = item.get("attributes")
        name = str(attrs.get("displayName") or "").strip() if isinstance(attrs, dict) else ""
        if name:
            out.append(name)
    return out


# Bumped when what a crawl stores changes, so every stored row is read again once
# ("v2": attachment records with the real file names; folders read regardless of the count).
CRAWL_SIGNATURE_VERSION = "v2"


def crawl_signature(row: dict) -> str | None:
    """Signature of an RFI's attachment state, or None when it has no attachment folder.
    Every RFI with a folder is crawled: ACC's `attachmentsCount` leaves out files attached to
    responses. The folder is re-read when this changes: the count, updatedAt, or the
    responses (id + created/updated time). Only rows a run sees are compared: an incremental
    sees rows whose updatedAt moved, so a response change that leaves updatedAt alone is
    picked up by the next full sync (all rows), not by incrementals."""
    if not row.get("virtualFolderUrn"):
        return None
    try:
        count = int(row.get("attachmentsCount") or 0)
    except (TypeError, ValueError):
        count = 0
    responses = sorted(
        (str(r.get("id") or ""), str(r.get("createdAt") or ""), str(r.get("updatedAt") or ""))
        for r in row.get("responses") or [] if isinstance(r, dict))
    digest = hashlib.sha1(json.dumps(responses).encode("utf-8")).hexdigest()[:12]
    return f"{CRAWL_SIGNATURE_VERSION}|{count}|{row.get('updatedAt') or ''}|{digest}"


def location_paths(nodes) -> dict[str, str]:
    """id -> "Level 1 › Area A". The root's name (e.g. "Project") is left out of its
    descendants' paths; the root itself maps to its own name. Missing parents end a path;
    cycles terminate. Nodes without a name are skipped."""
    by_id = {n.get("id"): n for n in nodes or [] if isinstance(n, dict) and n.get("id")}

    def is_root(node) -> bool:
        return not node.get("parentId") or str(node.get("type") or "").lower() == "root"

    out: dict[str, str] = {}
    for nid, node in by_id.items():
        name = str(node.get("name") or "").strip()
        if not name:
            continue
        if is_root(node):
            out[nid] = name
            continue
        parts, seen, cur = [], set(), node
        while cur is not None and cur.get("id") not in seen and not is_root(cur):
            seen.add(cur.get("id"))
            part = str(cur.get("name") or "").strip()
            if part:
                parts.append(part)
            cur = by_id.get(cur.get("parentId"))
        out[nid] = PATH_SEPARATOR.join(reversed(parts))
    return out


def build_lookups(store, project_id: str, source: str | None = None) -> dict:
    """`GET /api/lookups` payload; database only (never ACC). People are the stored names only.
    Attribute names and option labels come from the project's field catalog
    (`backend.catalog.load_catalog`; `source` None = `FIELD_CATALOG_SOURCE`): named fields and
    options only, hidden ones included (hidden is display-only).
    `companies` (user id -> company) is kept for later use; the UI does not show it yet."""
    from backend.catalog import load_catalog

    people = store.get_people(project_id)
    catalog = load_catalog(store, project_id, source=source)
    return {
        "people": people,
        "locations": store.get_locations(project_id),
        "options": catalog.option_labels(),
        "attributes": catalog.attribute_names(),
        "companies": store.get_companies(project_id),
    }
