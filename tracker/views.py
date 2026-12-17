from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Event, Issue, Project

SAMPLE = 500


def panel(request, template, project, **context):
    return render(
        request,
        template + ".html",
        dict(projects=Project.objects.order_by("name"), project=project, **context),
    )


@login_required
def home(request):
    project = Project.objects.first()
    if not project:
        return panel(request, "setup", None)
    return redirect("issues" if project.issue_set.exists() else "setup", project.pk)


@login_required
@require_POST
def create(request):
    if not request.user.is_staff:
        return HttpResponseForbidden()
    name = request.POST.get("name", "").strip()
    if not 0 < len(name) <= 100:
        messages.error(request, "Enter a name between 1 and 100 characters.")
        return redirect("home")
    project, created = Project.objects.get_or_create(name=name)
    if not created:
        messages.error(request, "This project already exists.")
    return redirect("setup", project.pk)


@login_required
def setup(request, pk):
    project = get_object_or_404(Project, pk=pk)
    base = settings.PUBLIC_URL or request.build_absolute_uri("/").rstrip("/")
    parts = urlsplit(base)
    return panel(
        request,
        "setup",
        project,
        dsn=f"{parts.scheme}://{project.key}@{parts.netloc}/{pk}",
        endpoint=f"{base}/api/{pk}/envelope/",
        received=project.issue_set.exists(),
    )


@login_required
def issues(request, pk):
    project = get_object_or_404(Project, pk=pk)
    all_issues = project.issue_set.all()
    deploys = project.deploy_set.order_by("-created")
    items = all_issues
    params = request.GET.copy()
    if q := params.get("q"):
        items = items.filter(Q(kind__icontains=q[:200]) | Q(message__icontains=q[:200]))
    if env := params.get("environment"):
        items = items.filter(environment=env)
    if params.get("status") in ("resolved", "open"):
        items = items.filter(resolved=params["status"] == "resolved")
    deploy = None
    if selected := params.get("deploy"):
        deploy = get_object_or_404(
            deploys, pk=selected if selected.isdecimal() and len(selected) < 19 else 0
        )
        items = items.filter(events__deploy=deploy).annotate(
            hits=Count("events"),
            latest=Max("events__created"),
            regressions=Count("events", filter=Q(events__classification="regression")),
            new_hits=Count("events", filter=Q(events__classification="new")),
        )
    page = Paginator(
        items.order_by("-latest" if deploy else "-last_seen", "-id"), 50
    ).get_page(params.get("page", "1")[:10])
    by_id = {i.pk: i for i in page}
    start = timezone.now().date() - timedelta(days=13)
    for i in page:
        i.trend = [0] * 14
    daily = (
        Event.objects.filter(issue_id__in=by_id, created__date__gte=start)
        .annotate(day=TruncDate("created"))
        .values("issue_id", "day")
        .annotate(total=Count("id"))
    )
    for row in daily:
        by_id[row["issue_id"]].trend[(row["day"] - start).days] = row["total"]
    groups = {"All issues": list(page)}
    if deploy:
        groups = {"New": [], "Regressions": [], "Recurring": []}
        for i in page:
            i.count = i.hits
            i.last_seen = i.latest
            i.release = deploy.release
            group = (
                "Regressions" if i.regressions else "New" if i.new_hits else "Recurring"
            )
            groups[group].append(i)
    params.pop("page", None)
    return panel(
        request,
        "issues",
        project,
        groups=groups.items(),
        page=page,
        query=params.urlencode(),
        environments=all_issues.values_list("environment", flat=True).distinct(),
        deploys=deploys,
        deploy=deploy,
    )


