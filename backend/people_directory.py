"""People directory rules (pure, no I/O).

A project's directory lists three kinds of people:
- `staff`: an NYA person from the firm list assigned to the project (`firm_people`; their name and
  firm initials live on the firm list, a project may hold a project-only initials override);
- `outside_person`: someone outside NYA, kept on the project only;
- `company`: an outside company, whose label is its name.

Statuses, one word each, in precedence order: `former` (left NYA) > `firm_inactive` (inactive at
NYA) > `inactive` (inactive on this project) > `active`. Outside people and companies have no firm
status, so only `inactive` / `active` apply to them.

Initials are stored uppercase. Staff and outside people use `initials.check_initials` (1-4 letters
typed); a company may type up to COMPANY_MAX_INITIALS letters, and a company whose label is one
token of 1-8 letters uses the label itself ("HDR", "SCHUFF"). Reservations are forever, so a value
in a person's `initialsHistory` still names that person when matching text.

Nothing here shows an email, a UPN or an id: labels use names and initials only.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

from backend import initials as ini
from backend.store import check_email

KINDS = ("staff", "outside_person", "company")
STATUSES = ("active", "inactive", "firm_inactive", "former")
INPUT_KINDS = ("outside_person", "company")  # staff are assigned from the firm list

MAX_NAME = 200  # same as store.MAX_MEMBER_NAME_LENGTH
MAX_COMPANY = 120
MAX_PEOPLE_PER_PROJECT = 2000
COMPANY_MAX_INITIALS = 8
MAX_PERSONS_PER_VALUE = 8  # the INC 3 log's longest team is 4 ("CB, YH, HDR, SCHUFF")

UNNAMED_STAFF_LABEL = "Invited member"
UNNAMED_LABEL = "Unnamed person"

_COMPANY_INITIALS_RE = re.compile(r"^[A-Z]{1,%d}$" % COMPANY_MAX_INITIALS)
_STATUS_ORDER = {s: i for i, s in enumerate(STATUSES)}
_KIND_ORDER = {k: i for i, k in enumerate(KINDS)}
_SUFFIX = {"active": "", "inactive": " (inactive)", "firm_inactive": " (inactive)",
           "former": " (left NYA)"}
# One cell -> parts: " w/ " before "/", " and " only between spaces, ". " and a "." between letters
# ("YH. AM", "YH.AM"); the whole cell is always tried first, so "J. Smith" or "Smith & Jones" match
# whole when the directory names them so.
_CELL_SPLIT = re.compile(r"\s+w/\s*|\s+and\s+|\s*[,;/+&]\s*|\.\s+|(?<=[A-Za-z])\.(?=[A-Za-z])",
                         re.IGNORECASE)
_EDGE_PUNCT = " \t\r\n.,;/+&"


class PersonInputError(ValueError):
    """A refused person input; `code` is the API error code (worded by the frontend)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- folding -------------------------------------------------------------------------------------

