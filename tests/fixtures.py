"""Real-world RFI shapes (exact strings from the UCSF ACC project) and a factory for synthetic ones."""
from __future__ import annotations

import copy
import itertools
import uuid
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

PROJECT_ID = "proj-1"
NYA_USER_ID = "NYAUSER00001"  # synthetic stand-in for the connected NYA ACC user
# Fernet key for the Postgres test stores' token encryption (test-only; never a real key)
TEST_TOKEN_KEY = "F1_SH_HEL4TL01ZWsQ-elrwjvkElZn4NDhjrpxKHDo0="
OTHER_USER_ID = "OTHERUSER0001"

INCREMENT_ATTR = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
INCREMENT_OPTIONS = {
    1: "75373abc-2edc-41af-8b17-6ef43d7b369e",
    2: "09960468-ac96-44c6-9c2c-faf6d2667743",
    3: "33eff84b-60ec-4e1b-95a2-4082f0e602ad",
    4: "143268a8-1f76-46d1-b928-73384835027a",
    5: "e9ac5338-52a9-47f2-86ee-dae7ddaad8f6",
    6: "3fb844c0-d535-4885-a746-b76f666d6da4",
}
# UCSF's Increment option id -> name (as the retired fieldList.json named them)
INCREMENT_OPTIONS_MAP = {oid: f"INC {m}" for m, oid in INCREMENT_OPTIONS.items()}


def name_options_field(store, pid: str, key: str, name: str, options: dict[str, str]) -> None:
    """A custom options field seen by a sync (`record_discovered`) and named in the catalog
    with its options (import names), as a project's catalog holds it."""
    from backend.store import DiscoveredField
    store.record_discovered(pid, "rfi", {key: DiscoveredField({"options"}, set(options))},
                            BASE_TIME)
    store.set_catalog_names(pid, "rfi", "import", {key: name}, {key: dict(options)}, "test")


def seed_increment_catalog(store, pid: str = PROJECT_ID) -> None:
    """Name the Increment field and its options in the project's catalog (import names), seen
    as an options field (as a sync records it), like a project whose catalog knows them
    (`named_fields.increment_field` reads the catalog)."""
    from backend.store import DiscoveredField
    store.record_discovered(pid, "rfi", {INCREMENT_ATTR: DiscoveredField(
        {"options"}, set(INCREMENT_OPTIONS.values()))}, BASE_TIME)
    store.set_catalog_names(pid, "rfi", "import", {INCREMENT_ATTR: "Increment"},
                            {INCREMENT_ATTR: dict(INCREMENT_OPTIONS_MAP)}, "test")


TYPE_INC3 = "303cc6f7-56a5-46c1-91db-d953df76e982"
TYPE_INC2 = "8e8abf76-0000-4000-8000-000000000000"  # real suffix unknown; prefix matches ACC
TYPE_DEFAULT = "35ac6840-c878-460a-a78c-95d376c7673e"

RFI_TYPES = {
    TYPE_INC3: "INC 3 - Structural RFI",
    TYPE_INC2: "INC 2 - Structural RFI ",  # trailing space is real
    TYPE_DEFAULT: "Default RFI workflow",
}

BASE_TIME = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def increment_attr(increment) -> dict:
    """The Increment multi-select attribute as ACC stores it (option ids): an int = one value,
    a list/tuple = several (in that order), `None` = present but empty."""
    values = [] if not increment else (
        [increment] if isinstance(increment, int) else list(increment))
    return {"id": INCREMENT_ATTR, "values": [INCREMENT_OPTIONS[v] for v in values]}


def _real(ident: str, title: str, type_id: str, dropdown, question, n: int) -> dict:
    """dropdown: int = set, None = attribute present but empty, False = attribute absent."""
    custom = [] if dropdown is False else [increment_attr(dropdown)]
    ts = iso(BASE_TIME + timedelta(minutes=n))
    return {
        "id": str(uuid.UUID(int=0x5EED0000 + n)),
        "customIdentifier": ident,
        "title": title,
        "question": question,
        "status": "open",
        "rfiTypeId": type_id,
        "assignedTo": [{"id": NYA_USER_ID, "type": "user"}],
        "createdAt": ts,
        "updatedAt": ts,
        "dueDate": None,
        "responses": [],
        "customAttributes": custom,
        "draftResponses": [],
    }


