"""Document sources behind a neutral boundary (submittals plan, Task 5).

`backend.sources.submittals` holds the neutral dataclasses, the `SubmittalSource` protocol and
the only translation of them to stored JSON; `backend.sources.paging` the pure paging check.
Adapters (ACC first: `backend.acc.submittals`) translate a source's payloads into these types;
shared code never sees a source's own ids or enum values (those stay in `data.source.raw`).
"""
