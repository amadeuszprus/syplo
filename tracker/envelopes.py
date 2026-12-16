"""Parse a bounded Sentry envelope and project exceptions onto a small schema."""

import json
import re
import uuid
import zlib
from io import BytesIO

LIMIT = 1024 * 1024


class TooLarge(ValueError):
    pass


def read_body(request, limit=LIMIT):
    stream = (
        request.META["wsgi.input"]
        if request.META.get("wsgi.input_terminated")
        else request
    )
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise TooLarge
    encoding = request.headers.get("Content-Encoding", "identity").lower()
    if encoding in ("gzip", "deflate"):
        decoder = zlib.decompressobj(31 if encoding == "gzip" else 15)
        raw = decoder.decompress(raw, limit + 1)
        if len(raw) > limit or decoder.unconsumed_tail:
            raise TooLarge
        if not decoder.eof or decoder.unused_data:
            raise ValueError
    elif encoding != "identity":
        raise ValueError
    return raw


def obj(value):
    if not isinstance(value, dict):
        raise TypeError
    return value


def parse(raw):
    stream = BytesIO(raw)
    header = obj(json.loads(stream.readline()))
    result = []
    for _ in range(64):
        line = stream.readline()
        if not line:
            break
        item = obj(json.loads(line))
        if "length" in item:
            size = item["length"]
            if type(size) != int or not 0 <= size <= len(raw):
                raise ValueError
            payload = stream.read(size)
            if len(payload) != size or stream.read(1) not in (b"", b"\n"):
                raise ValueError
        else:
            payload = stream.readline()
        if item.get("type") == "event":
            event = obj(json.loads(payload))
            event_id = event.get("event_id") or header.get("event_id")
            if event_id and (
                not isinstance(event_id, str)
                or not re.fullmatch("[a-fA-F0-9]{32}", event_id)
            ):
                raise ValueError
            if "exception" in event:
                result.append(
                    (event_id.lower() if event_id else uuid.uuid4().hex, event)
                )
    if stream.read(1) or len(result) > 1:
        raise ValueError
    return result


SECRET = re.compile(r"""(?ix)
( (?:[\w-]{0,40}(?:password|passwd|secret|token|api[_-]?key|authorization|cookie|pwd))
  ["']?\s*[:=]\s* | \b(?:bearer|basic)\s+ )
(?:(?:bearer|basic)\s+)?(?:"[^"]*"|'[^']*'|[^\s,;&]+)
""")
TOKEN = re.compile(
    r"\b(?:eyJ[\w-]+\.[\w-]+\.[\w-]+|gh[pousr]_\w+|github_pat_\w+|sk[-_]\w[\w-]+|AKIA[A-Z0-9]{16})"
)


def clean(value, size=500):
    if not isinstance(value, str):
        raise TypeError
    value = value[: size + 512].encode("utf8", "replace").decode().replace("\x00", "")
    value = re.sub(r"(://)[^/\s@]+@", r"\1[Filtered]@", value)
    value = re.sub(
        r"(?i)\b(?:set-cookie|cookie|authorization)\s*:[^\r\n]+", "[Filtered]", value
    )
    value = SECRET.sub(r"\1[Filtered]", value)
    return TOKEN.sub("[Filtered]", value)[:size]


def label(value, size):
    if not isinstance(value, str) or len(value) > size or not value.strip():
        raise ValueError
    return clean(value, size)


def position(number):
    return number if type(number) == int and 0 < number < 2**31 else None


def extract(event):
    exceptions = event["exception"]
    if isinstance(exceptions, dict):
        exceptions = exceptions.get("values")
    if not isinstance(exceptions, list) or not exceptions:
        raise ValueError
    error = obj(exceptions[-1])
    stack = obj(error.get("stacktrace") or event.get("stacktrace") or {})
    frames = stack.get("frames") or []
    if not isinstance(frames, list):
        raise TypeError
    images = obj(event.get("debug_meta") or {}).get("images") or []
    if not isinstance(images, list):
        raise TypeError
    ids = {}
    for image in images[:100]:
        file = obj(image).get("code_file")
        if isinstance(file, str) and isinstance(image.get("debug_id"), str):
            try:
                ids[file] = uuid.UUID(image["debug_id"])
            except ValueError:
                continue
    trace = []
    for frame in reversed(frames[-50:]):
        file = obj(frame).get("filename") or frame.get("abs_path") or "?"
        name = clean(file.split("?")[0].split("#")[0]) if isinstance(file, str) else "?"
        path = frame.get("abs_path")
        debug = ids.get(path) if isinstance(path, str) else None
        trace.append(
            {
                "filename": name,
                "function": clean(frame.get("function") or "?", 160),
                "lineno": position(frame.get("lineno")),
                "colno": position(frame.get("colno")),
                "debug": debug or (ids.get(file) if isinstance(file, str) else None),
            }
        )
    return {
        "kind": clean(error.get("type") or "Error", 160),
        "message": clean(error.get("value") or "", 2000),
        "environment": label(event.get("environment") or "production", 100),
        "release": label(event.get("release") or "unknown", 200),
        "frames": trace,
    }