RFI_05887 = _real("05887", "NC3 - ALL - MC13x31.8 Increase Due To Lack Of Availability",
                  TYPE_INC3, 3, None, 1)
RFI_05891 = _real("05891", "INC 3 - Seq 34 - North Penthouse EOS dimensions",
                  TYPE_INC3, None, None, 2)
RFI_05819 = _real("05819",
                  "WP 17-20 - Boundary Vertical Bars and #7 TOW Dowels Clarification",
                  TYPE_INC2, None, "Coordinate with INC3 slab edge.", 3)
RFI_00928 = _real("00928", "INC2 - ALL - Box Column Corner Welds and Inspection Requirements",
                  TYPE_INC3, False, None, 4)

REAL_RFIS = [RFI_05887, RFI_05891, RFI_05819, RFI_00928]


def real_rfis() -> list[dict]:
    return copy.deepcopy(REAL_RFIS)


_seq = itertools.count(1)


def make_rfi(**overrides) -> dict:
    """A full (detail-shaped) synthetic RFI. Each call gets a unique id, identifier and createdAt."""
    n = next(_seq)
    ts = iso(BASE_TIME + timedelta(days=1, seconds=n))
    rfi = {
        "id": str(uuid.uuid4()),
        "customIdentifier": f"9{n:04d}",
        "title": f"Synthetic RFI {n}",
        "question": "",
        "status": "open",
        "rfiTypeId": TYPE_DEFAULT,
        "assignedTo": [{"id": NYA_USER_ID, "type": "user"}],
        "createdAt": ts,
        "updatedAt": ts,
        "dueDate": None,
        "responses": [],
        "customAttributes": [increment_attr(None)],
        "draftResponses": [],
    }
    rfi.update(overrides)
    return rfi


_LOREM = ("Please confirm the embed plate size and weld at gridline {g}; the shop drawings show "
          "a conflict with the slab edge and the curtain wall anchor. Coordinate with INC3 "
          "deck layout and advise whether the detail on S-501 governs. ")


def make_real_size_rfi(**overrides) -> dict:
    """`make_rfi` with an ACC-sized payload (~6 KB of JSON: long question and answers,
    responses, co-reviewers, distribution list, location, a dozen custom attributes), for
    speed tests (repo rule 8)."""
    n = next(_seq)
    rfi = make_rfi(**{"question": (_LOREM * 4).format(g=n % 40),
                      "suggestedAnswer": (_LOREM * 2).format(g=n % 17),
                      "officialResponse": (_LOREM * 2).format(g=n % 23),
                      "coReviewers": [{"id": f"USER{n % 50:08d}", "type": "user"},
                                      {"id": OTHER_USER_ID, "type": "user"}],
                      "distributionList": [{"id": f"USER{(n + k) % 90:08d}", "type": "user"}
                                           for k in range(6)],
                      "location": {"id": f"loc-{n % 30}", "name": f"Level {n % 30}"},
                      "responses": [{"id": f"resp-{n}-{k}", "text": (_LOREM * 2).format(g=k),
                                     "createdBy": OTHER_USER_ID,
                                     "createdAt": iso(BASE_TIME + timedelta(hours=k)),
                                     "state": "answered"} for k in range(2)],
                      "customAttributes": [increment_attr(3)] + [
                          {"id": f"00000000-0000-4000-8000-{k:012d}",
                           "values": [f"value {n % 7} for attribute {k}"]}
                          for k in range(11)],
                      "attachmentsCount": n % 4, "commentsCount": n % 3,
                      "virtualFolderUrn": f"urn:adsk.wipprod:fs.folder:co.{n:08d}"})
    rfi.update(overrides)
    return rfi


# --------------------------------------------------------------------------- increment rule data
# The rule data of the retired legacy mode, kept for tests only (no production import): the `inc`
# 1-6 tag set, the narrow v1 scope and received rule, an `inc-N` view as `migrate-legacy` wrote
# it, and the RFI grid the increment preset was proven on (oracle values frozen in
# tests/data/legacy_oracle.json).

