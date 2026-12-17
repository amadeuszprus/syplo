import secrets

from django.db import models
from django.utils import timezone


def public_key():
    return secrets.token_hex(16)


class Project(models.Model):
    name = models.CharField(max_length=100, unique=True)
    key = models.CharField(
        max_length=32, default=public_key, unique=True, editable=False
    )
    token = models.CharField(max_length=64, default=secrets.token_hex)
    webhook = models.URLField(blank=True)
    ntfy = models.URLField(blank=True)
    ntfy_token = models.CharField(max_length=200, blank=True)
    minute = models.BigIntegerField(default=0, editable=False)
    requests = models.IntegerField(default=0, editable=False)

    def __str__(self):
        return self.name


class Deploy(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    environment = models.CharField(max_length=100)
    release = models.CharField(max_length=200)
    created = models.DateTimeField(default=timezone.now)


class Issue(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    environment = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    kind = models.CharField(max_length=160)
    message = models.TextField()
    release = models.CharField(max_length=200)
    count = models.PositiveIntegerField(default=0)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(db_index=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        unique_together = (("project", "environment", "fingerprint"),)


class Event(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    issue = models.ForeignKey(Issue, on_delete=models.CASCADE, related_name="events")
    event_id = models.CharField(max_length=32)
    deploy = models.ForeignKey(Deploy, on_delete=models.SET_NULL, null=True)
    created = models.DateTimeField(db_index=True)
    release = models.CharField(max_length=200)
    classification = models.CharField(max_length=12)
    frames = models.JSONField()
    details = models.JSONField(default=dict)
    user = models.CharField(max_length=128, blank=True, default="")

    @property
    def environment(self):
        return self.issue.environment

    class Meta:
        unique_together = (("project", "event_id"),)


class SourceMap(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    debug_id = models.UUIDField()
    data = models.JSONField()
    created = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("project", "debug_id"),)


class Alert(models.Model):
    CHANNELS = ("webhook", "ntfy")

    event = models.ForeignKey(Event, on_delete=models.CASCADE)
    channel = models.CharField(max_length=12, default="webhook")
    attempts = models.IntegerField(default=0)
    due = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = (("event", "channel"),)
