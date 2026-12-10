"""Condition-builder API (piece 3): saved views, Try it, the editor schema, tag parsing and the
project's condition settings (scope, "Received by NYA" definition, tag sets).

All routes are under `/api/projects/{pid}` and checked server-side with `project_access`:

- Views: `view` to list / read rows and for one's own private views; shared views need
  `edit_rules` to create and to edit or delete one's own, `edit_settings` for any shared view, a
  base filter (review pile) and the order. Someone else's private view is 404 for everyone,
  Admins included. Every view and settings document carries a `version`; a stale write is 409
  with the current copy.
- Try it (`POST /conditions/try`) never writes and never calls ACC: it evaluates the condition
  in-process over stored rows (the live RFI list is cached per data version by the project's
  `ViewService`). Targets dispatch through `TRY_TARGETS` (piece 4 adds nothing of its own;
  `highlight` needs `edit_rules`).
- Settings PUTs need `edit_settings` and the project in `conditions` mode
  (`projects.conditions_mode`; never inferred from views existing). Each takes the project's
  sync lock (waiting up to `SETTINGS_LOCK_WAIT`; busy -> 409 `sync_running`, nothing written),
  then writes and applies the rules (`conditions.project.apply_rules`, DB only) in the request
  (R7); an apply error after the write -> 200 with `warning: rules_not_applied` and a follow-up
  sync.

Document kinds (`kind`, query or body, default `rfi`): an unknown kind -> 400 `bad_request`,
a kind the project has not switched on -> 404 `kind_not_enabled`. Views, Try it, the schema,
tag parsing and the scope / tag-set settings take any enabled kind; the received definition,
the starter and the increment-rules rebuild are RFI-only (another kind -> 404). Submittal
settings (`scope:submittal`, `tag_sets:submittal`, `nya_parties:submittal`) never touch the
`projects` row: they are saved under the SUBMITTAL sync lock (class 4, never the RFI one),
waiting up to `SUBMITTAL_SETTINGS_LOCK_WAIT`, then re-derive every stored submittal from stored
data in the same lock (`conditions.project.apply_rules(kind="submittal")`, never a source).
`GET /settings/nya-parties?kind=submittal` lists the picker options computed from stored
parties (names only; an opaque `ref` each); the PUT takes refs (`stale_options` 409 when the
options changed, 422 for a bad ref) and `/settings/nya-parties/preview` counts what a set
would mark / unmark without writing. `GET|PUT /settings/review-days?kind=rfi|submittal`
(`backend.review_time`: `{days, unit, saved}`; a save is 1..90 business days, PUT
`edit_settings`, 422 `bad_review_days`, audited `review_time_set`; defaults RFI 7 calendar
days, submittal 21 business days): the NYA review time the "NYA due (calculated)" date adds to
Received by NYA (computed on read: a plain config write, only that kind's view context
moves). A view's conditions must be of the view's kind (400
`condition_other_kind`); a submittal view's leaf must name a submittal field (400
`unknown_field`).

Error codes: 400 `bad_request` (malformed body), 403, 404, 409 (`stale_view`,
`stale_settings`, `sync_running`, `duplicate_name`, `tag_set_in_use`, `conditions_not_enabled`
and the decision codes `no_review_pile` / `review_rules_unusable`: state conflicts, not bad input),
422 (`invalid_condition` with plain-language `messages`, `invalid_name`,
`invalid_order`, `invalid_tag_set`, `too_many_tag_sets`, `too_many_private_views`). Texts
never contain ids; ids travel in JSON only.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response

from backend import item_kinds, nya_parties, submittal_parties, sync_core
from backend.access import allowed
from backend.acc.fields import STATUS_OPTIONS, VIEW_ONLY_KEYS
from backend.api_deps import (KindOff, ProjectCtx, iso, json_response, project_access,
                              public_error)
from backend.conditions import project as cproject
from backend.conditions.engine import Compiled, compile_base
from backend.conditions.engine import compile as compile_condition
from backend.conditions.fields import PT, RECEIVED_KEY
from backend.conditions.history import (check_received_definition, compile_received,
                                        received_at)
from backend.conditions.model import (ALL_IN_SCOPE, CONDITION_OTHER_KIND, CONDITION_VERSION,
                                      CONNECTION_PERSON, DUE_DATE_KEYS, HIGHLIGHT_KEYS,
                                      MAX_TAG_SETS, OPERATORS,
                                      PSEUDO_FIELDS, TOO_DEEP, UNKNOWN_FIELD, CompileError,
                                      ConditionContext, describe, kind_of, leaves, parse,
                                      pseudo_fields, too_deep, validate)
from backend.conditions.tags import TagSet, find
from backend.conditions import presets
from backend.conditions.presets import view_columns
from backend.errors import (DuplicateName, Forbidden, NotFound, StaleSettings, StaleView,
                            ViewHasInternalColumns, ViewIdUsed, ViewsExist)
from backend.catalog import load_catalog
from backend.named_fields import increment_field
from backend.rfi_rules import IGNORED_STATUSES, STATUS_GROUPS
from backend.store import (TOO_MANY_PRIVATE_VIEWS, check_catalog_name, plan_new_views,
                           view_columns_ok)
from backend.sync import waiting_sync_lock
from backend.views import (GENERATION_TTL_SECONDS, GENERATIONS, ViewService, _HealthCache,
                           _owner_key, forget_generation, forget_internal_stamp)

__all__ = ["TRY_TARGETS", "TryRequest", "add_condition_routes", "stored_view",
           "VIEW_DECISION_ERRORS"]

logger = logging.getLogger(__name__)

KIND = "rfi"
EMPTY_FILTER = {"v": CONDITION_VERSION, "kind": KIND, "root": {"all": []}}
MAX_EXAMPLES = 10
MAX_PARSE_TEXT = 5000
VISIBILITIES = ("private", "shared")
# ViewService.decide_view refusals -> 409 {"error": code} (state, not malformed input)
VIEW_DECISION_ERRORS = frozenset({"conditions_not_enabled", "no_review_pile",
                                  "review_rules_unusable"})
PRIVATE_NO_BASE = "Only shared views can have review rules"
# a view's NYA column keys refused by the store (`internal_columns.plan_view_columns`) -> 400
INTERNAL_VIEW_ERRORS = frozenset({"foreign_internal_column", "unknown_internal_column",
                                  "view_not_shared"})
ALL_RFIS = "All RFIs"
RECEIVED_NAME = "Received by NYA"
# settings route name -> (store document key, audit/sync behaviour handled below)
SETTINGS_ROUTES = {"scope": "scope", "received": "received:rfi", "tags": "tag_sets:rfi"}
_SLUG = re.compile(r"[^a-z0-9]+")
# a settings save waits this long for a running sync to release the project's sync lock
SETTINGS_LOCK_WAIT = 20.0
SETTINGS_LOCK_RETRY = 0.5
SETTINGS_LOCK_CHECKOUT = 1.0  # the lock's own connection; not available = busy
SUBMITTAL = item_kinds.SUBMITTAL
# settings routes another kind has (the received definition is RFI-only)
KIND_SETTINGS = ("scope", "tags")
# a submittal settings save waits this long for the submittal sync lock (the first detail
# crawl releases it between 25-item batches), then re-derives every stored submittal in the
# same request within REDERIVE_BUDGET_SECONDS; the client's deadline for these saves
# (`SUBMITTAL_SETTINGS_TIMEOUT_MS`, frontend lib/setup.js) is above the sum plus network
SUBMITTAL_SETTINGS_LOCK_WAIT = 60.0
SUBMITTAL_SETTINGS_LOCK_RETRY = 0.5
REDERIVE_BUDGET_SECONDS = 30.0
NYA_PARTIES_KEY = submittal_parties.CONFIG_KEY
# marked / unmarked count submittals; revisionsMarked / revisionsUnmarked the table's
# revision rows (what the NYA-parties confirm and saved texts name)
REDERIVE_KEYS = ("marked", "unmarked", "regrouped", "rescoped", "revisionRows",
                 "revisionsMarked", "revisionsUnmarked")


def _settings_sleep(seconds: float) -> None:
    """The submittal settings lock's wait (a seam for tests)."""
    time.sleep(seconds)


# ====================================================================== small helpers

def _json(body: Any, status: int = 200, headers: dict | None = None) -> JSONResponse:
    return json_response(body, status, headers)


def _err(code: str, status: int, **extra) -> JSONResponse:
    return _json({"error": code, **extra}, status)


def _bad(detail: str) -> JSONResponse:
    return _err("bad_request", 400, detail=detail)


def _invalid(messages) -> JSONResponse:
    return _err("invalid_condition", 422, messages=list(dict.fromkeys(messages)))


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _mode(store, pid: str, project: dict | None = None) -> str:
    """The project's raw `conditions_mode` column (never inferred from views existing; not the
    served mode, which is always `conditions`): a row still on a retired mode is refused for
    settings writes and the starter, and the view listing reports it. `project`: the row the
    request already read (`ProjectCtx.project`)."""
    if project is None:
        project = store.get_project(pid)
    return (project or {}).get("conditions_mode") or "legacy"


def _full(cond, kind: str = KIND):
    """A condition stored or sent as a bare root node -> the full `{v, kind, root}` form."""
    if isinstance(cond, dict) and ("root" in cond or "v" in cond or "kind" in cond):
        return cond
    return {"v": CONDITION_VERSION, "kind": kind, "root": cond}


def _empty_filter(kind: str) -> dict:
    return EMPTY_FILTER if kind == KIND else {"v": CONDITION_VERSION, "kind": kind,
                                              "root": {"all": []}}


def _kind_of_request(kind, project) -> str | JSONResponse:
    """The request's document kind: unknown -> 400 `bad_request`; not switched on for the
    project -> 404 `kind_not_enabled`."""
    if kind is None:
        kind = KIND  # RFIs, checked like any kind (404 while RFIs are off)
    if not isinstance(kind, str) or kind not in item_kinds.ALL_KINDS:
        return _bad("unknown item kind")
    if kind not in item_kinds.enabled_kinds(project or {}):
        return _err("kind_not_enabled", 404)
    return kind


def _cctx(ctx: ProjectCtx, store, kind: str) -> ConditionContext:
    """The kind's condition context (RFI: the views service's cached one)."""
    if kind == KIND:
        return ctx.runtime.views.condition_context()
    return cproject.context(store, ctx.pid, kind=kind)


def _me(ctx: ProjectCtx) -> str:
    return _owner_key(ctx.user)


def stored_view(store, pid: str, view_id: str, user, *,
                project: dict | None = None) -> dict | None:
    """The saved view `view_id` the user may see; None when no view has that id; NotFound
    when it is someone else's private view (indistinguishable from unknown); KindOff (a
    NotFound: 404 `kind_not_enabled`) for a view of a kind the project has switched off,
    RFIs included (never None: the by-name RFI routes must not take it). A view of another
    enabled kind is returned (`item_kind` says which). `project`: the row the request read
    (saves a read; None = read it here)."""
    view = store.get_view_def(pid, view_id) if view_id else None
    if view is None:
        return None
    if view["visibility"] != "shared" and view.get("owner_key") != _owner_key(user):
        raise NotFound()  # first: someone else's private view never says its kind
    if project is None:
        project = store.get_project(pid) or {}
    if view.get("item_kind", KIND) not in item_kinds.enabled_kinds(project):
        raise KindOff()
    return view


def saved_view_service(store, ctx: ProjectCtx, view_id: str):
    """The ViewService that serves the saved view `view_id`: the RFI one, unless the project
    has another kind switched on and the view is of that kind (one view-definition read only
    then; an RFI-only project reads nothing more than before). A view of a kind switched off
    (RFIs too) -> KindOff (404 `kind_not_enabled`); an unknown view goes to the RFI service
    (its own NotFound), or a plain NotFound (404 `not_found`) while RFIs are off: existence
    first, so an unknown id never answers `kind_not_enabled`."""
    if item_kinds.enabled_kinds(ctx.project or ctx.runtime.project) == (KIND,):
        return ctx.runtime.views
    saved = store.get_view_def(ctx.pid, view_id) if isinstance(view_id, str) and view_id         else None
    if saved is None:
        if KIND not in item_kinds.enabled_kinds(ctx.project or ctx.runtime.project):
            raise NotFound()
        return ctx.rfi_views()
    return ctx.kind_runtime(saved.get("item_kind", KIND)).views