LEGACY_TAG_SET: dict = {
    "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
    "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}

INCS = range(1, 7)
EMPTY_FILTER = {"v": 1, "kind": "rfi", "root": {"all": []}}


def _cond(root: dict) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def legacy_scope() -> dict:
    """Open and assigned to the connected account (the v1 scope)."""
    from backend.store import OPEN_STATUSES
    return _cond({"all": [
        {"field": "status", "op": "in", "values": list(OPEN_STATUSES)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})


def legacy_received() -> dict:
    """First time the RFI was assigned to the connected account (`history.LEGACY_RECEIVED`)."""
    from backend.conditions import history
    return copy.deepcopy(history.LEGACY_RECEIVED)


def legacy_base_filter(n: int, increment_key: str | None = INCREMENT_ATTR) -> dict:
    """The increment preset on the `inc` 1-6 tag set (== the retired `legacy_base_filter`,
    pinned by tests/test_conditions_presets.py)."""
    from backend.conditions import presets
    return presets.increment_base_filter(n, increment_key, LEGACY_TAG_SET)


def legacy_view(n: int, query: str = "", catalog=None, *,
                increment_key: str | None = INCREMENT_ATTR, columns=None) -> dict:
    """View `inc-n` shaped as `migrate-legacy` wrote it: empty filter, the increment preset's
    base filter on the `inc` tag set, the default columns unless `columns` is given."""
    from backend.conditions import presets
    cols = columns if columns is not None else [dict(f) for f in presets.DEFAULT_FIELDS]
    return {"id": f"inc-{n}", "name": f"INC {n}", "visibility": "shared", "owner_key": None,
            "filter": copy.deepcopy(EMPTY_FILTER),
            "base_filter": presets.increment_base_filter(n, increment_key, LEGACY_TAG_SET),
            "query": query, "columns": presets.view_columns(cols, catalog), "position": n}


def seed_inc_views(store, project_id: str, by: str = "test@nya.com") -> None:
    """The project's INC 1-6 views as the retired `migrate-legacy` wrote them, with the `inc`
    tag set, the v1 scope and received rule (nothing written when views exist). The caller
    applies the rules (`conditions.project.apply_rules`) once its rows are stored."""
    if store.list_views(project_id, "rfi", None):
        return
    store.put_settings_doc(project_id, "tag_sets:rfi", [LEGACY_TAG_SET], 0, by)
    v = store.get_settings_doc(project_id, "scope")["version"]
    store.put_settings_doc(project_id, "scope", {"rfi": legacy_scope()}, v, by)
    store.put_settings_doc(project_id, "received:rfi", legacy_received(), 0, by)
    for n in INCS:
        store.create_view(project_id, "rfi", legacy_view(n), by)


# RFI types: the fixture types, one "INC m - ..." type per increment and names with no INC tag.
TYPE_BY_INC = {m: f"type-inc{m}" for m in INCS}
TYPE_PLAIN = "type-plain"
TYPE_MISSPELLED = "type-nc3"
GRID_RFI_TYPES = {**RFI_TYPES, **{tid: f"INC {m} - Structural RFI" for m, tid in TYPE_BY_INC.items()},
                  TYPE_PLAIN: "Galvanized zinc 3 coat", TYPE_MISSPELLED: "NC3 Coordination"}


def increment_catalog(types: dict | None = None):
    """A catalog with the Increment field and its six options named "INC 1".."INC 6"."""
    from backend.catalog import build_catalog
    return build_catalog("p1", "rfi", {
        "version": 1,
        "fields": [{"field_key": INCREMENT_ATTR, "origin": "custom",
                    "name_manual": "Increment", "value_kind": "options", "hidden": False}],
        "options": [{"field_key": INCREMENT_ATTR, "option_id": oid, "name_manual": f"INC {m}",
                     "hidden": False} for m, oid in INCREMENT_OPTIONS.items()],
    }, GRID_RFI_TYPES if types is None else types)


def increment_context():
    """A condition context with the increment catalog and the `inc` tag set."""
    from zoneinfo import ZoneInfo
    from backend.conditions import ConditionContext
    from backend.conditions.tags import TagSet
    return ConditionContext(catalog=increment_catalog(),
                            tag_sets={"inc": TagSet.from_json(LEGACY_TAG_SET)},
                            connection_user_id=NYA_USER_ID, people_names={},
                            now_pt=datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("America/Los_Angeles")))


def grid_rfi(type_id=None, dropdown=None, title="Boundary Vertical Bars", question=None) -> dict:
    data = {"title": title, "question": question, "status": "open",
            "assignedTo": [{"id": NYA_USER_ID, "type": "user"}],
            "customAttributes": [increment_attr(dropdown)]}
    if type_id is not None:
        data["rfiTypeId"] = type_id
    return data


GRID_TITLES = ["Boundary Vertical Bars",
               *(f"INC {m} - Seq 34 - North Penthouse" for m in INCS),
               *(f"NC{m} - ALL - MC13x31.8 Increase" for m in INCS),
               *(f"INC {a}/{b} - Shared Embed Plates" for a, b in itertools.combinations(INCS, 2))]
GRID_QUESTIONS = [None, *(f"Coordinate with INC{m} slab edge." for m in INCS)]
RANGE_TITLES = ["INC 2-4 - Shared plates", "INC 3-5 - Shared plates", "NC2-4 - Typo range",
                # written-out forms (user decision 2026-12-04)
                "INCs 3 and 4 - Plates", "Increments 3 & 4 - Plates", "INC 2 - INC 4 - Plates",
                "INC 3 thru 5 - Plates", "INC 1 - 3 - Plates",
                # dimensions, not ranges: {2} only (live titles of RFIs 00528, 00494.2)
                "INC2 - 4' Diameter Pile Rebar Coverage",
                "INC2 - 3' Diameter Pile Rebar Coverage",
                'INC 2 - 3/4" Plates', "INC 2 - 4 FT Wall"]

_T3 = TYPE_BY_INC[3]
# (data, {n: expected bucket}) with the Increment field; increments not listed are None.
NAMED_CASES = {
    "agreement via dropdown; question names another increment": (
        grid_rfi(None, 3, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include"}),
    "agreement via type; question names another increment": (
        grid_rfi(_T3, None, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include"}),
    "title and Increment name several; question names a third": (
        grid_rfi(None, 3, "INC 2/3 - Shared plates", "Also INC5."), {2: "review", 3: "include"}),
    "no field: title alone includes; question still reaches the review pile": (
        grid_rfi(None, None, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include", 4: "review"}),
    "misspelled title does not settle the question": (
        grid_rfi(None, 3, "NC3 - Seq 34", "See INC 4 slab."), {3: "include", 4: "review"}),
    "type disagrees with dropdown": (
        grid_rfi(_T3, 4, "Boundary Vertical Bars"), {3: "review", 4: "review"}),
    "type alone": (grid_rfi(_T3, None, "Boundary Vertical Bars"), {3: "include"}),
    "dropdown without a title tag": (grid_rfi(None, 3, "Boundary"), {3: "include"}),
    "title INC 3 is one of the field's values (05461)": (
        grid_rfi(None, [3, 4], "INC 3 - Seq 12 - Slab edge"), {3: "include", 4: "include"}),
    "title INC 3 is one of the field's values (05221)": (
        grid_rfi(_T3, [3, 5], "INC3-Level 2 embeds", "Coordinate with INC 6."),
        {3: "include", 5: "include"}),
    "title INC 3 is not in the field: a doubt": (
        grid_rfi(None, [4, 5], "INC 3 - Slab"), {3: "review", 4: "review", 5: "review"}),
    "title names one the field lacks": (
        grid_rfi(None, [2, 4], "INC 2/3 - Shared plates"),
        {2: "include", 3: "review", 4: "include"}),
    "dash range title meets the field": (
        grid_rfi(None, [3, 5], "INC 2-4 - Shared plates"),
        {2: "review", 3: "include", 4: "review", 5: "include"}),
    "question only": (grid_rfi(None, None, "Boundary", "INC 6 work"), {6: "review"}),
}