def segments(frames):
    """Group library frames between application frames, like Sentry does."""
    marked = any(frame.get("in_app") for frame in frames)
    result = []
    for frame in frames:
        if not marked or frame.get("in_app"):
            result.append({"app": True, "frame": frame})
        elif result and not result[-1]["app"]:
            result[-1]["frames"].append(frame)
        else:
            result.append({"app": False, "frames": [frame]})
    opened = False
    for item in result:
        frame = item.get("frame")
        if frame and frame.get("context") and frame.get("lineno"):
            start = frame["lineno"] - len(frame["context"]["pre"])
            lines = frame["context"]["pre"] + [frame["context"]["line"]]
            lines += frame["context"]["post"]
            frame["lines"] = [
                (start + n, text, start + n == frame["lineno"])
                for n, text in enumerate(lines)
            ]
            frame["open"], opened = not opened, True
    return result


def moment(value):
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, UTC)
        if isinstance(value, str) and value:
            return datetime.fromisoformat(value)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def spread(rows, top=4):
    total = len(rows)
    counts = {}
    for value in rows:
        if value:
            counts[value] = counts.get(value, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: -item[1])[:top]
    return [(value, count, round(100 * count / total)) for value, count in ranked]


@login_required
def detail(request, pk):
    issue = get_object_or_404(Issue, pk=pk)
    retained = issue.events.order_by("-created", "-pk")
    sample = list(retained.values("release", "user", "details")[:SAMPLE])
    wanted = request.GET.get("event", "")[:32]
    event = retained.filter(event_id=wanted).first() if wanted else None
    event = event or retained.first()
    nav = {}
    if event:
        older = retained.filter(
            Q(created__lt=event.created) | Q(created=event.created, pk__lt=event.pk)
        )
        newer = issue.events.filter(
            Q(created__gt=event.created) | Q(created=event.created, pk__gt=event.pk)
        ).order_by("created", "pk")
        nav = {
            "older": older.first(),
            "newer": newer.first(),
            "oldest": issue.events.order_by("created", "pk").first(),
            "latest": retained.first(),
        }
    start = timezone.now().date() - timedelta(days=13)
    trend = [0] * 14
    for row in (
        issue.events.filter(created__date__gte=start)
        .annotate(day=TruncDate("created"))
        .values("day")
        .annotate(total=Count("id"))
    ):
        trend[(row["day"] - start).days] = row["total"]
    tags = {}
    for row in sample:
        info = row["details"] or {}
        contexts = info.get("contexts") or {}
        for key in ("browser", "os", "device", "runtime"):
            tags.setdefault(key, []).append(contexts.get(key))
        tags.setdefault("release", []).append(row["release"])
        tags.setdefault("url", []).append(
            urlsplit((info.get("request") or {}).get("url", "")).path or None
        )
        tags.setdefault("user", []).append(row["user"] or None)
        for key, value in info.get("tags") or []:
            if key not in ("browser", "os", "device", "runtime", "release", "url"):
                tags.setdefault(key, []).append(value)
    labels = {"os": "Operating system", "url": "URL", "user": "User ID"}
    distribution = [
        (labels.get(key, key.replace("_", " ").capitalize()), spread(values))
        for key, values in tags.items()
        if any(values)
    ][:10]
    details = event.details if event else {}
    first = issue.events.order_by("created", "pk").first()
    return panel(
        request,
        "detail",
        issue.project,
        issue=issue,
        event=event,
        info=details,
        nav=nav,
        trend=trend,
        users=retained.exclude(user="").values("user").distinct().count(),
        first_release=first.release if first else "",
        distribution=distribution,
        sample=len(sample),
        segments=segments(event.frames if event else []),
        chain=[
            dict(cause, segments=segments(cause.get("frames") or []))
            for cause in details.get("chain") or []
        ],
        breadcrumbs=[
            dict(crumb, when=moment(crumb.get("time")))
            for crumb in details.get("breadcrumbs") or []
        ],
        retained_count=retained.count(),
        events=[
            (item, ((item.details or {}).get("contexts") or {}), item.details or {})
            for item in retained.select_related("issue")[:20]
        ],
    )


@login_required
@require_POST
@transaction.atomic
def toggle(request, pk):
    issue = get_object_or_404(Issue, pk=pk)
    issue.resolved = not issue.resolved
    issue.save(update_fields=["resolved"])
    return redirect(reverse("detail", args=[pk], query=request.GET))
