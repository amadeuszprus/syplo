import json
import re
import uuid
from functools import lru_cache

import sourcemap

from .envelopes import clean, obj
from .models import SourceMap


@lru_cache(maxsize=2)
def decode(raw):
    return sourcemap.loads(raw)


def upload(project, body):
    data = obj(json.loads(body))
    debug_id = uuid.UUID(str(data.get("debug_id") or data.get("debugId")))
    mappings = data.get("mappings")
    if (
        data.get("version") != 3
        or not isinstance(mappings, str)
        or not re.fullmatch(r"[a-zA-Z0-9+/;,]*", mappings)
        or re.search("[a-zA-Z0-9+/]{49}", mappings)
        or mappings.count(",") + mappings.count(";") > 150000
    ):
        raise ValueError
    safe = {"version": 3, "mappings": mappings}
    for key in ("names", "sources"):
        items = data.get(key, [])
        if not isinstance(items, list):
            raise TypeError
        safe[key] = [clean(s) for s in items]
    try:
        decode(json.dumps(safe))
    except (
        sourcemap.exceptions.SourceMapDecodeError,
        IndexError,
        KeyError,
        AssertionError,
    ) as exc:
        raise ValueError from exc
    SourceMap.objects.update_or_create(
        project=project, debug_id=debug_id, defaults={"data": safe}
    )
    return debug_id


def remap(project, frames):
    ids = {f["debug"] for f in frames if f["debug"]}
    maps = {
        m.debug_id: decode(json.dumps(m.data))
        for m in SourceMap.objects.filter(project=project, debug_id__in=ids)[:4]
    }
    for frame in frames:
        data = maps.get(frame.pop("debug"))
        if not data or not frame["lineno"] or not frame["colno"]:
            continue
        try:
            token = data.lookup(frame["lineno"] - 1, frame["colno"] - 1)
        except (IndexError, KeyError):
            continue
        if token and token.src:
            frame.pop("context", None)
            frame.update(
                filename=token.src,
                function=token.name or frame["function"],
                lineno=token.src_line + 1,
                colno=token.src_col + 1,
            )
