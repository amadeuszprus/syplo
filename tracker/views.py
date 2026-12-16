from datetime import timedelta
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


@login_required
def detail(request, pk):
    issue = get_object_or_404(Issue, pk=pk)
    events = list(issue.events.select_related("issue").order_by("-created")[:50])
    return panel(
        request,
        "detail",
        issue.project,
        issue=issue,
        events=events,
        frames=events[0].frames if events else [],
    )


@login_required
@require_POST
@transaction.atomic
def toggle(request, pk):
    issue = get_object_or_404(Issue, pk=pk)
    issue.resolved = not issue.resolved
    issue.save(update_fields=["resolved"])
    return redirect(reverse("detail", args=[pk], query=request.GET))
