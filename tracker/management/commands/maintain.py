import logging
import time
from datetime import timedelta

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.utils import timezone

from tracker.models import Alert, Deploy, Event, Issue, SourceMap

log = logging.getLogger(__name__)


def prune():
    cutoff = timezone.now() - timedelta(days=settings.RETENTION_DAYS)
    for model, field in [
        (Event, "created"),
        (Issue, "last_seen"),
        (Deploy, "created"),
        (SourceMap, "created"),
    ]:
        expired = model.objects.filter(**{field + "__lt": cutoff})
        if model == Deploy:
            expired = expired.filter(event__isnull=True)
        while True:
            with transaction.atomic():
                ids = list(expired.values_list("pk", flat=True)[:500])
                if not ids:
                    break
                model.objects.filter(pk__in=ids).delete()


def webhook(event, project):
    return requests.post(
        project.webhook,
        json={
            "project": project.name,
            "issue_id": event.issue_id,
            "event_id": event.event_id,
            "classification": event.classification,
            "kind": event.issue.kind,
            "environment": event.environment,
            "release": event.release,
        },
        timeout=(3, 5),
        allow_redirects=False,
        stream=True,
    )


def ntfy(event, project):
    issue = event.issue
    server, _, topic = project.ntfy.rstrip("/").rpartition("/")
    regression = event.classification == "regression"
    label = "Regression" if regression else "New issue"
    details = " · ".join(filter(None, [event.environment, event.release]))
    message = {
        "topic": topic,
        "title": f"{project.name}: {label} {issue.kind}"[:250],
        "message": f"{(issue.message or issue.kind)[:1000]}\n{details}".strip(),
        "priority": 4 if regression else 3,
        "tags": ["rotating_light" if regression else "warning"],
    }
    if settings.PUBLIC_URL:
        message["click"] = f"{settings.PUBLIC_URL}/issues/{issue.pk}/"
    headers = {}
    if project.ntfy_token:
        headers["Authorization"] = f"Bearer {project.ntfy_token}"
    return requests.post(
        server + "/",
        json=message,
        headers=headers,
        timeout=(3, 5),
        allow_redirects=False,
        stream=True,
    )


SENDERS = {"webhook": webhook, "ntfy": ntfy}


def deliver(alert):
    event = alert.event
    project = event.project
    send = SENDERS.get(alert.channel)
    if not send or not getattr(project, alert.channel):
        alert.delete()
        return
    try:
        with send(event, project) as response:
            if 200 <= response.status_code < 300:
                alert.delete()
                return
    except requests.RequestException:
        pass
    alert.attempts += 1
    log.warning(
        "%s delivery failed for alert %s on attempt %s",
        alert.channel,
        alert.pk,
        alert.attempts,
    )
    if alert.attempts >= 5:
        alert.delete()
    else:
        alert.due = timezone.now() + timedelta(seconds=30 * 2 ** (alert.attempts - 1))
        alert.save(update_fields=["attempts", "due"])


class Command(BaseCommand):
    help = "Prune expired data and deliver webhook and ntfy notifications."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        next_cleanup = 0
        while True:
            close_old_connections()
            if time.monotonic() >= next_cleanup:
                prune()
                next_cleanup = time.monotonic() + 3600
            alerts = (
                Alert.objects.select_related("event__issue", "event__project")
                .filter(due__lte=timezone.now())
                .order_by("due")[:50]
            )
            for alert in list(alerts):
                deliver(alert)
            if options["once"]:
                return
            time.sleep(2)
