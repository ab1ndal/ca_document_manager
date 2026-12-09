"""Build `tests/golden/view_presets_rfis.json.gz` (edit-views plan, Task 3) from the LOCAL dev
database copy (`.env.local`, never the live one): every stored RFI of one project, anonymised
as the existing golden fixtures are (synthetic ids and people, the label tags kept, every other
word replaced by a stable fake word of the same length and case), the project's six stored
INC views (their `base_filter` JSON with the field / option / type ids mapped to fake ones),
its RFI tag set and the shared decisions (fake RFI ids; signatures recomputed on the fake data
when the stored one was fresh, else kept stale).

The script refuses an RFI whose label findings (title, type, Increment field, question) differ
after anonymising: the fixture holds the same evidence as the real data. Read only.

    poetry run python scripts/make_view_presets_fixture.py --project <id>
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "tests" / "golden" / "view_presets_rfis.json.gz"
FAKE_FIELD = "00000000-0000-0000-0000-000000000001"  # the label (Increment) field
NYA = "NYAUSER00001"
OTHER = "OTHERUSER0001"
# words the tag grammar reads besides the tag set's word and misspellings (ranges, lists,
# dimensions): kept as they are
KEEP = {"thru", "through", "and", "to", "ft", "in", "inch", "inches", "mm", "cm", "m", "feet",
        "foot", "s", "rev", "seq", "all"}
_CONS, _VOW = "bdgklprsvz", "aeou"  # no letter pair spells a tag, unit or connector


def _fake_id(n: int) -> str:
    """A UUID-shaped id of digits only (`submittals_probe.FAKE_UUID_RE`)."""
    return f"00000000-0000-0000-0000-{n:012d}"


def _fake_word(word: str) -> str:
    h = hashlib.sha256(word.casefold().encode()).digest()
    out = "".join((_CONS if i % 2 == 0 else _VOW)[h[i % len(h)] % (10 if i % 2 == 0 else 4)]
                  for i in range(len(word)))
    if word.isupper() and len(word) > 1:
        return out.upper()
    if word[:1].isupper():
        return out[:1].upper() + out[1:]
    return out


def anonymiser(tag_sets: list[dict]):
    keep = set(KEEP)
    for ts in tag_sets:
        keep.add(str(ts.get("word", "")).casefold())
        keep.update(str(m).casefold() for m in ts.get("misspellings") or ())
    keep |= {k + "s" for k in list(keep)}
    keep |= {"increment", "increments", "inc", "incs", "nc"}

    def anon(text):
        if not isinstance(text, str):
            return text
        text = re.sub(r"[A-Za-z]+", lambda m: m.group(0) if m.group(0).casefold() in keep
                      else _fake_word(m.group(0)), text)
        return text.replace("@", "~")  # "#5 @ 12" (spacing): never an email
    return anon


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    from backend.conditions import presets
    from backend.conditions import project as cp
    from backend import pg_store
    from backend.named_fields import increment_field
    from backend.settings import Settings, is_local_host

    # settings first (loads the env file): refuse a non-local host before any connection is
    # opened, since opening the store runs migrations
    settings = Settings.from_env(require_entra=False)
    if not is_local_host(settings.pg_host):
        print("refused: the local database only", file=sys.stderr)
        return 2
    store, pool = pg_store.open_store(settings)
    try:
        pid = args.project
        ctx = cp.context(store, pid)
        key = increment_field(ctx.catalog).key
        tag_doc = store.get_settings_doc(pid, "tag_sets:rfi")["value"]
        anon = anonymiser(tag_doc)
        views = [v for v in store.list_all_views(pid, "rfi")
                 if re.fullmatch(r"inc-\d+", v["id"]) and v.get("base_filter")]
        rfis = store.list_rfis(pid)

        # ids -> fakes: types, Increment options, RFIs
        types = {}
        type_names = dict(store.get_config(pid, "rfi_types") or {})
        opts = {}
        for r in rfis:
            tid = r.get("rfiTypeId")
            if tid and tid not in types:
                types[tid] = _fake_id(700000 + len(types))
            for a in r.get("customAttributes") or ():
                if a.get("id") == key:
                    for o in a.get("values") or ():
                        if o not in opts:
                            opts[o] = _fake_id(800000 + len(opts))
        field = ctx.catalog.field(key) if key else None
        option_names = {opts[o]: anon(field.option_text(o)) if field else None for o in opts}
        rfi_ids = {r["id"]: _fake_id(500000 + i) for i, r in enumerate(rfis)}

        def fake(r, i):
            nya = any(a.get("id") == (ctx.connection_user_id or "") for a in
                      r.get("assignedTo") or ())
            return {"id": rfi_ids[r["id"]], "customIdentifier": f"{i + 1:05d}",
                    "status": r.get("status"), "title": anon(r.get("title")),
                    "question": anon(r.get("question")),
                    "rfiTypeId": types.get(r.get("rfiTypeId")),
                    "assignedTo": [{"id": NYA if nya else OTHER, "type": "user"}],
                    "customAttributes": [
                        {"id": FAKE_FIELD, "values": [opts[o] for o in a.get("values") or ()]}
                        for a in r.get("customAttributes") or () if a.get("id") == key]}

        def remap(obj):
            s = json.dumps(obj)
            if key:
                s = s.replace(key, FAKE_FIELD)
            for real, f in {**types, **opts}.items():
                s = s.replace(real, f)
            return json.loads(s)

        fakes = [fake(r, i) for i, r in enumerate(rfis)]
        out = {"note": "anonymised local-copy RFIs (scripts/make_view_presets_fixture.py)",
               "tagSets": tag_doc,
               "types": {f: anon(type_names.get(real)) for real, f in types.items()},
               "options": option_names, "views": [], "rfis": fakes}
        # same evidence: label findings per place equal on real and fake data
        from backend.conditions.engine import compile_base
        from backend.conditions.tags import findings_key
        refused = 0
        for v in views:
            rule = presets.match_label(v["base_filter"], tag_doc, key)
            if rule is None:
                continue
            real_c = presets.compile_label(rule, ctx, key)
            fctx = fixture_context(out)
            fake_c = presets.compile_label(rule, fctx, FAKE_FIELD)
            for r, f in zip(rfis, fakes):
                a = [findings_key(x) for x in real_c._found(r)]
                b = [findings_key(x) for x in fake_c._found(f)]
                if a != b:
                    refused += 1
                    print(f"findings differ after anonymising: {f['customIdentifier']}",
                          file=sys.stderr)
            break
        from backend.submittals_probe import fixture_leaks
        leaks = fixture_leaks(json.dumps(out))
        if refused or leaks:
            print(f"refused: {refused} RFIs changed findings; leaks: {leaks}", file=sys.stderr)
            return 1
        fctx = fixture_context(out)
        for v in views:
            raw = remap(v["base_filter"])
            decisions = []
            real_base = compile_base(v["base_filter"], ctx)
            fake_base = compile_base(raw, fctx)
            by_id = {r["id"]: (r, f) for r, f in zip(rfis, fakes)}
            for rid, d in store.get_view_decisions(pid, v["id"]).items():
                if rid not in by_id or d.decision is None:
                    continue
                r, f = by_id[rid]
                fresh = d.signature == real_base.signature(r)
                decisions.append({"rfiId": f["id"], "decision": d.decision,
                                  "signature": fake_base.signature(f) if fresh else "stale"})
            out["views"].append({"id": v["id"], "name": v.get("name"), "baseFilter": raw,
                                 "decisions": decisions})
        Path(args.out).write_bytes(gzip.compress(
            json.dumps(out, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
            mtime=0))
        print(f"{len(fakes)} RFIs, {len(out['views'])} views, "
              f"{sum(len(v['decisions']) for v in out['views'])} decisions -> {args.out}")
        return 0
    finally:
        pool.close()


def fixture_context(doc: dict):
    """The condition context of a fixture document (also used by the golden test)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from backend.catalog import build_catalog
    from backend.conditions import ConditionContext
    from backend.conditions.tags import TagSet
    catalog = build_catalog("p1", "rfi", {
        "version": 1,
        "fields": [{"field_key": FAKE_FIELD, "origin": "custom", "name_manual": "Increment",
                    "value_kind": "options", "hidden": False}],
        "options": [{"field_key": FAKE_FIELD, "option_id": oid, "name_manual": name,
                     "hidden": False} for oid, name in doc["options"].items() if name],
    }, doc["types"])
    return ConditionContext(
        catalog=catalog,
        tag_sets={t["id"]: TagSet.from_json(t) for t in doc["tagSets"]},
        connection_user_id=NYA, people_names={},
        now_pt=datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("America/Los_Angeles")))


if __name__ == "__main__":
    sys.exit(main())