def _visible_view(store, pid: str, view_id, user, *, project: dict | None = None) -> dict:
    view = (stored_view(store, pid, view_id, user, project=project)
            if isinstance(view_id, str) else None)
    if view is None:
        raise NotFound()
    return view


def _can_edit(view: dict, ctx: ProjectCtx) -> bool:
    """Private: the owner (the only one who can see it). Shared: `edit_settings`, or
    `edit_rules` for the view's own creator."""
    if view["visibility"] != "shared":
        return view.get("owner_key") == _me(ctx)
    if allowed(ctx.access, "edit_settings"):
        return True
    return allowed(ctx.access, "edit_rules") and bool(view.get("owner_key")) \
        and view.get("owner_key") == _me(ctx)


def _has_review(view: dict) -> bool:
    return presets.base_has_review(view.get("base_filter"))


def _summary(cond, cctx: ConditionContext) -> str:
    """Plain words of a condition, or of a label preset (its one sentence)."""
    try:
        if presets.is_label_rule(cond):
            return presets.describe_label(cond, cctx)
        return describe(cond, cctx)
    except Exception:  # noqa: BLE001 - a summary never breaks the list
        logger.warning("view filter summary failed", exc_info=True)
        return ""


def _rule_preset(base, cctx: ConditionContext | None) -> dict | None:
    """The view's base rule as a label preset: the stored preset, or a setup-built raw rule
    that is exactly a preset's expansion (`presets.match_label`, not yet adopted); else None
    (no rule, or a custom one)."""
    if presets.is_label_rule(base):
        return base
    if not isinstance(base, dict) or cctx is None or cctx.kind not in (KIND, "submittal"):
        return None
    try:
        key = increment_field(cctx.catalog).key             if cctx.kind == KIND and cctx.catalog is not None else None
        return presets.match_label(base, [ts.to_json() for ts in cctx.tag_sets.values()],
                                   key, cctx.kind)
    except Exception:  # noqa: BLE001 - never breaks the list
        logger.warning("view rule preset match failed", exc_info=True)
        return None


def _base_summary(base, cctx: ConditionContext | None) -> str | None:
    """Plain words of the base rule: a preset's one sentence, else "Included: ... Needs
    review: ..." from its conditions; None without a rule."""
    if base is None or cctx is None:
        return None
    if presets.is_label_rule(base):
        return _summary(base, cctx)
    conds = presets.base_conditions(base)
    if not conds:
        return None
    parts = [f"Included: {_summary(conds[0], cctx)}"]
    if len(conds) > 1 and conds[1]:
        parts.append(f"Needs review: {_summary(conds[1], cctx)}")
    return " ".join(parts)


def _rule_conditions(preset, cctx: ConditionContext | None) -> dict | None:
    """A label rule's raw expansion (`{include, review}`, what "Edit as custom conditions"
    opens), with the label field's key as the engine finds it; None without a preset or when
    it can't be expanded (field gone, range too wide)."""
    if preset is None or cctx is None:
        return None
    try:
        where = preset.get("where") or ()
        key = increment_field(cctx.catalog).key             if "field" in where and cctx.catalog is not None else None
        return presets.expand_label(preset, cctx, key)
    except Exception:  # noqa: BLE001 - never breaks the list (LabelRuleError: null)
        return None


def _has_label_field(cctx: ConditionContext | None) -> bool:
    """The project's catalog has the label field (`named_fields.increment_field`; RFIs only)."""
    if cctx is None or cctx.kind != KIND or cctx.catalog is None:
        return False
    try:
        return increment_field(cctx.catalog).key is not None
    except Exception:  # noqa: BLE001
        return False


def _catalog_has_label_field(store, ctx: ProjectCtx) -> bool:
    """`_has_label_field` from the RFI catalog alone (no RFI read: the views list of a
    project without views builds no condition context)."""
    try:
        return increment_field(load_catalog(store, ctx.pid)).key is not None
    except Exception:  # noqa: BLE001 - a flag never breaks the list
        logger.warning("label field lookup failed", exc_info=True)
        return False


def _view_json(view: dict, ctx: ProjectCtx, cctx: ConditionContext,
               flagged: bool = False, recheck: int = 0, too_many: bool = False) -> dict:
    me = _me(ctx)
    shared = view["visibility"] == "shared"
    return {
        "id": view["id"], "name": view["name"], "visibility": view["visibility"],
        "mine": bool(me) and view.get("owner_key") == me,
        "hasReview": _has_review(view), "position": view["position"],
        "version": view["version"], "canEdit": _can_edit(view, ctx),
        # matches a view-scope column's `viewCreatedAt` (a view recreated under the same id
        # is another view: `internal_columns.may_list`)
        "createdAt": iso(view.get("created_at")) if isinstance(view.get("created_at"),
                                                               datetime) else None,
        "canEditBase": shared and allowed(ctx.access, "edit_settings"),
        "filter": view["filter"], "baseFilter": view.get("base_filter"),
        "filterSummary": _summary(view["filter"], cctx),
        "rulePreset": (preset := _rule_preset(view.get("base_filter"), cctx)),
        "baseSummary": _base_summary(preset or view.get("base_filter"), cctx),
        "ruleConditions": _rule_conditions(preset, cctx),
        "query": view.get("query") or "", "columns": view_columns(
            view.get("columns"), cctx.catalog if cctx is not None else None,
            kind=cctx.kind if cctx is not None else (view.get("kind") or KIND)),
        "rulesWithoutIncrementField": flagged,
        # a starter view without the Increment field whose tag set has more phases than the
        # rule with the field holds: it can't be upgraded (it keeps reading titles and types)
        "incrementFieldTooMany": too_many,
        # flagged only: the view's Accept/Reject decisions the rebuilt rule puts up for a
        # second look (`_rebuild_increment_rules`)
        "decisionsToRecheck": recheck,
    }


def _without_field(store, pid: str, views: list[dict], cctx: ConditionContext | None
                   ) -> dict[str, tuple[dict, int]]:
    """id -> (tag set, n) of the increment starter views built without the Increment field
    (`presets.preset_increment`) while the project's Increment field now resolves."""
    if cctx is None or not any(v["visibility"] == "shared" for v in views):
        return {}
    if increment_field(cctx.catalog).key is None:
        return {}
    tag_sets = [ts.to_json() for ts in cproject.load_tag_sets(store, pid).values()]
    out = {}
    for v in views:
        hit = presets.preset_increment(v, tag_sets)
        if hit is not None:
            out[v["id"]] = hit
    return out


def _decisions_to_recheck(store, pid: str, view_id: str) -> int:
    """The view's Accept/Reject decisions (tombstones don't count). The rebuilt increment rule
    also reads the Increment field, so its signature differs for every RFI: each of these
    decisions is shown stale until someone decides again."""
    return sum(1 for d in store.get_view_decisions(pid, view_id).values()
               if d.decision is not None)


def _without_field_notice(k: int) -> str:
    return (f"{k} increment views don't use the Increment field yet." if k != 1
            else "1 increment view doesn't use the Increment field yet.")


def _too_many_notice(k: int) -> str:
    cap = presets.max_increment_values(True)
    views = f"{k} increment views have" if k != 1 else "1 increment view has"
    return (f"{views} more phases than a rule with the Increment field can hold (up to {cap}): "
            "they keep placing RFIs by title and type.")


def _split_fit(flagged: dict[str, tuple[dict, int]]
               ) -> tuple[dict[str, tuple[dict, int]], set[str]]:
    """(the flagged views the rule with the field holds, the ids of those it can't)."""
    fits = {vid: hit for vid, hit in flagged.items() if presets.fits_increment_field(hit[0])}
    return fits, set(flagged) - set(fits)


def _views_json(store, ctx: ProjectCtx, cctx: ConditionContext | None,
                notices: list[str] | None = None, kind: str = KIND) -> list[dict]:
    """The user's views of `kind`; `cctx` None -> built here only when there is a view to
    summarise (the context's value lists read every stored RFI). `notices`: gets the listing
    notices."""
    views = store.list_views(ctx.pid, kind, _me(ctx) or None)
    if views and cctx is None:
        cctx = _cctx(ctx, store, kind)
    if kind != KIND:  # the increment-field upgrade is RFI-only
        return [_view_json(v, ctx, cctx) for v in views]
    # the flag is for whoever can rebuild the rules (`edit_settings`): nobody else pays for it
    flagged, too_many = _split_fit(_without_field(store, ctx.pid, views, cctx)
                                   if allowed(ctx.access, "edit_settings") else {})
    if flagged and notices is not None:
        notices.append(_without_field_notice(len(flagged)))
    if too_many and notices is not None:
        notices.append(_too_many_notice(len(too_many)))
    recheck = {vid: _decisions_to_recheck(store, ctx.pid, vid) for vid in flagged}
    return [_view_json(v, ctx, cctx, v["id"] in flagged, recheck.get(v["id"], 0),
                       v["id"] in too_many) for v in views]


# ====================================================================== view bodies

# API key -> (store key, check(value) -> bool, message)
_VIEW_KEYS: dict[str, tuple[str, Callable[[Any], bool], str]] = {
    "name": ("name", lambda v: isinstance(v, str), "name must be text"),
    "visibility": ("visibility", lambda v: v in VISIBILITIES,
                   "visibility must be private or shared"),
    "filter": ("filter", lambda v: isinstance(v, dict), "filter must be a condition"),
    "baseFilter": ("base_filter", lambda v: v is None or isinstance(v, dict),
                   "baseFilter must be an object or null"),
    "query": ("query", lambda v: isinstance(v, str), "query must be text"),
    "columns": ("columns", view_columns_ok, "columns must be a list of fields with a key"),
}


def _view_changes(body: dict, *, skip_null: tuple[str, ...] = ()) -> dict | JSONResponse:
    """The store-keyed parts present in `body` (keys in `skip_null` sent as null count as
    absent), or a 400."""
    out: dict[str, Any] = {}
    for api_key, (store_key, check, message) in _VIEW_KEYS.items():
        if api_key not in body or (api_key in skip_null and body[api_key] is None):
            continue
        if store_key == "base_filter" and presets.is_label_rule(body[api_key]):
            try:  # a label preset: its shape here (400 + code), its tag set when compiled
                presets.LabelRule.from_json(body[api_key])
            except presets.LabelRuleError as e:
                return _err(e.code, 400, message=e.message)
        elif not check(body[api_key]):
            return _bad(message)
        if too_deep(body[api_key]):
            return _invalid([TOO_DEEP])
        out[store_key] = copy.deepcopy(body[api_key])
    return out


def _view_conditions(changes: dict) -> list:
    conds = [changes.get("filter"), *presets.base_conditions(changes.get("base_filter"))]
    return [c for c in conds if isinstance(c, dict)]


def _stamp_label_key(changes: dict, cctx: ConditionContext) -> None:
    """A label preset saved with the label field ticked stores the field's key (the Increment
    field found by name now, unless the rule already carries one): a later rename or a second
    field of that name never changes what the stored rule means (engine `_label_field_key`)."""
    base = changes.get("base_filter")
    if not presets.is_label_rule(base):
        return
    rule = presets.LabelRule.from_json(base)  # shape already checked by `_view_changes`
    if "field" in rule.where and rule.field_key is None and cctx.catalog is not None:
        try:
            rule = rule.with_field_key(increment_field(cctx.catalog).key)
        except Exception:  # noqa: BLE001 - no key: compiled by name, as before
            logger.warning("label field key lookup failed", exc_info=True)
    changes["base_filter"] = rule.to_json()


