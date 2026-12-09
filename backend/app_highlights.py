"""Highlight rules API (piece 4): a project's named row highlights, edited in the app.

All routes are under `/api/projects/{pid}` and checked server-side with `project_access`:
`GET /highlight-rules` needs `view`; every write needs `edit_rules`. `kind` (query or body)
defaults to `rfi`; an unknown kind is 400 `bad_request`, a kind the project has not switched on
404 `kind_not_enabled`. Each kind has its own rules (stored with its `item_kind`, compiled
against that kind's condition context). A rule id of another project or kind is 404, like an
unknown one. Try it is piece 3's `POST /conditions/try` with `target: "highlight"` (`edit_rules`).

Writes are validated before the store (name, color, the condition through piece 3's
`validate(..., require_leaf=True)`, a duplicate name): 422 `{error: "invalid_rule", messages}`;
the 31st rule is 422 `{error: "rule_limit", limit}`. A stale `version` is 409
`{error: "stale_rule", rule: <current or null>}`; a reorder that does not list exactly the
stored rules is 409 `{error: "rules_changed", rules}`. Every write is audited by the store in
the same transaction.

Texts (`summary`, `warnings`, `messages`, authors) never contain ids: authors are member
display names (else the stored upn), the legacy import reads as a sentence, and condition
summaries come from piece 3's `describe` (names only).
"""
from __future__ import annotations

import logging
import unicodedata
from dataclasses import replace
from typing import Any

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from backend import item_kinds
from backend.access import allowed
from backend.api_deps import ProjectCtx, iso, project_access
from backend.conditions.model import CompileError, ConditionContext, describe, validate
from backend.errors import DuplicateName, NotFound, RuleLimit, RulesChanged, StaleRule
from backend.highlight_palette import PALETTE
from backend.highlights import KIND, RULE_UNREADABLE, compile_rule
from backend.store import MAX_RULE_NAME_LENGTH, check_rule_color, check_rule_name

__all__ = ["add_highlight_routes"]

logger = logging.getLogger(__name__)

IMPORT_AUTHOR = "import:flags.json"
IMPORT_AUTHOR_TEXT = "Set up from the previous highlight settings"
NAME_MISSING = "Give the rule a name"
NAME_TOO_LONG = f"Use a name of at most {MAX_RULE_NAME_LENGTH} characters"
NAME_CONTROL = "Use a name without control characters"
COLOR_UNKNOWN = "Pick one of the highlight colors"
CONDITION_OTHER_KIND = "This condition is for a different kind of item"
UPDATE_KEYS = ("name", "color", "condition", "enabled")
MAX_VERSION_DIGITS = 18  # a DELETE ?version= longer than this is a 400, never parsed


# ====================================================================== helpers

