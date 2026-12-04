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