def _kind_error(changes: dict, kind: str, cctx: ConditionContext) -> JSONResponse | None:
    """A non-RFI view's conditions must be of its kind (400 `condition_other_kind`) and name
    only fields of that kind's catalog (400 `unknown_field`, never a silently empty leaf). RFI
    views keep today's checks (`_condition_messages`)."""
    if kind == KIND:
        return None
    for cond in _view_conditions(changes):
        if cond.get("kind", kind) != kind:
            return _err("condition_other_kind", 400, messages=[CONDITION_OTHER_KIND])
    for cond in _view_conditions(changes):
        parsed = parse(cond)
        if isinstance(parsed, CompileError):
            continue  # unreadable: `_condition_messages` says why (422)
        if any(kind_of(lf.field, cctx.catalog) is None for lf in leaves(parsed[1])):
            return _err("unknown_field", 400, messages=[UNKNOWN_FIELD])
    return None


def _condition_messages(changes: dict, cctx: ConditionContext) -> list[str]:
    messages: list[str] = []
    if "filter" in changes:
        messages += validate(changes["filter"], cctx)
    if changes.get("base_filter") is not None:
        got = compile_base(changes["base_filter"], cctx)
        if isinstance(got, CompileError):
            messages += got.messages
    return messages


def _name_error(changes: dict) -> JSONResponse | None:
    if "name" not in changes:
        return None
    try:
        changes["name"] = check_catalog_name(changes["name"])
    except ValueError:
        return _err("invalid_name", 422)
    return None


# ====================================================================== Try it

@dataclass
class TryRequest:
    """What a Try-it target gets: the request's access, the store, the project's views service
    and condition context, the request body and the saved view named by `viewId` (or None)."""
    ctx: ProjectCtx
    store: Any
    views: ViewService
    cctx: ConditionContext
    body: dict
    view: dict | None


def _example(data: dict, why: str) -> dict:
    return {"id": data.get("id"), "customIdentifier": data.get("customIdentifier"),
            "title": data.get("title"), "why": why}


def _examples(rows: list[dict], why: Callable[[dict], str]) -> list[dict]:
    """At most MAX_EXAMPLES rows, newest RFI number first (as views sort)."""
    top = sorted(rows, key=lambda d: str(d.get("customIdentifier") or ""),
                 reverse=True)[:MAX_EXAMPLES]
    return [_example(d, why(d)) for d in top]


def _reason(compiled: Compiled, data: dict, fallback: str) -> str:
    return compiled.explain(data).get("reason") or fallback


def _failed(messages) -> dict:
    return {"count": 0, "examples": [], "errors": list(dict.fromkeys(messages))}


def _compile_scope(cond, cctx: ConditionContext) -> Compiled | CompileError:
    """A scope condition, with the scope's own rules (materialised: no dates relative to
    today, no Received by NYA)."""
    compiled = compile_condition(cond, cctx)
    if isinstance(compiled, CompileError):
        return compiled
    if RECEIVED_KEY in compiled.reads:
        return CompileError((cproject.SCOPE_NO_RECEIVED,))
    if compiled.time_dependent:
        return CompileError((cproject.SCOPE_NOT_TIMED,))
    return compiled


def _saved_scope_ids(t: TryRequest, live: list[dict]) -> set[str]:
    """Ids in the saved scope: the stored list when current, else the saved scope evaluated
    over the same rows (the stored list when it can't be used)."""
    got = cproject.scope_predicate(t.store, t.ctx.pid, t.cctx)
    if isinstance(got, CompileError):
        return t.store.scope_ids(t.ctx.pid)
    fn, h = got
    if h == (t.store.get_project(t.ctx.pid) or {}).get("scope_hash"):
        return t.store.scope_ids(t.ctx.pid)
    return {d["id"] for d in live if fn(d)}


def _scope_data(t: TryRequest) -> list[dict]:
    rows, _ = t.views.try_scope(t.cctx, t.ctx.user)
    return [r.data for r in rows]


def try_scope(t: TryRequest) -> dict:
    """Over every live RFI; delta vs the saved scope."""
    compiled = _compile_scope(t.body.get("condition"), t.cctx)
    if isinstance(compiled, CompileError):
        return _failed(compiled.messages)
    live = t.views.live_rfis()
    matched = [d for d in live if compiled.matches(d)]
    ids = {d["id"] for d in matched}
    saved = _saved_scope_ids(t, live)
    return {"count": len(matched),
            "delta": {"added": len(ids - saved), "removed": len(saved - ids)},
            "examples": _examples(matched, lambda d: _reason(compiled, d, ALL_RFIS)),
            "errors": []}


def try_base(t: TryRequest) -> dict:
    """Over the scope rows, without decisions: included / to review; delta vs the view's saved
    base filter when `viewId` names a view that has a usable one."""
    base = compile_base(t.body.get("baseFilter"), t.cctx)
    if isinstance(base, CompileError):
        return _failed(base.messages)
    rows = _scope_data(t)
    where = {d["id"]: base.bucket(d) for d in rows}
    matched = [d for d in rows if where[d["id"]] is not None]

    def why(d: dict) -> str:
        if where[d["id"]] == "include":
            return f"Included: {_reason(base.include, d, ALL_IN_SCOPE)}"
        return f"To review: {_reason(base.review, d, ALL_IN_SCOPE)}"

    items = sum(1 for d in matched if where[d["id"]] == "include")
    out = {"count": len(matched), "counts": {"items": items, "review": len(matched) - items},
           "examples": _examples(matched, why), "errors": []}
    saved_def = (t.view or {}).get("base_filter")
    saved = compile_base(saved_def, t.cctx) if isinstance(saved_def, dict) else None
    if saved is not None and not isinstance(saved, CompileError):
        ids = {d["id"] for d in matched}
        before = {d["id"] for d in rows if saved.bucket(d) is not None}
        out["delta"] = {"added": len(ids - before), "removed": len(before - ids)}
    return out


def _condition_over(t: TryRequest, *, require_leaf: bool, delta: bool) -> dict:
    cond = t.body.get("condition")
    messages = validate(cond, t.cctx, require_leaf=require_leaf)
    compiled = None if messages else compile_condition(cond, t.cctx)
    if isinstance(compiled, CompileError):
        messages = list(compiled.messages)
    if messages:
        return _failed(messages)
    saved = None
    if t.view is not None:
        rows, saved = t.views.try_view_rows(t.view, t.ctx.user, t.cctx)
    else:
        rows = _scope_data(t)
    if t.cctx.highlight and compiled.reads & HIGHLIGHT_KEYS:
        # the values the table puts on the data it highlights ("NYA due (calculated)")
        rows = t.views.with_highlight_values(rows, t.cctx)
    matched = [d for d in rows if compiled.matches(d)]
    out = {"count": len(matched),
           "examples": _examples(matched, lambda d: _reason(compiled, d, ALL_IN_SCOPE)),
           "errors": []}
    if t.view is not None and delta:
        ids = {d["id"] for d in matched}
        before = {d["id"] for d in rows if saved is None or saved.matches(d)}
        out["delta"] = {"added": len(ids - before), "removed": len(before - ids)}
    return out


def try_filter(t: TryRequest) -> dict:
    """A draft view filter. With `viewId`: over the scope rows the view's base filter places in
    items / review, before its saved filter and saved query (the draft replaces the saved
    filter), delta vs the saved filter on the same rows. Without: over the scope rows."""
    return _condition_over(t, require_leaf=False, delta=True)


def try_highlight(t: TryRequest) -> dict:
    """A draft highlight rule (piece 4; needs at least one rule): over the same rows as a
    view filter (`viewId`) or the scope rows; no delta. Validated as a highlight (may read
    `HIGHLIGHT_KEYS`)."""
    t = replace(t, cctx=replace(t.cctx, highlight=True))
    return _condition_over(t, require_leaf=True, delta=False)


def _day(at: datetime | None) -> str:
    return at.astimezone(PT).date().isoformat() if at is not None else "no date"


def try_received(t: TryRequest) -> dict:
    """In-scope RFIs whose "Received by NYA" would change, from stored activity entries
    (`pending` = in-scope RFIs without stored entries: they need an activity read first)."""
    defn = t.body.get("definition")
    messages = check_received_definition(defn, t.cctx)
    if messages:
        return _failed(messages)
    compiled = compile_received(defn, t.cctx)
    rows, stale = t.views.try_scope(t.cctx, t.ctx.user)
    if not rows:
        return {"count": 0, "pending": 0, "examples": [], "errors": []}
    pid, cctx = t.ctx.pid, t.cctx
    new_hash = cproject.received_hash_for(defn, cctx)
    current = t.views.received_spec(cctx)
    # the backlog lists materialised in-scope rows first; a scope being updated may differ
    limit = len(t.views.live_rfis()) if stale else len(rows)
    backlog = t.store.received_backlog(pid, new_hash, max(limit, 1))
    derived = t.store.get_rfi_derived(pid, [r.data["id"] for r in rows])
    changed: list[tuple[dict, datetime | None, datetime | None]] = []
    pending = 0
    for r in rows:
        rid = r.data["id"]
        extra = derived.get(rid) or {}
        if rid in backlog:
            at = received_at(backlog[rid], compiled)
        elif extra.get("receivedDefHash") == new_hash:
            at = extra.get("receivedAtV2")
        else:
            pending += 1
            continue
        before = ViewService.shown_received(r.data, extra, current)
        after = ViewService.shown_received(
            r.data, {**extra, "receivedAtV2": at, "receivedDefHash": new_hash},
            (defn, new_hash))
        if before != after:
            changed.append((r.data, before, after))
    whys = {d["id"]: f"{RECEIVED_NAME} would change from {_day(b)} to {_day(a)}"
            for d, b, a in changed}
    return {"count": len(changed), "pending": pending,
            "examples": _examples([c[0] for c in changed], lambda d: whys[d["id"]]),
            "errors": []}


# target -> evaluator; the piece 4 seam (a target may need more than `view`: TRY_ACCESS)
TRY_TARGETS: dict[str, Callable[[TryRequest], dict]] = {
    "scope": try_scope, "base": try_base, "filter": try_filter, "received": try_received,
    "highlight": try_highlight,
}
TRY_ACCESS: dict[str, str] = {"highlight": "edit_rules"}


# ====================================================================== schema / tags

def _operators(key: str, kind: str | None) -> list[str]:
    ops = OPERATORS.get(kind or "unknown", ())
    return [o for o in ops if o != "overdue" or key in DUE_DATE_KEYS]


def _options(field) -> list[dict]:
    return [{"id": o.id, "name": o.label, **({"unnamed": True} if not o.name else {})}
            for o in field.options if not o.hidden]


def _kind_schema(cctx: ConditionContext) -> dict:
    """The editor schema of a non-RFI kind: its catalog fields (no RFI field, no RFI
    pseudo-field; "Days held" / "Received by NYA" are fields of its own), its pseudo-fields,
    its state groups by their neutral words (ignored states marked), tag sets and people."""
    from backend import submittal_rules

    catalog = cctx.catalog
    fields: list[dict] = []
    for f in catalog.visible_fields():
        kind = kind_of(f.key, catalog)
        ops = _operators(f.key, kind)
        if not ops:
            continue
        entry = {"key": f.key, "name": f.label, "valueKind": kind, "operators": ops}
        if kind in ("status", "options", "location"):
            entry["options"] = _options(f)
        fields.append(entry)
    for key, (name, kind) in pseudo_fields(cctx.kind).items():
        fields.append({"key": key, "name": name, "valueKind": kind,
                       "operators": _operators(key, kind)})
    words = submittal_rules.STATE_WORDS
    status_groups = [{"name": name, "statuses": [
        {"id": st, "name": words[st],
         **({"ignored": True} if st in submittal_rules.IGNORED_STATES else {})}
        for st in states]} for name, states in submittal_rules.STATE_GROUPS]
    return {
        "fields": fields,
        "statusGroups": [g for g in status_groups if g["statuses"]],
        "tagSets": [{"id": ts.id, "name": ts.name, "from": ts.values_from, "to": ts.values_to}
                    for ts in sorted(cctx.tag_sets.values(), key=lambda s: s.name.casefold())],
        "people": sorted(({"id": pid_, "name": name}
                          for pid_, name in (cctx.people_names or {}).items() if name),
                         key=lambda p: (p["name"].casefold(), p["id"])),
        "connection": {"ref": "connection", "name": CONNECTION_PERSON},
        "hasLabelField": _has_label_field(cctx),
    }