def _json(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(jsonable_encoder(body), status_code=status)


def _bad(detail: str) -> JSONResponse:
    return _json({"error": "bad_request", "detail": detail}, 400)


def _invalid(messages) -> JSONResponse:
    return _json({"error": "invalid_rule", "messages": list(dict.fromkeys(messages))}, 422)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _name_message(name) -> str | None:
    try:
        check_rule_name(name)
        return None
    except ValueError:
        pass
    text = name.strip() if isinstance(name, str) else ""
    if not text:
        return NAME_MISSING
    if len(text) > MAX_RULE_NAME_LENGTH:
        return NAME_TOO_LONG
    if any(unicodedata.category(c)[0] == "C" for c in text):
        return NAME_CONTROL
    return NAME_MISSING


def _color_message(color) -> str | None:
    try:
        check_rule_color(color)
        return None
    except ValueError:
        return COLOR_UNKNOWN


def _route_kind(kind, project) -> str | JSONResponse:
    """The request's kind: unknown -> 400 `bad_request`; not switched on -> 404
    `kind_not_enabled`."""
    if not isinstance(kind, str) or kind not in item_kinds.ALL_KINDS:
        return _bad("unknown item kind")
    if kind not in item_kinds.enabled_kinds(project or {}):
        return _json({"error": "kind_not_enabled"}, 404)
    return kind


def _context(ctx: ProjectCtx, kind: str, conds: list) -> ConditionContext:
    """The kind's condition context for `conds` (RFI: the views service's, which reads every
    stored RFI only when a rule uses a value-list field). Marked `highlight` (may read
    `model.HIGHLIGHT_KEYS`)."""
    if kind == KIND:
        return replace(ctx.runtime.views.rules_context(conds), highlight=True)
    from backend.conditions import project as cproject
    return replace(cproject.context(ctx.runtime.views.store, ctx.pid, kind=kind),
                   highlight=True)


def _condition_messages(cond, cctx: ConditionContext) -> list[str]:
    if isinstance(cond, dict) and "kind" in cond and cond["kind"] != cctx.kind:
        return [CONDITION_OTHER_KIND]
    return validate(cond, cctx, require_leaf=True)


class _Unreadable:
    """Stands in for the condition context when it could not be built: every rule reads as
    unreadable (`warning`: plain words, or with the error text for Admins), the list still
    loads - as the view does."""

    def __init__(self, warning: str):
        self.warning = warning


def _rules_ctx(ctx: ProjectCtx, rules: list[dict], access=None, kind: str = KIND
               ) -> ConditionContext | _Unreadable | None:
    """One condition context for the request's rules (None when there are none). It reads
    every stored RFI only when a rule uses a value-list field (`ViewService.rules_context`).
    A failure -> `_Unreadable` (raw error text only for Admins, as `public_error`)."""
    if not rules:
        return None
    try:
        return _context(ctx, kind, [r.get("condition") for r in rules])
    except Exception as e:  # noqa: BLE001 - the list loads without summaries, and says so
        logger.warning("highlight rules: no condition context", exc_info=True)
        if access is not None and allowed(access, "connect"):
            return _Unreadable(f"{RULE_UNREADABLE}: {type(e).__name__}: {e}")
        return _Unreadable(RULE_UNREADABLE)


def _summary(cond, cctx: ConditionContext) -> str:
    try:
        return describe(cond, cctx)
    except Exception:  # noqa: BLE001 - a summary never breaks the list
        logger.warning("highlight rule summary failed", exc_info=True)
        return RULE_UNREADABLE


def _warnings(cond, cctx: ConditionContext) -> list[str]:
    """Why the rule can't be checked right now (enabled or not); [] when it compiles."""
    try:
        got = compile_rule(cond, cctx)
    except Exception:  # noqa: BLE001
        logger.warning("highlight rule compile failed", exc_info=True)
        return [RULE_UNREADABLE]
    if isinstance(got, CompileError):
        return list(got.messages) or [RULE_UNREADABLE]
    return []


class _Authors:
    """Stored upn -> display text: member display name, else the upn; the legacy import as a
    sentence. Members are read once, on first use."""

    def __init__(self, store, pid: str):
        self._store, self._pid = store, pid
        self._names: dict[str, str] | None = None

    def __call__(self, upn) -> str:
        if upn == IMPORT_AUTHOR:
            return IMPORT_AUTHOR_TEXT
        text = str(upn or "")
        if self._names is None:
            self._names = {str(m.get("email") or "").strip().lower(): m.get("name") or ""
                           for m in self._store.list_members(self._pid)}
        return self._names.get(text.strip().lower()) or text


def _rule_json(rule: dict, cctx: ConditionContext | _Unreadable, authors: _Authors) -> dict:
    cond = rule.get("condition")
    if isinstance(cctx, _Unreadable):
        summary, warnings = RULE_UNREADABLE, [cctx.warning]
    else:
        summary, warnings = _summary(cond, cctx), _warnings(cond, cctx)
    return {
        "id": rule["id"], "name": rule["name"], "color": rule["color"],
        "enabled": rule["enabled"], "position": rule["position"], "version": rule["version"],
        "condition": cond, "summary": summary, "warnings": warnings,
        "createdBy": authors(rule.get("created_by")), "createdAt": iso(rule.get("created_at")),
        "updatedBy": authors(rule.get("updated_by")), "updatedAt": iso(rule.get("updated_at")),
    }


def _rules_json(store, ctx: ProjectCtx, rules: list[dict], kind: str = KIND) -> list[dict]:
    cctx = _rules_ctx(ctx, rules, ctx.access, kind)
    authors = _Authors(store, ctx.pid)
    return [_rule_json(r, cctx, authors) for r in rules]


def _one_json(store, ctx: ProjectCtx, rule: dict | None,
              cctx: ConditionContext | None = None, kind: str = KIND) -> dict | None:
    if rule is None:
        return None
    if cctx is None:
        cctx = _rules_ctx(ctx, [rule], ctx.access, kind)
    return _rule_json(rule, cctx, _Authors(store, ctx.pid))


def _stale(store, ctx: ProjectCtx, e: StaleRule, kind: str = KIND) -> JSONResponse:
    return _json({"error": "stale_rule",
                  "rule": _one_json(store, ctx, e.current, kind=kind)}, 409)


def _find(store, pid: str, rule_id: str, kind: str = KIND) -> dict | None:
    return next((r for r in store.list_highlight_rules(pid, kind) if r["id"] == rule_id), None)


def _find_any(store, pid: str, rule_id: str) -> dict | None:
    """The rule of any kind (the routes check the rule before the kind, as before)."""
    for kind in item_kinds.ALL_KINDS:
        rule = _find(store, pid, rule_id, kind)
        if rule is not None:
            return rule
    return None


def _check_parts(body: dict, ctx: ProjectCtx, keys, kind: str = KIND
                 ) -> tuple[ConditionContext | None, JSONResponse | None]:
    """Validate the rule parts of `body` among `keys` (missing ones are not checked): a
    malformed `enabled` -> 400; name / color / condition -> 422 with every message. Returns the
    condition context built for the condition (None when it was not given)."""
    if "enabled" in keys and not isinstance(body.get("enabled"), bool):
        return None, _bad("enabled must be true or false")
    messages: list[str] = []
    if "name" in keys:
        messages += [m for m in (_name_message(body.get("name")),) if m]
    if "color" in keys:
        messages += [m for m in (_color_message(body.get("color")),) if m]
    cctx = None
    if "condition" in keys:
        cond = body.get("condition")
        cctx = _context(ctx, kind, [cond])
        messages += _condition_messages(cond, cctx)
    return cctx, (_invalid(messages) if messages else None)


def _duplicate(e: DuplicateName) -> JSONResponse:
    return _invalid([f'Another rule is already called "{e.name}"'])


# ====================================================================== routes

def add_highlight_routes(app: FastAPI) -> None:
    def store_of(request: Request):
        return request.app.state.store

    @app.get("/api/projects/{pid}/highlight-rules")
    def list_highlight_rules(request: Request, kind: str = KIND,
                             ctx: ProjectCtx = Depends(project_access("view"))):
        kind = _route_kind(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        store = store_of(request)
        rules = store.list_highlight_rules(ctx.pid, kind)
        return _json({"rules": _rules_json(store, ctx, rules, kind),
                      "palette": [{"id": cid, "name": name} for cid, name, _ in PALETTE],
                      "canEdit": allowed(ctx.access, "edit_rules")})

    @app.post("/api/projects/{pid}/highlight-rules", status_code=201)
    def create_highlight_rule(request: Request, body: Any = Body(None),
                              ctx: ProjectCtx = Depends(project_access("edit_rules"))):
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        kind = _route_kind(body.get("kind", KIND), ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        body = {"enabled": True, **body}
        cctx, error = _check_parts(body, ctx, UPDATE_KEYS, kind)
        if error is not None:
            return error
        store = store_of(request)
        try:
            row = store.create_highlight_rule(
                ctx.pid, kind, name=body["name"], color=body["color"],
                condition=body["condition"], enabled=body["enabled"], by=ctx.user.upn)
        except DuplicateName as e:
            return _duplicate(e)
        except RuleLimit as e:
            return _json({"error": "rule_limit", "limit": e.limit}, 422)
        except ValueError as e:
            return _bad(str(e))
        return _json(_one_json(store, ctx, row, cctx, kind), 201)

    # declared before /highlight-rules/{rule_id}
    @app.put("/api/projects/{pid}/highlight-rules/order")
    def reorder_highlight_rules(request: Request, body: Any = Body(None),
                                ctx: ProjectCtx = Depends(project_access("edit_rules"))):
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        kind = _route_kind(body.get("kind", KIND), ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        ids = body.get("ids")
        # checked here: the store's planner needs hashable ids (a list inside -> TypeError)
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return _json({"error": "invalid_order"}, 422)
        store = store_of(request)
        try:
            rules = store.reorder_highlight_rules(ctx.pid, kind, ids, by=ctx.user.upn)
        except RulesChanged as e:
            return _json({"error": "rules_changed",
                          "rules": _rules_json(store, ctx, e.current, kind)}, 409)
        return _json({"rules": _rules_json(store, ctx, rules, kind)})

    @app.put("/api/projects/{pid}/highlight-rules/{rule_id}")
    def update_highlight_rule(request: Request, rule_id: str, body: Any = Body(None),
                              ctx: ProjectCtx = Depends(project_access("edit_rules"))):
        store = store_of(request)
        if _find_any(store, ctx.pid, rule_id) is None:
            raise NotFound()
        if not isinstance(body, dict):
            return _bad("expected a JSON object")
        kind = _route_kind(body.get("kind", KIND), ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if _find(store, ctx.pid, rule_id, kind) is None:
            raise NotFound()  # a rule of another kind
        version = body.get("version")
        if not _is_int(version):
            return _bad("version is required")
        keys = [k for k in UPDATE_KEYS if k in body]
        if not keys:
            return _bad("nothing to change")
        cctx, error = _check_parts(body, ctx, keys, kind)
        if error is not None:
            return error
        try:
            row = store.update_highlight_rule(ctx.pid, kind, rule_id, expected_version=version,
                                              by=ctx.user.upn, **{k: body[k] for k in keys})
        except StaleRule as e:
            return _stale(store, ctx, e, kind)
        except KeyError:
            raise NotFound() from None
        except DuplicateName as e:
            return _duplicate(e)
        except ValueError as e:
            return _bad(str(e))
        return _json(_one_json(store, ctx, row, cctx, kind))

    @app.delete("/api/projects/{pid}/highlight-rules/{rule_id}")
    def delete_highlight_rule(request: Request, rule_id: str,
                              version: str | None = Query(None), kind: str = KIND,
                              ctx: ProjectCtx = Depends(project_access("edit_rules"))):
        store = store_of(request)
        if _find_any(store, ctx.pid, rule_id) is None:  # as PUT: unknown rule, then kind
            raise NotFound()
        kind = _route_kind(kind, ctx.project)
        if isinstance(kind, JSONResponse):
            return kind
        if _find(store, ctx.pid, rule_id, kind) is None:
            raise NotFound()
        # parsed here, not by FastAPI, so a bad value gets this API's 400 shape
        text = (version or "").strip()
        if not text:
            return _bad("version is required")
        if not (text.isascii() and text.isdigit() and len(text) <= MAX_VERSION_DIGITS):
            return _bad("version must be a whole number")
        version = int(text)
        try:
            store.delete_highlight_rule(ctx.pid, kind, rule_id, expected_version=version,
                                        by=ctx.user.upn)
        except StaleRule as e:
            return _stale(store, ctx, e, kind)
        except KeyError:
            raise NotFound() from None
        return Response(status_code=204)
