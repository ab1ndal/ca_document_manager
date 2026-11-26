"""Lookups: ACC user id -> name, location id -> path name (pure helpers + the API payload).

Sources (read-only for a plain project member; the ACC admin users API and RFI `attributes`
return 403 and are never called):
- people: RFI attachment folders (`createUserId/Name`, `lastModifiedUserId/Name`) give exact
  id -> name pairs; the v1 hard-coded map seeds the ones known before (lowest rank).
- locations: the project's default locations tree, flattened to "Level 1 › Area A" paths.
Response-text "Name (Company):" prefixes are unreliable and deliberately not used.
"""
from __future__ import annotations

PATH_SEPARATOR = " › "

# The v1 hard-coded USER_MAP (frontend MainPage.jsx), stored once with source "seed".
SEED_VERSION = 1
SEED_PEOPLE: dict[str, str] = {
    "SZ9TN643R2CC": "NYA Team",
    "P39CRYCKS2TG": "Lisa Mosconi (Side Plate)",
    "PE72SPAEJZXFD3Y4": "Jennifer Hernandez (Graywolf Construction)",
    "AAG2AFWZRCRTKCZB": "Vanessa Duran (HBW)",
    "D8724UHAJKJGEA8F": "Eddie Yu (HBW)",
    "4KTQNYETFNLU": "Mario Ulloa (Schuff Steel)",
    "6MM25VMBPCSXXKJF": "Brandon Marble",
    "FQ7GLS46P9FP": "Daniel Avendano",
    "AXN2J883RVJNJG7Q": "Marvin Garliepp",
    "9LV9RKMPLA27": "Sarah Wayland (HBW)",
    "ZEFRLJTNSD4U": "Nahush Montadka",
    "WSF2QNFAP6BDM75Y": "Tommy Thompson",
}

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


def crawl_signature(row: dict) -> str | None:
    """Signature of an RFI's attachment state, or None when there is nothing to crawl.
    A folder is re-read only when this changes (attachmentsCount or updatedAt)."""
    try:
        count = int(row.get("attachmentsCount") or 0)
    except (TypeError, ValueError):
        count = 0
    if count <= 0 or not row.get("virtualFolderUrn"):
        return None
    return f"{count}|{row.get('updatedAt') or ''}"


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


def build_lookups(store, project_id: str) -> dict:
    """`GET /api/lookups` payload; database and the bundled field list only (never ACC).
    Stored names win; seed names fill ids not stored yet (before the first sync). Attribute
    names and option labels learned from an ACC export fill gaps in the field list.
    `companies` (user id -> company) is kept for later use; the UI does not show it yet."""
    from backend.fields import attribute_labels, option_labels

    people = {**SEED_PEOPLE, **store.get_people(project_id)}
    learned = store.get_attribute_labels(project_id)
    return {
        "people": people,
        "locations": store.get_locations(project_id),
        "options": option_labels(learned),
        "attributes": attribute_labels(learned),
        "companies": store.get_companies(project_id),
    }