def schema_json(store, pid: str, cctx: ConditionContext) -> dict:
    if cctx.kind != KIND:
        return _kind_schema(cctx)
    catalog = cctx.catalog
    fields: list[dict] = []
    for f in catalog.visible_fields():
        if f.key in VIEW_ONLY_KEYS and not (cctx.highlight and f.key in HIGHLIGHT_KEYS):
            continue  # a table column only: conditions have no value for it
        kind = kind_of(f.key, catalog)
        ops = _operators(f.key, kind)
        if not ops:
            continue
        entry = {"key": f.key, "name": f.label, "valueKind": kind, "operators": ops}
        if f.name_source == "manual":
            entry["nameSource"] = "manual"  # typed by an admin: the UI shows it as typed
        if f.unnamed:
            entry["unnamed"] = True
        if kind in ("status", "options", "location"):
            entry["options"] = _options(f)
        fields.append(entry)
    if not any(f["key"] == RECEIVED_KEY for f in fields):
        rf = catalog.field(RECEIVED_KEY)
        fields.append({"key": RECEIVED_KEY, "name": (rf.name if rf and rf.name else RECEIVED_NAME),
                       "valueKind": "date", "operators": _operators(RECEIVED_KEY, "date")})
    for key, (name, kind) in PSEUDO_FIELDS.items():
        fields.append({"key": key, "name": name, "valueKind": kind,
                       "operators": _operators(key, kind)})

    status = catalog.field("status")
    names = {sid: name for sid, name in STATUS_OPTIONS}
    if status is not None:
        names.update({o.id: o.name for o in status.options if o.name})
    grouped = {s for _, ids in STATUS_GROUPS for s in ids}
    groups = [(name, ids) for name, ids in STATUS_GROUPS]
    groups.append(("Other", tuple(s for s in names if s not in grouped)))
    # `ignored`: RFIs with this status are in no view (`rfi_rules.is_ignored`); the editor
    # says so under the option
    status_groups = [{"name": name, "statuses": [
        {"id": s, "name": names[s], **({"ignored": True} if s in IGNORED_STATUSES else {})}
        for s in ids if s in names]} for name, ids in groups]
    return {
        "fields": fields,
        "statusGroups": [g for g in status_groups if g["statuses"]],
        "tagSets": [{"id": ts.id, "name": ts.name, "from": ts.values_from, "to": ts.values_to}
                    for ts in sorted(cctx.tag_sets.values(), key=lambda s: s.name.casefold())],
        "people": sorted(({"id": pid_, "name": name}
                          for pid_, name in (cctx.people_names or {}).items() if name),
                         key=lambda p: (p["name"].casefold(), p["id"])),
        "connection": {"ref": "connection", "name": CONNECTION_PERSON},
        "hasLabelField": _has_label_field(cctx),
    }


def _tag_set_id(name: str, taken: set[str]) -> str:
    base = _SLUG.sub("-", str(name or "").lower()).strip("-")[:30] or "tags"
    tid, i = base, 2
    while tid in taken:
        tid, i = f"{base}-{i}", i + 1
    return tid


def _parse_tag_set(raw, taken: set[str]) -> TagSet:
    """A tag set from JSON; a missing/blank id is derived from the name. ValueError if bad."""
    if isinstance(raw, dict) and not str(raw.get("id") or "").strip():
        raw = {**raw, "id": _tag_set_id(raw.get("name"), taken)}
    return TagSet.from_json(raw)


# ====================================================================== settings documents

def _settings_key(name: str, kind: str) -> str:
    if kind == KIND:
        return SETTINGS_ROUTES[name]
    return {"scope": f"scope:{kind}", "tags": f"tag_sets:{kind}"}[name]


def _settings_value(name: str, store, pid: str, raw=None, *, stored: bool = False,
                    kind: str = KIND):
    """The effective value of a settings document in its API shape (never null): scope ->
    `{"rfi": full condition}` (another kind: `{kind: full condition}`), received -> the
    definition with a full condition, tags -> a list. `stored=True` normalises `raw` (a stored
    value) instead of reading the store."""
    if kind != KIND:
        if name == "scope":
            value = raw if stored else store.get_settings_doc(pid, f"scope:{kind}")["value"]
            return {kind: cproject.kind_scope_condition(value, kind)}
        value = raw if stored else store.get_settings_doc(pid, _settings_key(name, kind))[
            "value"]
        return copy.deepcopy(value) if isinstance(value, list) else []
    if name == "scope":
        project = {"scope": raw} if stored else (store.get_project(pid) or {})
        return {"rfi": _full(cproject.scope_condition(project))}
    if name == "received":
        defn = (copy.deepcopy(raw) if stored and raw is not None
                else cproject.received_definition(store, pid))
        if isinstance(defn, dict) and "condition" in defn:
            defn["condition"] = _full(defn["condition"])
        return defn
    value = raw if stored else store.get_settings_doc(pid, SETTINGS_ROUTES[name])["value"]
    return copy.deepcopy(value) if isinstance(value, list) else []


def _check_kind_scope(value, kind: str, cctx: ConditionContext
                      ) -> tuple[Any, JSONResponse | None]:
    """A non-RFI scope: a condition of the kind, materialisable on the stored record (no
    dates relative to today, no people or NYA's derived values)."""
    from backend.submittal_fields import DERIVED_KEYS, PARTY_KEYS

    cond = value.get(kind) if isinstance(value, dict) and kind in value else value
    if not isinstance(cond, dict):
        return None, _invalid(["The scope must be a condition"])
    cond = _full(cond, kind)
    if cond.get("kind") != kind:
        return None, _invalid([CONDITION_OTHER_KIND])
    compiled = compile_condition(cond, cctx)
    if isinstance(compiled, CompileError):
        return None, _invalid(compiled.messages)
    if compiled.reads & (DERIVED_KEYS | PARTY_KEYS):
        return None, _invalid([cproject.SCOPE_RECORD_ONLY])
    if compiled.time_dependent:
        return None, _invalid([cproject.SCOPE_NOT_TIMED])
    return cond, None


def _check_settings(name: str, value, t_store, pid: str, cctx: ConditionContext
                    ) -> tuple[Any, JSONResponse | None]:
    """(value to store, None) or (None, error response)."""
    kind = cctx.kind
    if name == "scope" and kind != KIND:
        return _check_kind_scope(value, kind, cctx)
    if name == "scope":
        cond = value.get("rfi") if isinstance(value, dict) and "rfi" in value else value
        if not isinstance(cond, dict):
            return None, _invalid(["The scope must be a condition"])
        cond = _full(cond)
        got = _compile_scope(cond, cctx)
        if isinstance(got, CompileError):
            return None, _invalid(got.messages)
        return {"rfi": cond}, None
    if name == "received":
        messages = check_received_definition(value, cctx)
        if messages:
            return None, _invalid(messages)
        return {**value, "condition": _full(value["condition"])}, None  # stored normalized
    if not isinstance(value, list):
        return None, _err("invalid_tag_set", 422, messages=["Tag sets must be a list"])
    if len(value) > MAX_TAG_SETS:
        return None, _err("too_many_tag_sets", 422)
    sets: list[TagSet] = []
    taken = {str(r.get("id")) for r in value if isinstance(r, dict) and r.get("id")}
    for raw in value:
        try:
            ts = _parse_tag_set(raw, taken)
        except ValueError as e:
            return None, _err("invalid_tag_set", 422, messages=[str(e)])
        taken.add(ts.id)
        sets.append(ts)
    if len({ts.id for ts in sets}) != len(sets):
        return None, _err("invalid_tag_set", 422, messages=["Each tag set needs its own id"])
    kept = {ts.id for ts in sets}
    current = cproject.load_tag_sets(t_store, pid, kind=kind)
    in_use = cproject.tag_sets_in_use(t_store, pid, kind=kind)
    for tid in sorted(set(current) - kept):
        if tid in in_use:
            return None, _err("tag_set_in_use", 409, name=current[tid].name)
    return [ts.to_json() for ts in sets], None


# ====================================================================== routes

