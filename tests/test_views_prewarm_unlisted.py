"""The "RFIs in no view" notice (`ViewService.unlisted_rfis`) through the background pre-warm:
the pass over a project's entry point computes it (once, under the pass's build slot), the
request then reads `UNLISTED_CACHE`, a new view generation is a miss again, a recent
(non-entry) group never computes it, and `VIEW_PREWARM=0` turns it off with the pre-warm."""
from __future__ import annotations

import pytest

from backend import views as views_mod
from backend.views import GroupPrewarmer, ViewService
from tests.test_views_cache import _small_store
from tests.test_views_conditions import ALICE, P


@pytest.fixture(autouse=True)
def _fresh_caches():
    for cache in (views_mod.GROUP_CACHE, views_mod.UNLISTED_CACHE, views_mod.GENERATIONS):
        cache.clear()
    yield
    for cache in (views_mod.GROUP_CACHE, views_mod.UNLISTED_CACHE, views_mod.GENERATIONS):
        cache.clear()


def _spy(monkeypatch) -> list[str]:
    """Records the generation of every real `_unlisted` computation."""
    computed: list[str] = []
    real = ViewService._unlisted

    def wrapped(self, gen):
        computed.append(gen)
        return real(self, gen)
    monkeypatch.setattr(ViewService, "_unlisted", wrapped)
    return computed


def _write(store):
    """A sync-like RFI write: moves the view generation."""
    rid = next(r.data["id"] for r in store.view_rows(P, None))
    data = store.get_rfi(P, rid).data
    store.upsert_detail_rows(P, [{**data, "title": data["title"] + " (edited)"}])
    views_mod.GENERATIONS.clear()


def test_entry_point_pass_computes_it_and_the_request_hits(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, persist=False)
    svc = ViewService(store, P, prewarm=pw)
    pw.register(svc)
    computed = _spy(monkeypatch)
    assert pw.kick(P)
    assert pw.wait_idle(P)
    assert len(computed) == 1  # the pass computed it, once
    expected = ViewService(store, P)._unlisted(computed[0])
    got = svc.unlisted_rfis()
    assert len(computed) == 2  # only the line above: the request itself was a cache hit
    assert got == expected  # what the check returns is unchanged


def test_a_new_generation_is_a_miss_then_the_next_pass_warms_it(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, persist=False)
    svc = ViewService(store, P, prewarm=pw)
    pw.register(svc)
    computed = _spy(monkeypatch)
    pw.kick(P)
    assert pw.wait_idle(P)
    svc.unlisted_rfis()
    assert len(computed) == 1  # warmed: hit
    _write(store)
    svc.unlisted_rfis()  # no pass ran since the write: computed on the request, as before
    assert len(computed) == 2 and computed[1] != computed[0]
    _write(store)
    pw.kick(P)
    assert pw.wait_idle(P)
    assert len(computed) == 3  # the pass after the write warmed the new generation
    svc.unlisted_rfis()
    assert len(computed) == 3


def test_a_recent_group_alone_never_computes_it(monkeypatch):
    """Only the entry point carries the managers' notices: a recently requested group of
    another view is rebuilt without them."""
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, persist=False)
    svc = ViewService(store, P, prewarm=pw)  # not registered: no entry point
    svc.get_view_rows("inc-3", ALICE, group="closed")  # noted as a recent group
    computed = _spy(monkeypatch)
    _write(store)
    assert pw.kick(P)
    assert pw.wait_idle(P)
    assert computed == []


def test_view_prewarm_off_leaves_it_to_the_request(monkeypatch):
    from backend.projects import ProjectRegistry
    from tests.fakes import FakeClock, InMemoryStore
    monkeypatch.setenv("VIEW_PREWARM", "0")
    store = InMemoryStore(FakeClock())
    assert ProjectRegistry(object(), store, InMemoryStore()).prewarm is None
    store = _small_store()
    computed = _spy(monkeypatch)
    ViewService(store, P).unlisted_rfis()
    assert len(computed) == 1  # computed on the request, as before
