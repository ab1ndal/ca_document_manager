"""named_fields: the Increment field and its options come from the project's catalog only."""
from __future__ import annotations

from backend.catalog import build_catalog
from backend.named_fields import increment_field
from tests import fixtures as fx

INC8 = "99999999-0000-4000-8000-0000000000c8"  # an option added in ACC (catalog only)


def _catalog(field_name="Increment", options=None):
    opts = dict(fx.INCREMENT_OPTIONS_MAP) if options is None else options
    return build_catalog("p1", "rfi", {
        "version": 1,
        "fields": [{"field_key": fx.INCREMENT_ATTR, "origin": "custom",
                    "name_import": field_name, "value_kind": "options", "hidden": False}],
        "options": [{"field_key": fx.INCREMENT_ATTR, "option_id": oid, "name_import": name,
                     "hidden": False} for oid, name in opts.items()],
    }, {})


def test_increment_field_options_from_catalog():
    """Options are the catalog's named ones: an option added in ACC (INC 8) is named, a
    renamed option reads as the catalog names it (the retired field list no longer wins)."""
    got = increment_field(_catalog(options={**fx.INCREMENT_OPTIONS_MAP, INC8: "INC 8"}))
    assert got.key == fx.INCREMENT_ATTR and got.problem is None
    assert got.options == {**fx.INCREMENT_OPTIONS_MAP, INC8: "INC 8"}
    renamed = {**fx.INCREMENT_OPTIONS_MAP, fx.INCREMENT_OPTIONS[3]: "Increment 3"}
    assert increment_field(_catalog(options=renamed)).options[fx.INCREMENT_OPTIONS[3]] == \
        "Increment 3"


def test_increment_field_unnamed_options_left_out():
    got = increment_field(_catalog(options={}))
    assert got.key == fx.INCREMENT_ATTR and got.options == {}


def test_increment_field_missing_is_a_problem():
    got = increment_field(_catalog(field_name="Phase"))
    assert (got.key, got.options, got.problem) == (None, {}, "missing")
    assert "Increment" in got.warning()