def _fold(text) -> str:
    """Casefolded, accents removed, whitespace collapsed."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def fold(text) -> str:
    """Search folding (casefold, accents removed, whitespace collapsed), for route filters."""
    return _fold(text)


def _fold_initials(text) -> str:
    return "".join(str(text or "").strip(_EDGE_PUNCT).split()).upper()


def _clean(text) -> str:
    return str(text or "").strip()


def _get(d: dict, *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if v:
            return str(v).strip()
    return ""


# --- input ---------------------------------------------------------------------------------------

def check_company_initials(value) -> str:
    """Company initials a person typed: trimmed, uppercased, 1-8 letters A-Z, else ValueError."""
    text = str(value or "").strip().upper()
    if not _COMPANY_INITIALS_RE.match(text):
        raise ValueError(f"initials must be 1 to {COMPANY_MAX_INITIALS} letters A-Z")
    return text


def _check_typed_initials(kind: str, value) -> str:
    try:
        return check_company_initials(value) if kind == "company" else ini.check_initials(value)
    except ValueError:
        raise PersonInputError("bad_initials") from None


def check_typed_initials(kind: str, value) -> str:
    """Typed initials of a `kind` (company 1-8 letters, others 1-4); `bad_initials` else."""
    return _check_typed_initials(kind, value)


def find_duplicate(people: Iterable[dict], name, company) -> dict | None:
    """The listed person (any kind, any status) with the same folded name and company as a new
    outside person / company, or None (adding them needs a confirmation)."""
    key = (_fold(name), _fold(company))
    return next((p for p in people if (_fold(_name(p)), _fold(p.get("company"))) == key), None)


def check_person_input(kind: str, *, name, company=None, email=None, initials=None) -> dict:
    """The cleaned fields of an outside person or company a PM adds; PersonInputError otherwise.
    Staff are refused (`kind_not_allowed`): they are assigned from the firm list. A company's
    label is its name; it has no company or email (`field_not_allowed`). `initials` None / "" =
    derive later (`pick_initials`)."""
    if kind not in INPUT_KINDS:
        raise PersonInputError("kind_not_allowed")
    clean_name = _clean(name)
    if not clean_name:
        raise PersonInputError("name_required")
    if len(clean_name) > MAX_NAME:
        raise PersonInputError("name_too_long")
    clean_company = _clean(company) or None
    clean_email = _clean(email) or None
    if kind == "company" and (clean_company or clean_email):
        raise PersonInputError("field_not_allowed")
    if clean_company and len(clean_company) > MAX_COMPANY:
        raise PersonInputError("company_too_long")
    if clean_email:
        try:
            clean_email = check_email(clean_email)
        except ValueError:
            raise PersonInputError("bad_email") from None
    typed = _clean(initials)
    return {"kind": kind, "name": clean_name, "company": clean_company, "email": clean_email,
            "initials": _check_typed_initials(kind, typed) if typed else None}


# --- initials ------------------------------------------------------------------------------------

def _company_label_initials(name) -> str:
    """A company label of one token of 1-8 letters after folding ("AECOM-SF" -> "AECOMSF"), else ""."""
    text = _clean(name)
    if not text or len(text.split()) != 1:
        return ""
    letters = "".join(ini.name_parts(text))
    return letters if 1 <= len(letters) <= COMPANY_MAX_INITIALS else ""


def default_person_initials(kind: str, name) -> str:
    """"HDR" -> "HDR", "SCHUFF" -> "SCHUFF" (companies); otherwise the name rule ("Side Plate" ->
    "SP", "Eleanor Siow" -> "ES"); "" when the name has no letters."""
    if kind == "company":
        label = _company_label_initials(name)
        if label:
            return label
    return ini.default_initials(name)


def _taken_set(taken: Iterable[str | None]) -> set[str]:
    return {str(t).upper() for t in taken if t}


def pick_initials(kind: str, name, taken: Iterable[str | None], typed: str | None) -> str:
    """The initials a new outside person / company gets. Typed -> validated, refused when `taken`
    holds them (`initials_taken`); else the company's one-token label when free, else
    `unique_initials` of the name over `taken`; nothing derivable -> `initials_required`."""
    used = _taken_set(taken)
    if _clean(typed):
        value = _check_typed_initials(kind, typed)
        if value in used:
            raise PersonInputError("initials_taken")
        return value
    if kind == "company":
        label = _company_label_initials(name)
        if label and label not in used:
            return label
    value = ini.unique_initials(name, used)
    if not value:
        raise PersonInputError("initials_required")
    return value


def _firm_initials_name(given, surname, display) -> str:
    given, surname = _clean(given), _clean(surname)
    if given and surname:
        return f"{given} {surname}"
    return _clean(display) or " ".join(p for p in (given, surname) if p)


def default_firm_initials(given, surname, display) -> str:
    """From given name + surname when both exist ("Siow, Eleanor" with given Eleanor / surname Siow
    -> "ES"), else from the display name."""
    return ini.default_initials(_firm_initials_name(given, surname, display))


def pick_firm_initials(given, surname, display, taken: Iterable[str | None],
                       typed: str | None) -> str:
    """A firm person's initials (1-4). Typed -> `check_initials`, `initials_taken` when in `taken`;
    else `unique_initials` of the name `default_firm_initials` uses; none -> `initials_required`."""
    used = _taken_set(taken)
    if _clean(typed):
        value = _check_typed_initials("staff", typed)
        if value in used:
            raise PersonInputError("initials_taken")
        return value
    value = ini.unique_initials(_firm_initials_name(given, surname, display), used)
    if not value:
        raise PersonInputError("initials_required")
    return value


# --- names, statuses, labels ---------------------------------------------------------------------

def firm_name(f: dict) -> str:
    """The shown name of a firm person: the name override, else the Entra display name, else
    "given surname"; never the email or UPN; "" when none (callers word it "Name not set")."""
    name = _get(f, "nameOverride", "name_override") or _get(f, "displayName", "display_name")
    if name:
        return name
    given, surname = _get(f, "givenName", "given_name"), _get(f, "surname")
    return " ".join(p for p in (given, surname) if p)


def status_of(inactive_at, firm_status) -> str:
    """`former` (firm left) > `firm_inactive` (firm inactive) > `inactive` (project) > `active`."""
    if firm_status == "left":
        return "former"
    if firm_status == "inactive":
        return "firm_inactive"
    if inactive_at:
        return "inactive"
    return "active"


def display_suffix(status: str) -> str:
    """"", " (inactive)" (project or firm inactive), " (left NYA)"."""
    return _SUFFIX.get(status, "")


def _name(p: dict) -> str:
    name = _clean(p.get("name"))
    if not name and p.get("kind") == "staff":
        name = firm_name(p)
    return name


def person_label(p: dict) -> str:
    """"Eleanor Siow (ES)"; a company whose label equals its initials -> "HDR"; a staff person with
    no name -> "Invited member". Never an email, UPN or id."""
    name = _name(p)
    initials = _clean(p.get("initials")).upper()
    if not name:
        return UNNAMED_STAFF_LABEL if p.get("kind") == "staff" else UNNAMED_LABEL
    if not initials or (p.get("kind") == "company" and _fold_initials(name) == initials):
        return name
    return f"{name} ({initials})"


def search_key(p: dict) -> str:
    """Casefolded, accent-folded name + initials + company (mirrored by lib/people.js searchKey)."""
    return " ".join(x for x in (_fold(_name(p)), _fold(p.get("initials")), _fold(p.get("company")))
                    if x)


def sort_key(p: dict) -> tuple:
    """Active first (then inactive, inactive at NYA, left NYA), then staff / outside / company,
    then name (casefolded)."""
    return (_STATUS_ORDER.get(p.get("status") or "active", len(STATUSES)),
            _KIND_ORDER.get(p.get("kind"), len(KINDS)), _fold(_name(p)), str(p.get("id") or ""))


def assignable(p: dict, *, allow_inactive: bool) -> str | None:
    """None when `p` may be added to a Person value, else the refusal code. A person without a name
    is never assignable; inactive / inactive at NYA / left NYA only with `allow_inactive` (a
    manage_members user who asked, audited by the caller)."""
    if not _name(p):
        return "person_unnamed"
    status = p.get("status") or "active"
    if status == "active" or allow_inactive:
        return None
    return "person_former" if status == "former" else "person_inactive"


# --- matching text to people ---------------------------------------------------------------------

def _initials_of(p: dict) -> set[str]:
    values = {_fold_initials(p.get("initials"))}
    values.update(_fold_initials(v) for v in p.get("initialsHistory") or ())
    values.discard("")
    return values


def match_person_text(people: list[dict], text) -> tuple[str | None, str]:
    """One part ("ES", "es ", "Eleanor Siow") -> `(id, "initials" | "name")`, else
    `(None, "unmatched" | "ambiguous" | "empty")`. Initials first (current or any reserved value),
    then the folded full name; two candidates are ambiguous (never a guess). Status is ignored."""
    as_initials = _fold_initials(text)
    if not as_initials:
        return None, "empty"
    hits = [p for p in people if as_initials in _initials_of(p)]
    if len(hits) == 1:
        return str(hits[0]["id"]), "initials"
    if len(hits) > 1:
        return None, "ambiguous"
    as_name = _fold(str(text or "").strip(_EDGE_PUNCT))
    hits = [p for p in people if as_name and _fold(_name(p)) == as_name]
    if len(hits) == 1:
        return str(hits[0]["id"]), "name"
    return (None, "ambiguous") if hits else (None, "unmatched")


@dataclass(frozen=True)
class CellMatch:
    ids: list[str] | None  # in cell order, duplicates dropped, first = lead; None unless matched
    result: str  # matched | unmatched | ambiguous | too_many | empty
    parts: list[tuple[str, str]] = field(default_factory=list)  # each part and its own result


def match_person_cell(people: list[dict], text) -> CellMatch:
    """A whole typed / imported cell -> an ordered team. The whole cell is tried as one part first;
    otherwise it is split (`,` `;` `/` `+` `&` ` w/ ` ` and ` `. ` and a `.` between letters) and
    every part must resolve, else the whole cell is unmatched / ambiguous (never a partial team)."""
    raw = str(text or "").strip()
    if not raw.strip(_EDGE_PUNCT):
        return CellMatch(None, "empty")
    whole_id, whole_how = match_person_text(people, raw)
    if whole_id is not None:
        return CellMatch([whole_id], "matched", [(raw, whole_how)])
    parts = [s.strip(_EDGE_PUNCT) for s in _CELL_SPLIT.split(raw)]
    parts = [s for s in parts if s]
    if len(parts) > MAX_PERSONS_PER_VALUE:
        return CellMatch(None, "too_many", [(s, "") for s in parts])
    if len(parts) <= 1:
        return CellMatch(None, whole_how, [(raw, whole_how)])
    results = [(s, *match_person_text(people, s)) for s in parts]
    reported = [(s, how) for s, _, how in results]
    hows = {how for _, _, how in results}
    if "unmatched" in hows:
        return CellMatch(None, "unmatched", reported)
    if "ambiguous" in hows:
        return CellMatch(None, "ambiguous", reported)
    ids: list[str] = []
    for _, pid, _ in results:
        if pid not in ids:
            ids.append(pid)
    return CellMatch(ids, "matched", reported)
