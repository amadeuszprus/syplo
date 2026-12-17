import hashlib
import json
import re
import secrets
import time
import zlib
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import envelopes, mapping
from .models import Alert, Deploy, Event, Issue, Project


def allowed(project):
    minute = int(time.time() // 60)
    with transaction.atomic():
        current = Project.objects.get(pk=project.pk)
        if current.minute != minute:
            current.requests = 0
            current.minute = minute
        if current.requests >= settings.RATE_LIMIT:
            return False
        current.requests += 1
        current.save(update_fields=["minute", "requests"])
    return True


@transaction.atomic
def record(project, event_id, data):
    if Event.objects.filter(project=project, event_id=event_id).exists():
        return
    now = timezone.now()
    frames = data.pop("frames")
    details = data.pop("details")
    user = data.pop("user")
    origin = frames[0] if frames else {}
    signature = [
        data["kind"],
        data["message"],
        origin.get("filename"),
        origin.get("function"),
    ]
    digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    environment = data["environment"]
    issue, new = Issue.objects.get_or_create(
        project=project,
        environment=environment,
        fingerprint=digest,
        defaults={**data, "first_seen": now, "last_seen": now},
    )
    classification = "new" if new else "regression" if issue.resolved else "repeat"
    issue.count += 1
    issue.resolved = False
    issue.last_seen = now
    issue.release = data["release"]
    issue.save()
    deploy = (
        Deploy.objects.filter(
            project=project,
            environment=environment,
            release=issue.release,
            created__lte=now,
        )
        .order_by("-created", "-pk")
        .first()
    )
    event = Event.objects.create(
        project=project,
        event_id=event_id,
        issue=issue,
        created=now,
        deploy=deploy,
        classification=classification,
        release=issue.release,
        frames=frames,
        details=details,
        user=user,
    )
    if classification != "repeat":
        Alert.objects.bulk_create(
            Alert(event=event, channel=channel)
            for channel in Alert.CHANNELS
            if getattr(project, channel)
        )


def ingest(request, pk):
    if request.method == "OPTIONS":
        return HttpResponse(status=204)
    if request.method != "POST":
        return HttpResponse(status=405)
    auth = request.headers.get("X-Sentry-Auth") or request.headers.get(
        "Authorization", ""
    )
    match = re.search(r"\bsentry_key=([a-fA-F0-9]+)", auth)
    key = request.GET.get("sentry_key") or (match[1] if match else "")
    raw = None
    if not key:
        raw = envelopes.read_body(request)
        dsn = envelopes.obj(json.loads(raw.partition(b"\n")[0])).get("dsn")
        if not isinstance(dsn, str):
            return HttpResponse(status=403)
        parts = urlsplit(dsn)
        key = parts.username if parts.path == f"/{pk}" else None
    project = Project.objects.filter(pk=pk, key=key).first()
    if not project:
        return HttpResponse(status=403)
    if not allowed(project):
        return HttpResponse(status=429, headers={"Retry-After": "60"})
    result = {}
    for event_id, event in envelopes.parse(
        raw if raw is not None else envelopes.read_body(request)
    ):
        data = envelopes.extract(event)
        mapping.remap(project, data["frames"])
        for cause in data["details"]["chain"]:
            mapping.remap(project, cause["frames"])
        record(project, event_id, data)
        result["id"] = event_id
    return JsonResponse(result)


def guarded(func, *args):
    try:
        return func(*args)
    except envelopes.TooLarge:
        return HttpResponse(status=413)
    except (ValueError, TypeError, RecursionError, zlib.error, OverflowError):
        return HttpResponse(status=400)


@csrf_exempt
def envelope(request, pk):
    response = guarded(ingest, request, pk)
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = (
        "Content-Type, X-Sentry-Auth, Authorization"
    )
    response["Access-Control-Expose-Headers"] = "Retry-After"
    return response


def register(request, pk, action):
    project = Project.objects.filter(pk=pk).first()
    auth = request.headers.get("Authorization", "")
    if (
        not project
        or not project.token
        or not secrets.compare_digest(auth.encode(), f"Bearer {project.token}".encode())
    ):
        return HttpResponse(status=403)
    if action == "maps":
        debug = mapping.upload(project, envelopes.read_body(request, 8 * 1024 * 1024))
        return JsonResponse({"debug_id": str(debug)}, status=201)
    data = envelopes.obj(json.loads(envelopes.read_body(request)))
    with transaction.atomic():
        deploy = Deploy.objects.create(
            project=project,
            release=envelopes.label(data.get("release"), 200),
            environment=envelopes.label(data.get("environment"), 100),
        )
    return JsonResponse({"id": deploy.pk}, status=201)


@csrf_exempt
@require_POST
def ci(request, pk, action):
    return guarded(register, request, pk, action)
