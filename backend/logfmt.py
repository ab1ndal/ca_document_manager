"""Server log format: one JSON line per record (`LOG_FORMAT=json`, the default) or today's
text line (`LOG_FORMAT=text`, the rollback lever: an App Setting, restart, no deploy).

Structured fields go through `extra={"data": {...}}`; the JSON formatter merges them at the
top level (compact separators, so `grep '"mode":"full"'` works), the text formatter appends
them as compact JSON. Every record carries the request id (`rid`) and the sync run id (`run`)
of the context that created it: set by a record factory (not a filter, which would miss
records propagated from child loggers and pytest's caplog handler).

Never logged: query strings, headers, bodies, user names/emails/oids, tokens, ACC bodies.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

LINE_LIMIT = 16384
EXC_LIMIT = 8192
_BASE_KEYS = ("ts", "level", "logger", "msg", "rid", "run", "exc")
TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_factory_installed = False


def _context_factory(original):
    def factory(*args, **kwargs):
        record = original(*args, **kwargs)
        from backend import obs  # lazy: obs imports this module at import time
        record.rid = obs.request_id.get()
        record.run = obs.sync_run.get()
        return record
    factory._cadocmgr_context = True  # type: ignore[attr-defined]
    return factory


def install_record_factory() -> None:
    """Idempotent: wraps the current record factory once so every record gets `rid` / `run`."""
    global _factory_installed
    current = logging.getLogRecordFactory()
    if not getattr(current, "_cadocmgr_context", False):
        logging.setLogRecordFactory(_context_factory(current))
    _factory_installed = True


def _iso(created: float) -> str:
    return datetime.fromtimestamp(created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{int(created * 1000) % 1000:03d}Z"


def _dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), default=str, ensure_ascii=False)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict = {"ts": _iso(record.created), "level": record.levelname,
                     "logger": record.name, "msg": record.getMessage()}
        rid = getattr(record, "rid", None)
        run = getattr(record, "run", None)
        if rid is not None:
            out["rid"] = rid
        if run is not None:
            out["run"] = run
        data = getattr(record, "data", None)
        if isinstance(data, dict):
            for k, v in data.items():
                key = str(k)
                if key in _BASE_KEYS:
                    if out.get(key) == v:
                        continue  # e.g. the request line's rid, already on the record
                    key = f"data_{key}"
                out[key] = v
        if record.exc_info:
            exc = self.formatException(record.exc_info)
            if len(exc) > EXC_LIMIT:
                exc = exc[:EXC_LIMIT]
                out["truncated"] = True
            out["exc"] = exc
        elif record.exc_text:
            out["exc"] = record.exc_text[:EXC_LIMIT]
        line = _dumps(out)
        if len(line) > LINE_LIMIT:
            # keep the base keys, cut the message and drop the payload
            small = {k: out[k] for k in ("ts", "level", "logger", "rid", "run") if k in out}
            small["msg"] = out["msg"][:2000]
            if "exc" in out:
                small["exc"] = out["exc"][:EXC_LIMIT]
            small["truncated"] = True
            line = _dumps(small)
            if len(line) > LINE_LIMIT:  # never: msg + exc are capped below the limit
                small.pop("exc", None)
                line = _dumps(small)
        return line


class TextFormatter(logging.Formatter):
    """Today's text line, plus the record's `data` as compact JSON (sorted keys)."""

    def __init__(self):
        super().__init__(TEXT_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        data = getattr(record, "data", None)
        if isinstance(data, dict):
            payload = json.dumps(data, separators=(",", ":"), sort_keys=True, default=str)
            head, sep, tail = line.partition("\n")  # payload on the message line
            line = f"{head} {payload}{sep}{tail}"
        return line


class _Marker(logging.StreamHandler):
    """The handler `configure` installs (found again by type: configure is idempotent)."""


def configure(fmt: str = "json") -> None:
    """Idempotent root setup: one stdout handler at INFO with the chosen formatter."""
    install_record_factory()
    root = logging.getLogger()
    for h in list(root.handlers):
        if isinstance(h, _Marker):
            root.removeHandler(h)
    handler = _Marker(sys.stdout)
    handler.setFormatter(TextFormatter() if fmt == "text" else JsonFormatter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)


