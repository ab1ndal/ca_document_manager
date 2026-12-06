"""Settings added by the people directory plan (Task 2b): the firm list's Entra refresh."""
from __future__ import annotations

import pytest

from backend.settings import Settings
from tests.test_contracts import BASE_ENV, env  # noqa: F401 - fixture

FIRM_KEYS = {"FIRM_DIRECTORY_SOURCE": None, "FIRM_DIRECTORY_REFRESH_HOUR": None,
             "FIRM_EMAIL_DOMAINS": None}


def test_firm_directory_settings_defaults_and_validation(env):  # noqa: F811
    env(**BASE_ENV, **FIRM_KEYS)
    s = Settings.from_env()
    assert (s.firm_directory_source, s.firm_directory_refresh_hour, s.firm_email_domains) == \
        ("off", 5, frozenset())

    env(FIRM_DIRECTORY_SOURCE="Graph", FIRM_DIRECTORY_REFRESH_HOUR="0",
        FIRM_EMAIL_DOMAINS=" NYA-Example.com, @sub.example.org ,,")
    s = Settings.from_env()
    assert s.firm_directory_source == "graph"
    assert s.firm_directory_refresh_hour == 0
    assert s.firm_email_domains == frozenset({"nya-example.com", "sub.example.org"})
    env(FIRM_DIRECTORY_REFRESH_HOUR="23")
    assert Settings.from_env().firm_directory_refresh_hour == 23

    for name, bad in (("FIRM_DIRECTORY_SOURCE", "entra"),
                      ("FIRM_DIRECTORY_REFRESH_HOUR", "24"),
                      ("FIRM_DIRECTORY_REFRESH_HOUR", "-1"),
                      ("FIRM_DIRECTORY_REFRESH_HOUR", "5am"),
                      ("FIRM_EMAIL_DOMAINS", "example.com, not a domain"),
                      ("FIRM_EMAIL_DOMAINS", "localhost")):
        env(**{**FIRM_KEYS, name: bad})
        with pytest.raises(RuntimeError, match=name):
            Settings.from_env()


def test_settings_built_directly_keep_the_defaults():
    """Tests and CLIs that build Settings(...) by hand need no new argument."""
    import dataclasses
    fields = {f.name: f.default for f in dataclasses.fields(Settings)}
    assert fields["firm_directory_source"] == "off"
    assert fields["firm_directory_refresh_hour"] == 5
    assert fields["firm_email_domains"] == frozenset()