def add_condition_routes(app: FastAPI) -> None:
    def store_of(request: Request):
        return request.app.state.store

    # ------------------------------------------------------------ views

    @app.get("/api/projects/{pid}/coverage/unlisted")
    def unlisted_rfis(ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """Coverage for those managing the project: the RFIs NYA took part in that no shared
        view lists (`{count, rfis: [{id, number, title}]}`), once per view generation."""
        return _json(ctx.rfi_views().unlisted_rfis())

    @app.get("/api/projects/{pid}/views")
    def list_views(request: Request, kind: str = KIND,
                   ctx: ProjectCtx = Depends(project_access("view"))):
        kind = _kind_of_request(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = store_of(request)
        # the condition context (a read of every stored RFI on a miss) only when a view's
        # summary needs it: a project without views reads no RFI here
        notices: list[str] = []
        views = _views_json(store, ctx, None, notices, kind)
        return _json({"mode": _mode(store, ctx.pid, ctx.project),
                      "canCreateShared": allowed(ctx.access, "edit_rules"),
                      "hasLabelField": kind == KIND and _catalog_has_label_field(store, ctx),
                      "views": views, "notices": notices})

    # declared before /views/{view}
    @app.post("/api/projects/{pid}/views/starter", status_code=201)
    def starter_views(request: Request, body: Any = Body(None), kind: str = KIND,
                      ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        if kind != KIND or (isinstance(body, dict) and body.get("kind", KIND) != KIND):
            raise NotFound()  # RFI-only (submittals: the enable route / seed CLI)
        ctx.require_rfis()
        return _starter(store_of(request), ctx, body)

    # declared before /views/{view}
    @app.post("/api/projects/{pid}/views/increment-rules")
    def increment_rules(request: Request, body: Any = Body(None), kind: str = KIND,
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        # rewrites shared views' base rules: the same right as PUT /views with baseFilter
        if kind != KIND or (isinstance(body, dict) and body.get("kind", KIND) != KIND):
            raise NotFound()  # RFI-only
        ctx.require_rfis()
        return _rebuild_increment_rules(store_of(request), ctx, body)

    @app.post("/api/projects/{pid}/views", status_code=201)
    def create_view(request: Request, body: Any = Body(None),
                    ctx: ProjectCtx = Depends(project_access("view"))):
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        kind = _kind_of_request(body.get("kind", KIND), ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = store_of(request)
        changes = _view_changes(body, skip_null=("filter", "query", "columns"))
        if isinstance(changes, JSONResponse):
            return changes
        if "name" not in changes or "visibility" not in changes:
            return _bad("name and visibility are required")
        src = None
        if body.get("fromViewId") is not None:
            src = _visible_view(store, ctx.pid, body["fromViewId"], ctx.user, project=ctx.project)
            if src.get("item_kind", KIND) != kind:
                return _bad("the view to copy is of another kind")
        for key, default in (("filter", _empty_filter(kind)), ("query", ""), ("columns", [])):
            if key not in changes:
                changes[key] = copy.deepcopy(src[key] if src is not None else default)
        shared = changes["visibility"] == "shared"
        if shared and not allowed(ctx.access, "edit_rules"):
            raise Forbidden()
        if changes.get("base_filter") is not None:
            if not shared:
                return _invalid([PRIVATE_NO_BASE])
            if not allowed(ctx.access, "edit_settings"):
                raise Forbidden()
        bad_name = _name_error(changes)
        if bad_name is not None:
            return bad_name
        # Save as (`fromViewId`): another view's own NYA columns are dropped (named), or with
        # `copyInternalColumns` copied as new empty columns of the new (shared) view
        copy_internal = src is not None and body.get("copyInternalColumns") is True
        if copy_internal:
            if not allowed(ctx.access, "edit_internal"):
                raise Forbidden()
            if not shared:
                return _err("view_not_shared", 400)
        cctx = _cctx(ctx, store, kind)
        refused = _kind_error(changes, kind, cctx)
        if refused is not None:
            return refused
        messages = _condition_messages(changes, cctx)
        if messages:
            return _invalid(messages)
        _stamp_label_key(changes, cctx)
        try:
            row = store.create_view(ctx.pid, kind, {**changes, "owner_key": _me(ctx) or None},
                                    ctx.user.upn, strip_foreign=src is not None,
                                    copy_internal=copy_internal)
        except DuplicateName:
            return _err("duplicate_name", 409)
        except ValueError as e:
            if str(e) == TOO_MANY_PRIVATE_VIEWS:
                return _err(TOO_MANY_PRIVATE_VIEWS, 422)
            if str(e) in INTERNAL_VIEW_ERRORS:
                return _err(str(e), 400)
            return _bad(str(e))
        out = _view_json(row, ctx, cctx)
        if src is not None:
            out["droppedInternalColumns"] = list(row.get("_dropped_internal") or [])
        if copy_internal:
            out["copiedInternalColumns"] = list(row.get("_copied_internal") or [])
            if out["copiedInternalColumns"]:
                forget_internal_stamp(ctx.pid)
        return _json(out, 201)

    # declared before /views/{view}
    @app.put("/api/projects/{pid}/views/order")
    def reorder_views(request: Request, body: Any = Body(None),
                      ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _kind_of_request(body.get("kind", KIND) if isinstance(body, dict) else KIND,
                                ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return _err("invalid_order", 422)
        store = store_of(request)
        try:
            store.reorder_views(ctx.pid, kind, ids, ctx.user.upn)
        except ValueError:
            return _err("invalid_order", 422)
        return {"views": _views_json(store, ctx, None, kind=kind)}

    @app.put("/api/projects/{pid}/views/{view}")
    def update_view(request: Request, view: str, body: Any = Body(None),
                    ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        current = _visible_view(store, ctx.pid, view, ctx.user, project=ctx.project)
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        version = body.get("version")
        if not _is_int(version):
            return _bad("version is required")
        changes = _view_changes(body)
        if isinstance(changes, JSONResponse):
            return changes
        changes = {k: v for k, v in changes.items() if v != current.get(k)}
        if not _can_edit(current, ctx):
            raise Forbidden()
        if "base_filter" in changes and not allowed(ctx.access, "edit_settings"):
            raise Forbidden()
        target = changes.get("visibility", current["visibility"])
        if changes.get("visibility") == "shared" and not allowed(ctx.access, "edit_rules"):
            raise Forbidden()
        if changes.get("visibility") == "private" and current.get("owner_key") != _me(ctx):
            raise Forbidden()
        if target == "private" and changes.get("base_filter",
                                               current.get("base_filter")) is not None:
            return _invalid([PRIVATE_NO_BASE])
        bad_name = _name_error(changes)
        if bad_name is not None:
            return bad_name
        kind = current.get("item_kind", KIND)
        cctx = _cctx(ctx, store, kind)
        refused = _kind_error(changes, kind, cctx)
        if refused is not None:
            return refused
        messages = _condition_messages(changes, cctx)
        if messages:
            return _invalid(messages)
        _stamp_label_key(changes, cctx)
        if not changes:
            if version != current["version"]:
                return _err("stale_view", 409, view=_view_json(current, ctx, cctx))
            return _view_json(current, ctx, cctx)
        try:
            row = store.update_view(ctx.pid, current["id"], changes, version, ctx.user.upn)
        except StaleView as e:
            return _stale_view(e.view, ctx, cctx)
        except KeyError:
            raise NotFound() from None
        except DuplicateName:
            return _err("duplicate_name", 409)
        except ViewHasInternalColumns as e:
            return _err("view_has_internal_columns", 409, columns=e.names)
        except ValueError as e:
            if str(e) in INTERNAL_VIEW_ERRORS:
                return _err(str(e), 400)
            return _bad(str(e))
        return _view_json(row, ctx, cctx)

    @app.delete("/api/projects/{pid}/views/{view}")
    def delete_view(request: Request, view: str, version: int | None = Query(None),
                    ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        current = _visible_view(store, ctx.pid, view, ctx.user, project=ctx.project)
        if version is None:
            return _bad("version is required")
        if not _can_edit(current, ctx):
            raise Forbidden()
        try:
            store.delete_view(ctx.pid, current["id"], version, ctx.user.upn)
        except StaleView as e:
            return _stale_view(e.view, ctx, _cctx(ctx, store, current.get("item_kind", KIND)))
        except KeyError:
            raise NotFound() from None
        except ViewHasInternalColumns as e:
            return _err("view_has_internal_columns", 409, columns=e.names)
        return Response(status_code=204)

    @app.get("/api/projects/{pid}/views/{view}/rows")
    def view_rows(request: Request, view: str, q: str = "", fields: str | None = None,
                  group: str = "with_nya", nya_full: bool = Query(False, alias="nyaFull"),
                  ctx: ProjectCtx = Depends(project_access("view"))):
        """`group`: with_nya | open_other | closed | all (conditions mode; else ignored);
        unknown -> 400 invalid_group. Coverage notices only for those managing the project.
        `nyaFull=true`: NYA Notes values whole (the export), else cut to a preview. The rows
        come from the service of the view's own kind (`saved_view_service`)."""
        try:
            data = saved_view_service(request.app.state.store, ctx, view).get_view_rows(
                view, ctx.user, q=q, fields=fields, group=group,
                notices=allowed(ctx.access, "manage_members"), nya_full=nya_full)
        except ValueError as e:
            if str(e) == "invalid_group":
                return _err("invalid_group", 400)
            raise
        if isinstance(data.get("sync"), dict):
            data["sync"] = {**data["sync"],
                            "lastError": public_error(ctx.access, data["sync"].get("lastError"))}
        dur = float(data.pop("durationMs", 0.0) or 0.0)
        return _json(data, headers={"Server-Timing": f"view;dur={dur:.1f}"})

    # ------------------------------------------------------------ conditions

    @app.post("/api/projects/{pid}/conditions/try")
    def try_condition(request: Request, body: Any = Body(None),
                      ctx: ProjectCtx = Depends(project_access("view"))):
        t0 = time.perf_counter()
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        kind = _kind_of_request(body.get("kind", KIND), ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if kind != KIND:
            return _try_kind(store_of(request), ctx, body, kind, t0)
        target = body.get("target")
        run = TRY_TARGETS.get(target) if isinstance(target, str) else None
        if run is None:
            return _bad("unknown target")
        need = TRY_ACCESS.get(target)
        if need is not None and not allowed(ctx.access, need):
            raise Forbidden()
        if too_deep(body):
            return _json({**_failed([TOO_DEEP]),
                          "durationMs": round((time.perf_counter() - t0) * 1000.0, 1)})
        store = store_of(request)
        view = None
        if body.get("viewId") is not None:
            view = _visible_view(store, ctx.pid, body["viewId"], ctx.user, project=ctx.project)
        views = ctx.runtime.views
        out = run(TryRequest(ctx, store, views, views.condition_context(), body, view))
        out.setdefault("errors", [])
        out["durationMs"] = round((time.perf_counter() - t0) * 1000.0, 1)
        return _json(out)

    @app.get("/api/projects/{pid}/conditions/schema")
    def condition_schema(request: Request, kind: str = KIND, use: str = "",
                         ctx: ProjectCtx = Depends(project_access("view"))):
        """`use=highlight`: the highlight rule editor's schema (RFIs: also the view-only
        fields a highlight may read, `HIGHLIGHT_KEYS`)."""
        kind = _kind_of_request(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = store_of(request)
        cctx = _cctx(ctx, store, kind)
        if use == "highlight":
            cctx = dataclasses.replace(cctx, highlight=True)
        return _json(schema_json(store, ctx.pid, cctx))

    @app.post("/api/projects/{pid}/conditions/tags/parse")
    def parse_tags(request: Request, body: Any = Body(None), kind: str = KIND,
                   ctx: ProjectCtx = Depends(project_access("view"))):
        kind = _kind_of_request(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        text = body.get("text")
        if not isinstance(text, str) or len(text) > MAX_PARSE_TEXT:
            return _bad(f"text must be at most {MAX_PARSE_TEXT} characters")
        raw = body.get("tagSet")
        if isinstance(raw, str):
            tag_set = cproject.load_tag_sets(store_of(request), ctx.pid, kind=kind).get(raw)
            if tag_set is None:
                return _err("invalid_tag_set", 422, messages=["This tag set no longer exists"])
        else:
            try:
                tag_set = _parse_tag_set(raw, set())
            except ValueError as e:
                return _err("invalid_tag_set", 422, messages=[str(e)])
        return {"findings": [{"raw": f.raw, "values": sorted(f.values), "kind": f.kind}
                             for f in find(text, tag_set)]}

    # ------------------------------------------------------------ settings

    for name in SETTINGS_ROUTES:
        _add_settings_routes(app, name)
    _add_nya_parties_routes(app)
    _add_review_days_routes(app)


# ====================================================================== starter views

def _synced(store, pid: str) -> bool:
    """The first sync is done (the setup checklist's "First sync done" step reads the same)."""
    health = store.sync_health(pid) or {}
    return bool(health.get("lastIncrementalSuccessAt") or health.get("lastFullSuccessAt"))


def _fold(text) -> str:
    return " ".join(str(text or "").split()).casefold()


def _starter_tag_set(store, pid: str, body: dict
                     ) -> tuple[dict | None, bool, JSONResponse | None]:
    """(tag set JSON, is new, error) for the increments preset: a saved one by `tagSetId`, or
    a new one from `tagSet: {word, from, to}` (not saved here)."""
    saved = cproject.load_tag_sets(store, pid)
    if "tagSetId" in body:
        ts = saved.get(body["tagSetId"]) if isinstance(body["tagSetId"], str) else None
        if ts is None:
            return None, False, _err("invalid_tag_set", 422,
                                     messages=["This tag set no longer exists"])
        return ts.to_json(), False, None
    raw = body.get("tagSet")
    if not isinstance(raw, dict) or not _is_int(raw.get("from")) or not _is_int(raw.get("to")):
        return None, False, _bad("tagSet needs word, from and to")
    value = presets.inline_tag_set(raw.get("word"), raw["from"], raw["to"])
    try:
        TagSet.from_json(value)
    except ValueError as e:
        return None, False, _err("invalid_tag_set", 422, messages=[str(e)])
    if any(ts.id == value["id"] or _fold(ts.name) == _fold(value["name"])
           for ts in saved.values()):
        return None, False, _err("tag_set_exists", 409)
    return value, True, None


def _phase_names(raw, count: int) -> tuple[list[str] | None, JSONResponse | None]:
    """The admin's phase names (`names`, one per value) or None (default "{word} {n}")."""
    if raw is None:
        return None, None
    if not isinstance(raw, list) or len(raw) != count or not all(
            isinstance(n, str) and n.strip() for n in raw):
        return None, _err("invalid_tag_set", 422,
                          messages=[f"Name each of the {count} phases."])
    names = [" ".join(n.split()) for n in raw]
    if len({_fold(n) for n in names}) != len(names):
        return None, _err("invalid_tag_set", 422, messages=["Give each phase its own name."])
    return names, None


def _starter(store, ctx: ProjectCtx, body) -> JSONResponse:
    """`POST /views/starter`: shared views from a preset, in one store transaction
    (`create_views_atomic`). Every check runs before anything is written. "all": the
    project's first shared view. "increments": one view per phase of a tag set (the admin's
    word and range, optional `names`), added after any views the project has; "All RFIs" too
    (`withAll`) unless the project has a shared view of that name."""
    if not isinstance(body, dict) or body.get("preset") not in ("all", "increments"):
        return _bad("preset must be all or increments")
    with_all = body.get("withAll", True)
    if not isinstance(with_all, bool) or not isinstance(
            body.get("withoutIncrementField", False), bool):
        return _bad("withAll and withoutIncrementField must be true or false")
    if _mode(store, ctx.pid, ctx.project) != "conditions":
        return _err("conditions_not_enabled", 409)
    increments = body["preset"] == "increments"
    if increments and not _synced(store, ctx.pid):
        return _err("not_synced", 409)
    existing = [v for v in store.list_views(ctx.pid, KIND, None) if v["visibility"] == "shared"]
    if existing and not increments:
        return _err("views_exist", 409)
    cctx = ctx.runtime.views.condition_context()
    columns = presets.starter_columns(cctx.catalog)
    notices: list[str] = []
    tag_set = None
    tags_value = None  # the tag sets to save first (a new one), else None
    check_ctx = cctx
    if increments:
        tag_set, is_new, error = _starter_tag_set(store, ctx.pid, body)
        if error is not None:
            return error
        values = tag_set["values"]
        count = values["to"] - values["from"] + 1
        field = increment_field(cctx.catalog)
        if count > presets.max_increment_values(field.key is not None):
            return _err("invalid_tag_set", 422, messages=[
                presets.too_many_increments(count, field.key is not None)])
        names, error = _phase_names(body.get("names"), count)
        if error is not None:
            return error
        if field.key is None:
            if not body.get("withoutIncrementField"):
                return _err("increment_field_missing", 409, message=field.warning())
            notices.append(field.warning())
        if is_new:
            doc = store.get_settings_doc(ctx.pid, SETTINGS_ROUTES["tags"])
            tags_value, error = _check_settings(
                "tags", [*(doc["value"] or []), tag_set], store, ctx.pid, cctx)
            if error is not None:
                return error
            # the rules below are checked against the new tag set before it is saved
            check_ctx = replace(cctx, tag_sets={**cctx.tag_sets,
                                                tag_set["id"]: TagSet.from_json(tag_set)})
        views = presets.increment_views(tag_set, field.key, columns, names,
                                        append=bool(existing))
        for v in views:  # stored as label presets (same meaning, `presets.expand_label`)
            v["base_filter"] = presets.match_label(v["base_filter"], [tag_set],
                                                   field.key) or v["base_filter"]
        if with_all and not any(_fold(v["name"]) == _fold(presets.ALL_RFIS) for v in existing):
            views.append(presets.all_rfis_view(columns, position=len(views)))
            if existing:
                del views[-1]["position"]
    else:
        views = [presets.all_rfis_view(columns)]
    messages = [m for v in views for m in _condition_messages(
        {"filter": v["filter"], "base_filter": v["base_filter"]}, check_ctx)]
    if messages:  # never store a rule that can't compile
        return _invalid(messages)
    new_views = [{**v, "owner_key": None} for v in views]
    try:  # names and "views exist", as create_views_atomic checks them, before any write
        plan_new_views(store.list_views(ctx.pid, KIND, None), KIND, copy.deepcopy(new_views),
                       ctx.user.upn, datetime.now().astimezone(),
                       require_no_shared=not existing, used_ids=set())
    except ViewsExist:
        return _err("views_exist", 409)
    except DuplicateName:
        return _err("duplicate_name", 409)
    except ValueError as e:
        return _bad(str(e))
    if tags_value is not None:
        saved = _save_settings(store, ctx, "tags", tags_value, doc["version"])
        if isinstance(saved, JSONResponse):
            return saved
        cctx = ctx.runtime.views.condition_context()  # knows the new tag set
    detail = {"preset": body["preset"], "count": len(views),
              "tagSet": tag_set["id"] if tag_set else None}
    try:
        rows = store.create_views_atomic(ctx.pid, KIND, new_views, ctx.user.upn,
                                         require_no_shared=not existing, starter=detail)
    except ViewsExist:
        return _err("views_exist", 409)
    except ViewIdUsed:
        return _err("view_id_used", 409)
    except DuplicateName:
        return _err("duplicate_name", 409)
    return _json({"views": [_view_json(r, ctx, cctx) for r in rows], "notices": notices}, 201)


def _rebuild_increment_rules(store, ctx: ProjectCtx, body) -> JSONResponse:
    """`POST /views/increment-rules`: the flagged increment starter views (`GET /views`
    `rulesWithoutIncrementField`) get the rule with the project's Increment field, all in one
    `update_views` (versioned, audited `view_updated` each) under the settings lock, plus one
    `increment_rules_rebuilt` audit. Shared decisions are kept, but the new rule reads the
    Increment field too, so its signature differs for every RFI and each kept Accept/Reject is
    shown stale (needs a second look); `decisionsToRecheck` counts them."""
    items = body.get("views") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items or not all(
            isinstance(i, dict) and isinstance(i.get("id"), str) and _is_int(i.get("version"))
            for i in items):
        return _bad("views must be a list of {id, version}")
    if _mode(store, ctx.pid, ctx.project) != "conditions":
        return _err("conditions_not_enabled", 409)
    with waiting_sync_lock(store, ctx.pid, time.sleep, SETTINGS_LOCK_WAIT,
                           SETTINGS_LOCK_RETRY,
                           checkout_timeout=SETTINGS_LOCK_CHECKOUT) as held:
        if held is None:
            return _err("sync_running", 409)
        cctx = ctx.runtime.views.condition_context()
        key = increment_field(cctx.catalog).key
        views = {v["id"]: v for v in store.list_views(ctx.pid, KIND, None)}
        flagged = _without_field(store, ctx.pid, list(views.values()), cctx)
        updates = []
        skipped = []  # views whose tag set has more phases than the rule with the field holds
        recheck = 0
        for item in items:
            view = views.get(item["id"])
            if view is None or item["id"] not in flagged or view["version"] != item["version"]:
                return _err("view_changed", 409)
            ts, n = flagged[item["id"]]
            try:  # capacity first: one view that can't take the field never blocks the rest
                presets.increment_base_filter(n, key, ts)
                rule = presets.LabelRule(ts["id"], n, presets.LABEL_PLACES, key).to_json()
            except ValueError:
                skipped.append({"id": view["id"], "name": view["name"]})
                continue
            recheck += _decisions_to_recheck(store, ctx.pid, item["id"])
            updates.append((item["id"], {"base_filter": rule}, item["version"]))
        if not updates:
            return _err("too_many_increments", 422, message=_too_many_notice(len(skipped)),
                        views=skipped)
        try:
            rows = store.update_views(ctx.pid, updates, ctx.user.upn)
        except (StaleView, KeyError, ValueError):
            return _err("view_changed", 409)
        store.add_audit(ctx.pid, ctx.user.upn, "increment_rules_rebuilt",
                        {"count": len(rows), "fieldKey": key, "decisionsToRecheck": recheck})
    out = {"views": [_view_json(r, ctx, cctx) for r in rows], "decisionsToRecheck": recheck}
    if skipped:
        out["skipped"] = skipped
        out["message"] = _too_many_notice(len(skipped))
    return _json(out)


def _stale_view(view: dict, ctx: ProjectCtx, cctx: ConditionContext) -> JSONResponse:
    if view["visibility"] != "shared" and view.get("owner_key") != _me(ctx):
        raise NotFound()
    return _err("stale_view", 409, view=_view_json(view, ctx, cctx))


def _rederive_counts(out: dict | None) -> dict:
    return {k: int((out or {}).get(k, 0)) for k in REDERIVE_KEYS}


def _save_kind_settings(store, ctx: ProjectCtx, kind: str, key: str, value,
                        expected_version: int, *, rederive: dict | None = None,
                        audit: tuple[str, dict] | None = None
                        ) -> tuple[int, dict, str | None] | JSONResponse:
    """Write a non-RFI kind's settings document and re-derive its stored items, under the
    KIND's sync lock (class 4 for submittals; never the RFI lock, so a running RFI sync never
    blocks it, and a running submittal sync never interleaves with it), waiting up to
    `SUBMITTAL_SETTINGS_LOCK_WAIT` (busy -> 409 `sync_running`, nothing written). The
    re-derive is store only (`apply_rules(kind=...)`, NYA's parties from the store). `audit`:
    `(action, detail)` written instead of the key's own row (one row per save). Returns
    (version, counts, warning) or the error response."""
    warning = None
    with sync_core.waiting_sync_lock(store, ctx.pid, lambda sec: _settings_sleep(sec),
                                     SUBMITTAL_SETTINGS_LOCK_WAIT,
                                     SUBMITTAL_SETTINGS_LOCK_RETRY, kind=kind,
                                     checkout_timeout=SETTINGS_LOCK_CHECKOUT) as held:
        if held is None:
            return _err("sync_running", 409)
        try:
            if audit is None:
                version = store.put_settings_doc(ctx.pid, key, value, expected_version,
                                                 ctx.user.upn)
            else:
                version = store.put_settings_docs(ctx.pid, [(key, value, expected_version)],
                                                  ctx.user.upn, audit=audit)[0]
        except StaleSettings as e:
            return _stale_kind_settings(store, ctx.pid, key, kind, e)
        except KeyError:
            raise NotFound() from None
        try:
            counts = _rederive_counts(cproject.apply_rules(
                store, ctx.pid, rederive_limit=None, kind=kind, **(rederive or {})))
        except Exception:  # noqa: BLE001 - the save stands; the next sync re-derives
            logger.warning("project %s: %s rules not applied after the %s save", ctx.pid,
                           kind, key, exc_info=True)
            counts, warning = _rederive_counts(None), "rules_not_applied"
    if warning is not None:
        try:
            ctx.runtime.kinds[kind].sync.start_soon("incremental", trigger="after_rules")
        except Exception:  # noqa: BLE001 - the next scheduled sync re-derives
            logger.warning("project %s: %s sync after the %s save not started", ctx.pid,
                           kind, key, exc_info=True)
    return version, counts, warning


def _stale_kind_settings(store, pid: str, key: str, kind: str, e: StaleSettings
                         ) -> JSONResponse:
    if key == NYA_PARTIES_KEY:
        return _err("stale_settings", 409, version=e.version)
    name = "scope" if key.startswith("scope:") else "tags"
    return _err("stale_settings", 409, version=e.version,
                value=_settings_value(name, store, pid, e.value, stored=True, kind=kind))


def _save_settings(store, ctx: ProjectCtx, name: str, value, expected_version: int,
                   kind: str = KIND) -> dict | JSONResponse:
    """Write a checked settings document (`_check_settings`) and apply the rules. R7: under
    the project's sync lock (waiting up to SETTINGS_LOCK_WAIT; busy -> 409 `sync_running`),
    write -> re-derive -> regroup -> rescope, so a save never interleaves with a sync (each of
    these settings feeds the rule hashes). Returns the PUT body `{version, value[, warning]}`
    or the error response (nothing written). Another kind: `_save_kind_settings` (its own
    lock and re-derive; the counts are in the body)."""
    if kind != KIND:
        got = _save_kind_settings(store, ctx, kind, _settings_key(name, kind), value,
                                  expected_version)
        if isinstance(got, JSONResponse):
            return got
        version, counts, warning = got
        out = {"version": version,
               "value": _settings_value(name, store, ctx.pid, value, stored=True, kind=kind),
               **counts}
        if warning is not None:
            out["warning"] = warning
        return out
    key = SETTINGS_ROUTES[name]
    warning = None
    with waiting_sync_lock(store, ctx.pid, time.sleep, SETTINGS_LOCK_WAIT,
                           SETTINGS_LOCK_RETRY,
                           checkout_timeout=SETTINGS_LOCK_CHECKOUT) as held:
        if held is None:
            return _err("sync_running", 409)
        try:
            version = store.put_settings_doc(ctx.pid, key, value, expected_version,
                                             ctx.user.upn)
        except StaleSettings as e:
            return _err("stale_settings", 409, version=e.version,
                        value=_settings_value(name, store, ctx.pid, e.value, stored=True))
        except KeyError:
            raise NotFound() from None
        try:
            cproject.apply_rules(store, ctx.pid, rederive_limit=None)
        except Exception:  # noqa: BLE001 - the save stands; views show stale, sync retries
            logger.warning("project %s: rules not applied after %s save", ctx.pid, name,
                           exc_info=True)
            warning = "rules_not_applied"
    if warning is not None:
        try:
            ctx.runtime.sync.start_soon("incremental", trigger="after_rules")
        except Exception:  # noqa: BLE001 - the next scheduled sync applies them
            logger.warning("project %s: sync after %s save not started", ctx.pid, name,
                           exc_info=True)
    out = {"version": version, "value": _settings_value(name, store, ctx.pid, value, stored=True)}
    if warning is not None:
        out["warning"] = warning
    return out


def _settings_kind(name: str, kind, project) -> str | JSONResponse:
    got = _kind_of_request(kind, project)
    if isinstance(got, str) and got != KIND and name not in KIND_SETTINGS:
        raise NotFound()  # e.g. the received definition: RFI-only
    return got


def _tag_moves(store, ctx: ProjectCtx, cctx: ConditionContext, value: list
               ) -> dict | JSONResponse:
    """The Tags save preview (`cproject.tag_set_moves`) over the project's shared views and
    the RFIs in scope NYA took part in; a view that can't use the new tag sets -> 422
    `invalid_tag_set` naming it (nothing saved). A label outside the old range (e.g. INC 8
    in a 1-6 set) is read once the range is widened, so such RFIs count as moves."""
    new_ctx = replace(cctx, tag_sets={ts["id"]: TagSet.from_json(ts) for ts in value or []})
    views = [v for v in store.list_views(ctx.pid, KIND, None) if v["visibility"] == "shared"]
    if not views:
        return {"rfis": 0, "views": 0, "moves": []}
    old_rows = {r.data["id"]: r.data for r in ctx.runtime.views.try_scope(cctx, ctx.user)[0]}
    # the scope can name tags too: RFIs entering or leaving it with the new tag sets move
    new_scope = cproject.scope_predicate(store, ctx.pid, new_ctx)
    if isinstance(new_scope, CompileError):  # served from the stored rows either way
        new_rows = old_rows
    else:
        new_rows = {r.data["id"]: r.data for r in
                    cproject.live_scope_rows(store, ctx.pid, new_ctx, scope=new_scope)[0]}
    rows = list({**new_rows, **old_rows}.values())
    try:
        return cproject.tag_set_moves(views, rows, cctx, new_ctx,
                                      in_old=lambda d: d["id"] in old_rows,
                                      in_new=lambda d: d["id"] in new_rows)
    except cproject.TagSetMoveError as e:
        return _err("invalid_tag_set", 422,
                    messages=[f"{e.view}: {e.message}" if e.view else e.message])


def _add_settings_routes(app: FastAPI, name: str) -> None:
    path = f"/api/projects/{{pid}}/settings/{name}"

    def get_settings(request: Request, kind: str = KIND,
                     ctx: ProjectCtx = Depends(project_access("view"))):
        kind = _settings_kind(name, kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = request.app.state.store
        doc = store.get_settings_doc(ctx.pid, _settings_key(name, kind))
        return _json({"version": doc["version"],
                      "value": _settings_value(name, store, ctx.pid, kind=kind)})

    def put_settings(request: Request, body: Any = Body(None), kind: str = KIND,
                     ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _settings_kind(name, kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if not isinstance(body, dict) or not _is_int(body.get("version")) or "value" not in body:
            return _bad("version and value are required")
        store = request.app.state.store
        if _mode(store, ctx.pid, ctx.project) != "conditions":
            return _err("conditions_not_enabled", 409)
        if too_deep(body["value"]):
            return _invalid([TOO_DEEP])
        cctx = _cctx(ctx, store, kind)
        value, error = _check_settings(name, copy.deepcopy(body["value"]), store, ctx.pid, cctx)
        if error is not None:
            return error
        moves = None
        if name == "tags" and kind == KIND:
            moves = _tag_moves(store, ctx, cctx, value)
            if isinstance(moves, JSONResponse):
                return moves
            if moves["rfis"] and body.get("confirm") is not True:
                return _err("moves_pending", 409, **moves)
        out = _save_settings(store, ctx, name, value, body["version"], kind)
        if isinstance(out, JSONResponse):
            return out
        if moves is not None and moves["rfis"]:
            store.add_audit(ctx.pid, ctx.user.upn, "tag_set_moves_confirmed",
                            {"rfis": moves["rfis"], "views": moves["views"]})
            out["moved"] = {"rfis": moves["rfis"], "views": moves["views"]}
        return _json(out)

    get_settings.__name__ = f"get_settings_{name}"
    put_settings.__name__ = f"put_settings_{name}"
    app.get(path)(get_settings)
    app.put(path)(put_settings)


# ====================================================================== other kinds: Try it

KIND_TRY_TARGETS = ("filter", "scope", "base")


# the table row a Try it example names (engine data keeps the record's submittal id)
_ROW_KEY, _ROW_LABEL = "_rowKey", "_revisionLabel"


def _kind_example(data: dict, why: str) -> dict:
    out = {"id": data.get(_ROW_KEY) or data.get("id"), "number": data.get("number"),
           "title": data.get("title"), "why": why}
    if data.get(_ROW_LABEL):
        out["revisionLabel"] = data[_ROW_LABEL]
    return out


def _kind_examples(rows: list[dict], why: Callable[[dict], str]) -> list[dict]:
    """At most MAX_EXAMPLES rows, highest item number first (then newest revision)."""
    top = sorted(rows, key=lambda d: (str(d.get("number") or ""), d.get("revision") or 0),
                 reverse=True)[:MAX_EXAMPLES]
    return [_kind_example(d, why(d)) for d in top]


def _kind_rows(store, pid: str, cctx: ConditionContext, *, table: bool = False
               ) -> list[tuple[Any, dict]]:
    """Every stored, live, not-ignored submittal with its engine data (ages such as "days
    held" counted to the condition context's Pacific date, as a view request does).
    `table`: one row per revision row (its own values, the row key and label in the data
    under `_rowKey` / `_revisionLabel`), else one per submittal (item-level)."""
    from backend import review_time
    from backend.submittal_revisions import submittal_revision_label
    from backend.submittal_rows import SubmittalNames, engine_data

    names = SubmittalNames.from_store(store, pid, today=cctx.now_pt.astimezone(PT).date())
    names = dataclasses.replace(names,
                                review_days=review_time.read(store, pid, SUBMITTAL).days)
    if not table:
        rows = [r for r in store.item_rows_live(pid, SUBMITTAL) if not r.item.ignored]
        return [(r, engine_data(r, names)) for r in rows]
    rows = [r for _, r, _ in store.item_rows_versioned(pid, SUBMITTAL, None).values()]
    rows = [r for r in rows if r.item.deleted_at is None and not r.rev_ignored]
    out = []
    for r in rows:
        data = engine_data(r, names)
        data[_ROW_KEY] = r.row_key
        data[_ROW_LABEL] = submittal_revision_label(r.item.number, r.revision_no)
        out.append((r, data))
    return out


def _try_kind(store, ctx: ProjectCtx, body: dict, kind: str, t0: float) -> JSONResponse:
    """Try it for a non-RFI kind over its stored items (never a source): `scope` over every
    live item, `filter` / `base` over the items NYA took part in that are in the saved scope.
    The received definition is RFI-only (400)."""
    target = body.get("target")
    if target not in KIND_TRY_TARGETS:
        return _bad("unknown target")
    if target == "scope" and not allowed(ctx.access, "edit_settings"):
        raise Forbidden()
    if too_deep(body):
        out = _failed([TOO_DEEP])
    else:
        cctx = _cctx(ctx, store, kind)
        # scope: one per submittal (current data); filter / base: the revision rows NYA took
        # part in (each row's own mark), in the saved scope
        rows = _kind_rows(store, ctx.pid, cctx, table=target != "scope")
        if target != "scope":
            rows = [(r, d) for r, d in rows
                    if r.item.in_scope and r.rev_nya_first_seen_at is not None]
        data = [d for _, d in rows]
        if target == "base":
            out = _try_kind_base(body, kind, cctx, data)
        else:
            out = _try_kind_condition(body, kind, cctx, target, rows, data)
    out["durationMs"] = round((time.perf_counter() - t0) * 1000.0, 1)
    return _json(out)


def _try_kind_condition(body: dict, kind: str, cctx: ConditionContext, target: str,
                        rows: list, data: list[dict]) -> dict:
    cond = body.get("condition")
    cond = _full(cond, kind) if isinstance(cond, dict) else cond
    if isinstance(cond, dict) and cond.get("kind", kind) != kind:
        return _failed([CONDITION_OTHER_KIND])
    if target == "scope":
        checked, error = _check_kind_scope(cond, kind, cctx)
        if error is not None:
            return _failed(json.loads(error.body).get("messages") or [])
        cond = checked
    compiled = compile_condition(cond, cctx)
    if isinstance(compiled, CompileError):
        return _failed(compiled.messages)
    matched = [d for d in data if compiled.matches(d)]
    out = {"count": len(matched),
           "examples": _kind_examples(matched, lambda d: _reason(compiled, d, ALL_IN_SCOPE)),
           "errors": []}
    if target == "scope":
        saved = {r.item.id for r, _ in rows if r.item.in_scope}
        ids = {d["id"] for d in matched}
        out["delta"] = {"added": len(ids - saved), "removed": len(saved - ids)}
    return out


def _try_kind_base(body: dict, kind: str, cctx: ConditionContext, data: list[dict]) -> dict:
    base_def = body.get("baseFilter")
    for cond in presets.base_conditions(base_def):
        if cond.get("kind", kind) != kind:
            return _failed([CONDITION_OTHER_KIND])
    base = compile_base(base_def, cctx)
    if isinstance(base, CompileError):
        return _failed(base.messages)
    def key(d: dict):
        return d.get(_ROW_KEY) or d["id"]

    where = {key(d): base.bucket(d) for d in data}
    matched = [d for d in data if where[key(d)] is not None]

    def why(d: dict) -> str:
        if where[key(d)] == "include":
            return f"Included: {_reason(base.include, d, ALL_IN_SCOPE)}"
        return f"To review: {_reason(base.review, d, ALL_IN_SCOPE)}"

    items = sum(1 for d in matched if where[key(d)] == "include")
    return {"count": len(matched), "counts": {"items": items, "review": len(matched) - items},
            "examples": _kind_examples(matched, why), "errors": []}


# ====================================================================== NYA parties

_REF = re.compile(r"^(\d{1,6})\.([0-9a-f]{12})$")


def _nya_parties_kind(kind, project) -> str | JSONResponse:
    """The picker is submittal-only: an unknown kind -> 400, `rfi` -> 404 (the RFI account
    is NYA), a kind not switched on -> 404 `kind_not_enabled`."""
    got = _kind_of_request(kind, project)
    if isinstance(got, str) and got != SUBMITTAL:
        raise NotFound()
    return got


def _build_party_names(store, pid: str) -> tuple[list[dict], str, dict]:
    """(options, options version, (kind, id) -> shown name) from stored data only: one read
    of every stored submittal + derived row (shared by the names and the options)."""
    from backend.submittal_rows import SubmittalNames, _stored_parties

    rows = store.submittal_rederive_rows(pid)
    names = SubmittalNames.from_store(store, pid, parties=_stored_parties(rows))
    options, version = submittal_parties.party_options(store, pid, names.name, rows=rows)
    return options, version, {o["key"]: o["name"] for o in options}


# The NYA-parties picker options per (store, project, submittal view generation): building
# them reads every stored submittal (~12 MB on 3k submittals, ~1.5 s), so the setup page's
# burst must not pay that per request. Everything they read is a submittal view input
# (`submittals`, `submittal_derived`, `submittal_revisions`, `people`, `submittal_lookups`,
# `item_kind_state` (account parties) and the `:submittal` config keys, incl.
# `nya_parties:submittal`), so the generation moves with any change of them. Single flight,
# one entry per (store, project) (`_HealthCache`); never mutated by callers.
PARTY_OPTIONS = _HealthCache()


def _party_names(store, pid: str, *, fresh: bool = False) -> tuple[list[dict], str, dict]:
    """`_build_party_names`, cached per submittal view generation. `fresh`: the generation
    is read now (a save validating refs, or reading back what it just wrote), else reused
    for `GENERATION_TTL_SECONDS` (this process's own writes forget it at once)."""
    ttl = 0.0 if fresh else GENERATION_TTL_SECONDS
    gen = GENERATIONS.get(store, store, pid, ttl, kind=SUBMITTAL)
    return PARTY_OPTIONS.get((id(store), (pid, "nya_parties"), gen),
                             lambda: _build_party_names(store, pid), store)


def _party_name(key: tuple[str, str], shown: dict) -> str:
    return shown.get(key) or {"company": "Unnamed company", "role": "Unnamed role",
                              "user": "Unnamed person"}.get(key[0], "Unnamed")


def _parties_doc(store, pid: str, *, fresh: bool = False) -> dict:
    """The picker: the saved setup parties (names; a `ref` when still an option), the options
    from stored parties (names, seen-with users, example numbers; never a raw id) and whether
    the last sync could tell NYA's own company / role."""
    doc = store.get_settings_doc(pid, NYA_PARTIES_KEY)
    shared = _shared_nya_doc(store, pid)
    if shared is not None:  # moved: the shared "What counts as NYA" picks, read only
        doc = {"version": shared["version"],
               "value": [{"kind": p["kind"], "id": p["id"]} for p in shared["value"]["picks"]]}
    options, version, shown = _party_names(store, pid, fresh=fresh)
    refs = {o["key"]: f"{i}.{version}" for i, o in enumerate(options)}
    current = sorted(submittal_parties.normalize_setup(doc.get("value")),
                     key=lambda k: (k[0], _party_name(k, shown).casefold(), k[1]))
    return {
        "version": doc["version"],
        "parties": [{"name": _party_name(k, shown), "ref": refs.get(k)} for k in current],
        # `kind`: the party kind (company / role / user) the option is keyed by in
        # `submittal_parties.party_options` (key = (kind, id)); the picker's kind chips
        "options": [{"ref": refs[o["key"]], "kind": o["key"][0], "name": o["name"],
                     "seenWith": o["seenWith"], "examples": o["examples"]} for o in options],
        "companyKnown": submittal_parties.stored_company_role_known(store, pid),
        "movedToShared": shared is not None,
    }


def _shared_nya_doc(store, pid: str) -> dict | None:
    """The saved shared "What counts as NYA" document (`{version, value}`), or None while it
    was never saved (the old submittal routes still work then). An unusable one counts as
    saved (the old routes stay closed) with no picks."""
    stored = nya_parties.stored_doc(store, pid)
    if stored.get("value") is None:
        return None
    try:
        value = nya_parties.check_doc(stored["value"])
    except nya_parties.BadDoc:
        value = {"picks": []}
    return {"version": stored["version"], "value": value}


def _resolve_refs(store, pid: str, refs, *, fresh: bool = False):
    """Picker refs -> (party keys, shown names). A malformed ref or an index out of range ->
    422; refs of another options version -> 409 `stale_options` (the options changed)."""
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        return _err("invalid_parties", 422)
    parsed = [_REF.match(r) for r in refs]
    if any(m is None for m in parsed):
        return _err("invalid_parties", 422)
    options, version, shown = _party_names(store, pid, fresh=fresh)
    if any(m.group(2) != version for m in parsed):
        return _err("stale_options", 409)
    keys: list[tuple[str, str]] = []
    for m in parsed:
        i = int(m.group(1))
        if i >= len(options):
            return _err("invalid_parties", 422)
        if options[i]["key"] not in keys:
            keys.append(options[i]["key"])
    return keys, shown


def _add_review_days_routes(app: FastAPI) -> None:
    """The NYA review time of a kind (`?kind=rfi|submittal`, default RFI; `review_time`):
    days after "Received by NYA" for the "NYA due (calculated)" date (and the RFIs' INC 3 log due
    column). GET answers `{days, unit, saved}` (+ `reviewBusinessDays` for submittals); PUT
    `{days, unit?: "business"}` (or the older `{reviewBusinessDays}`), business days only,
    1..90, else 422 `bad_review_days`; audited `review_time_set` when the stored value
    changes. A submittal save also writes the old `review_business_days:submittal` key
    (the previous release reads it during a deploy). Computed on read: a save is a plain
    config write (nothing re-derived, no sync lock); only that kind's view context moves."""
    from backend import review_time

    path = "/api/projects/{pid}/settings/review-days"

    @app.get(path)
    def get_review_days(request: Request, kind: str = KIND,
                        ctx: ProjectCtx = Depends(project_access("view"))):
        kind = _kind_of_request(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = request.app.state.store
        return _json(review_time.to_json(kind, review_time.read(store, ctx.pid, kind)))

    @app.put(path)
    def put_review_days(request: Request, body: Any = Body(None), kind: str = KIND,
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _kind_of_request(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        days = review_time.parse_body(body)
        if days is None:
            return _err("bad_review_days", 422)
        store = request.app.state.store
        before = review_time.read(store, ctx.pid, kind)
        value = review_time.stored_value(days)
        if store.get_config(ctx.pid, review_time.config_key(kind)) != value:
            store.set_config(ctx.pid, review_time.config_key(kind), value)
            store.add_audit(ctx.pid, ctx.user.upn, "review_time_set", {
                "itemKind": kind,
                "before": {"days": before.days, "unit": before.unit, "saved": before.saved},
                "after": value})
        if (kind == SUBMITTAL
                and store.get_config(ctx.pid, review_time.LEGACY_SUBMITTAL_KEY) != days):
            store.set_config(ctx.pid, review_time.LEGACY_SUBMITTAL_KEY, days)
        return _json(review_time.to_json(kind, review_time.read(store, ctx.pid, kind)))

    over = "/api/projects/{pid}/settings/overdue-by"

    def _overdue_json(store, pid: str) -> dict:
        raw = store.get_config(pid, review_time.OVERDUE_BY_KEY)
        return {"overdueBy": review_time.overdue_by(raw), "saved": raw in review_time.OVERDUE_BY}

    @app.get(over)
    def get_overdue_by(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """Which due date "overdue" counts against (the dashboard, the "Engr" tally):
        `{overdueBy: "review_time" | "acc", saved}`; unset = "acc" (`review_time`)."""
        return _json(_overdue_json(request.app.state.store, ctx.pid))

    @app.put(over)
    def put_overdue_by(request: Request, body: Any = Body(None),
                       ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """`{overdueBy: "review_time" | "acc"}`, else 422 `bad_overdue_by`; audited
        `overdue_by_set` when it changes. A plain config write (an RFI view context input:
        the dashboard and the tally count again; nothing re-derived)."""
        value = body.get("overdueBy") if isinstance(body, dict) else None
        if value not in review_time.OVERDUE_BY:
            return _err("bad_overdue_by", 422)
        store = request.app.state.store
        raw = store.get_config(ctx.pid, review_time.OVERDUE_BY_KEY)
        if raw != value:
            store.set_config(ctx.pid, review_time.OVERDUE_BY_KEY, value)
            store.add_audit(ctx.pid, ctx.user.upn, "overdue_by_set",
                            {"before": review_time.overdue_by(raw), "after": value})
        return _json(_overdue_json(store, ctx.pid))


def _add_nya_parties_routes(app: FastAPI) -> None:
    _add_shared_nya_routes(app)
    path = "/api/projects/{pid}/settings/nya-parties"

    @app.get(path)
    def get_nya_parties(request: Request, kind: str = KIND,
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _nya_parties_kind(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        return _json(_parties_doc(request.app.state.store, ctx.pid))

    @app.get(path + "/preview")
    def preview_nya_parties(request: Request, kind: str = KIND, refs: str = "",
                            ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _nya_parties_kind(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = request.app.state.store
        if _shared_nya_doc(store, ctx.pid) is not None:
            return _err("moved_to_shared", 409)
        got = _resolve_refs(store, ctx.pid, [r for r in refs.split(",") if r])
        if isinstance(got, JSONResponse):
            return got
        keys, _ = got
        before = submittal_parties.setup_parties(store, ctx.pid)
        after = frozenset(keys)
        counts = cproject.apply_rules(store, ctx.pid, rederive_limit=None, kind=kind,
                                      setup=[list(k) for k in after],
                                      removed_setup=before - after, dry_run=True)
        return _json(_rederive_counts(counts))

    @app.put(path)
    def put_nya_parties(request: Request, body: Any = Body(None), kind: str = KIND,
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = _nya_parties_kind(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if not isinstance(body, dict) or not _is_int(body.get("version")):
            return _bad("version and refs are required")
        store = request.app.state.store
        if _shared_nya_doc(store, ctx.pid) is not None:
            return _err("moved_to_shared", 409)
        got = _resolve_refs(store, ctx.pid, body.get("refs"), fresh=True)
        if isinstance(got, JSONResponse):
            return got
        keys, shown = got
        before = submittal_parties.setup_parties(store, ctx.pid)
        after = frozenset(keys)
        value = [{"kind": k, "id": i} for k, i in sorted(after)]

        def named(ks) -> list[str]:
            return sorted((_party_name(k, shown) for k in ks), key=str.casefold)

        # one audit row per save (the settings write's own, with the names)
        saved = _save_kind_settings(store, ctx, kind, NYA_PARTIES_KEY, value, body["version"],
                                    rederive={"removed_setup": before - after},
                                    audit=("nya_parties_updated", {
                                        "before": [{"kind": k, "id": i}
                                                   for k, i in sorted(before)],
                                        "after": value, "addedNames": named(after - before),
                                        "removedNames": named(before - after)}))
        if isinstance(saved, JSONResponse):
            return saved
        version, counts, warning = saved
        forget_generation(ctx.pid)  # the read-back below sees the new value (fresh)
        out = {"version": version, "parties": _parties_doc(store, ctx.pid, fresh=True)["parties"],
               **counts}
        if warning is not None:
            out["warning"] = warning
        return _json(out)


def _add_shared_nya_routes(app: FastAPI) -> None:
    """"What counts as NYA" (`backend/nya_settings.py`), shared by RFIs and submittals:
    GET the setting, POST `/preview` with a proposed `{doc}` (nothing written), PUT
    `{version, doc, previewHash}` (409 `preview_stale` / `stale_settings` / `sync_running`,
    422 `bad_settings`). PM / Admin (`edit_settings`)."""
    from backend import nya_settings

    path = "/api/projects/{pid}/settings/nya"

    def refused(e: "nya_settings.Refused") -> JSONResponse:
        return _err(e.code, e.status, **({"detail": e.message} if e.message != e.code else {}))

    @app.get(path)
    def get_shared_nya(request: Request,
                       ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        return _json(nya_settings.current(request.app.state.store, ctx.pid))

    @app.post(path + "/preview")
    def preview_shared_nya(request: Request, body: Any = Body(None),
                           ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        if not isinstance(body, dict) or not isinstance(body.get("doc"), dict):
            return _bad("doc is required")
        try:
            return _json(nya_settings.preview(request.app.state.store, ctx.pid, body["doc"]))
        except nya_settings.Refused as e:
            return refused(e)

    @app.put(path)
    def put_shared_nya(request: Request, body: Any = Body(None),
                       ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        if (not isinstance(body, dict) or not isinstance(body.get("doc"), dict)
                or not _is_int(body.get("version"))
                or not isinstance(body.get("previewHash"), str)):
            return _bad("version, doc and previewHash are required")
        store = request.app.state.store
        try:
            out = nya_settings.apply(store, ctx.pid, body["doc"], version=body["version"],
                                     preview_hash=body["previewHash"], by=ctx.user.upn,
                                     sleep=lambda sec: _settings_sleep(sec))
        except nya_settings.Refused as e:
            return refused(e)
        forget_generation(ctx.pid)
        return _json({**out, "setting": nya_settings.current(store, ctx.pid)})
