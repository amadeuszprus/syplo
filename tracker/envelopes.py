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


def text(value, size=200):
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    return clean(value, size).strip() if isinstance(value, str) else ""


def pairs(value, limit):
    if isinstance(value, dict):
        value = value.items()
    if not isinstance(value, (list, tuple, type({}.items()))):
        return []
    result = []
    for item in list(value)[:limit]:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            key, val = text(item[0], 64), text(item[1], 300)
            if key and val:
                result.append((key, val))
    return result


AGENTS = [
    ("Edge", r"Edg(?:e|A|iOS)?/(\d+)"),
    ("Opera", r"OPR/(\d+)"),
    ("Samsung Internet", r"SamsungBrowser/(\d+)"),
    ("Firefox", r"(?:Firefox|FxiOS)/(\d+)"),
    ("Chrome", r"(?:Chrome|CriOS)/(\d+)"),
    ("Safari", r"Version/(\d+(?:\.\d+)?).*Safari/"),
]
SYSTEMS = [
    ("iOS", r"(?:iPhone|iPad|iPod).*? OS (\d+(?:_\d+)?)"),
    ("Android", r"Android (\d+(?:\.\d+)?)"),
    ("Windows", r"Windows NT (\d+\.\d+)"),
    ("macOS", r"Mac OS X (\d+(?:[_.]\d+)?)"),
    ("ChromeOS", r"CrOS \S+ (\d+)"),
    ("Linux", r"Linux()"),
]
WINDOWS = {"10.0": "10/11", "6.3": "8.1", "6.2": "8", "6.1": "7"}


def agent(header):
    found = {}
    for key, table in (("browser", AGENTS), ("os", SYSTEMS)):
        for name, pattern in table:
            match = re.search(pattern, header)
            if match:
                version = match[1].replace("_", ".")
                if name == "Windows":
                    version = WINDOWS.get(version, version)
                found[key] = f"{name} {version}".strip()
                break
    return found


def context(value):
    data = value if isinstance(value, dict) else {}
    name = text(data.get("name") or data.get("model") or data.get("family"), 80)
    version = text(data.get("version") or data.get("kernel_version"), 40)
    return f"{name} {version}".strip() if name else ""


def code(frame):
    line = frame.get("context_line")
    if not isinstance(line, str):
        return None
    lines = []
    for key in ("pre_context", "post_context"):
        items = frame.get(key) or []
        items = items if isinstance(items, list) else []
        items = items[-5:] if key == "pre_context" else items[:5]
        lines.append(
            [clean(item, 240) if isinstance(item, str) else "" for item in items]
        )
    return {"pre": lines[0], "line": clean(line, 240), "post": lines[1]}


def trace_of(error, event, ids):
    stack = obj(error.get("stacktrace") or event.get("stacktrace") or {})
    frames = stack.get("frames") or []
    if not isinstance(frames, list):
        raise TypeError
    trace = []
    for index, frame in enumerate(reversed(frames[-50:])):
        file = obj(frame).get("filename") or frame.get("abs_path") or "?"
        name = clean(file.split("?")[0].split("#")[0]) if isinstance(file, str) else "?"
        path = frame.get("abs_path")
        debug = ids.get(path) if isinstance(path, str) else None
        item = {
            "filename": name,
            "function": clean(frame.get("function") or "?", 160),
            "lineno": position(frame.get("lineno")),
            "colno": position(frame.get("colno")),
            "debug": debug or (ids.get(file) if isinstance(file, str) else None),
        }
        if isinstance(frame.get("in_app"), bool):
            item["in_app"] = frame["in_app"]
        if module := text(frame.get("module"), 160):
            item["module"] = module
        if index < 20 and (lines := code(frame)):
            item["context"] = lines
        trace.append(item)
    return trace


def mechanism(error):
    data = error.get("mechanism") if isinstance(error.get("mechanism"), dict) else {}
    handled = data.get("handled")
    return {
        "handled": handled if isinstance(handled, bool) else None,
        "mechanism": text(data.get("type"), 60),
    }


def crumbs(event):
    items = event.get("breadcrumbs") or []
    if isinstance(items, dict):
        items = items.get("values") or []
    if not isinstance(items, list):
        return []
    result = []
    for crumb in items[-50:]:
        if not isinstance(crumb, dict):
            continue
        stamp = crumb.get("timestamp")
        data = crumb.get("data") if isinstance(crumb.get("data"), dict) else {}
        result.append(
            {
                "time": stamp
                if isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
                else text(stamp, 40),
                "type": text(crumb.get("type"), 40),
                "category": text(crumb.get("category"), 80),
                "level": text(crumb.get("level"), 20),
                "message": text(crumb.get("message"), 500),
                "data": {
                    key: text(data.get(key), 500)
                    for key in ("method", "url", "status_code", "from", "to", "reason")
                    if text(data.get(key), 500)
                },
            }
        )
    return result


def details(event, exceptions, ids):
    contexts = event.get("contexts") if isinstance(event.get("contexts"), dict) else {}
    request = event.get("request") if isinstance(event.get("request"), dict) else {}
    headers = dict(pairs(request.get("headers"), 100))
    found = agent(
        next((v for k, v in headers.items() if k.lower() == "user-agent"), "")
    )
    for key in ("browser", "os", "device", "runtime"):
        if value := context(contexts.get(key)):
            found[key] = value
    sdk = event.get("sdk") if isinstance(event.get("sdk"), dict) else {}
    url = text(request.get("url"), 500).split("#")[0]
    info = {
        **mechanism(exceptions[-1]),
        "level": text(event.get("level"), 20),
        "transaction": text(event.get("transaction") or event.get("culprit"), 200),
        "platform": text(event.get("platform"), 40),
        "server": text(event.get("server_name"), 120),
        "sdk": f"{text(sdk.get('name'), 80)} {text(sdk.get('version'), 40)}".strip(),
        "contexts": found,
        "tags": pairs(event.get("tags"), 30),
        "request": {"method": text(request.get("method"), 10).upper(), "url": url}
        if url
        else {},
        "breadcrumbs": crumbs(event),
        "chain": [],
    }
    for error in reversed(exceptions[-5:-1]):
        error = obj(error)
        info["chain"].append(
            {
                "kind": clean(error.get("type") or "Error", 160),
                "message": clean(error.get("value") or "", 2000),
                **mechanism(error),
                "frames": trace_of(error, event, ids),
            }
        )
    return info


def extract(event):
    exceptions = event["exception"]
    if isinstance(exceptions, dict):
        exceptions = exceptions.get("values")
    if not isinstance(exceptions, list) or not exceptions:
        raise ValueError
    error = obj(exceptions[-1])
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
    user = event.get("user") if isinstance(event.get("user"), dict) else {}
    return {
        "kind": clean(error.get("type") or "Error", 160),
        "message": clean(error.get("value") or "", 2000),
        "environment": label(event.get("environment") or "production", 100),
        "release": label(event.get("release") or "unknown", 200),
        "frames": trace_of(error, event, ids),
        "details": details(event, exceptions, ids),
        "user": text(user.get("id"), 128),
    }
