import gzip
import json
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from .envelopes import LIMIT
from .management.commands.maintain import deliver, prune
from .models import Alert, Event, Issue, Project, SourceMap


class TrackerTests(TestCase):
    def setUp(self):
        self.p = Project.objects.create(
            name="Store", webhook="https://example.org/hook"
        )
        self.url = f"/api/{self.p.id}/envelope/?sentry_key={self.p.key}"
        self.user = User.objects.create_user(username="demo")
        self.auth = {"Authorization": "Bearer " + self.p.token}
        self.deployment = {"release": "v2", "environment": "production"}

    def send(self, event_id=None, *, msg="Broken", url=None, **extra):
        event = dict(
            self.deployment,
            event_id=event_id or uuid.uuid4().hex,
            exception={"values": [{"type": "CartError", "value": msg}]},
        )
        event.update(extra)
        payload = json.dumps(event).encode()
        raw = (
            b"{}\n"
            + json.dumps({"type": "event", "length": len(payload)}).encode()
            + b"\n"
            + payload
            + b'\n{"type":"attachment","length":3}\n\xff\nZ'
        )
        return self.client.post(
            url or self.url,
            gzip.compress(raw),
            content_type="application/x-sentry-envelope",
            headers={"Content-Encoding": "gzip"},
        )

    def ci(self, data, path="deploys", headers=None):
        return self.client.post(
            f"/api/{self.p.pk}/{path}/",
            data,
            content_type="application/json",
            headers=headers if headers is not None else self.auth,
        )

    def sign_in(self):
        device = TOTPDevice.objects.create(user=self.user, name="Test")
        self.client.force_login(self.user)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()

    def test_isolation_and_duplicates(self):
        other = Project.objects.create(name="Other")
        eid = uuid.uuid4().hex
        for _ in range(2):
            self.assertEqual(self.send(eid).json()["id"], eid)
        self.assertEqual(Issue.objects.get().count, 1)
        self.assertEqual(
            self.send(
                eid, url=f"/api/{other.pk}/envelope/?sentry_key={self.p.key}"
            ).status_code,
            403,
        )
        self.send(eid, url=f"/api/{other.pk}/envelope/?sentry_key={other.key}")
        self.assertEqual(Event.objects.count(), 2)

    def test_dashboard_and_ci_separate_auth(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get(f"/projects/{self.p.pk}/").status_code, 302)
        self.sign_in()
        self.assertEqual(
            self.ci(
                self.deployment, headers={"Authorization": "Bearer " + self.p.key}
            ).status_code,
            403,
        )
        self.assertEqual(self.ci({}, "maps", {}).status_code, 403)
        self.assertEqual(
            self.client.post("/projects/", {"name": "Foo"}).status_code, 403
        )

    def test_deploy_groups(self):
        self.send(release="v1")
        self.send(release="v1", msg="Existing")
        self.sign_in()
        issue = Issue.objects.get(message="Broken")
        url = f"/issues/{issue.pk}/toggle/"
        self.client.post(url)
        self.assertTrue(Issue.objects.get(pk=issue.pk).resolved)
        did = self.ci(self.deployment).json()["id"]
        self.send()
        self.send()
        self.send(msg="First")
        self.send(msg="Existing")
        self.send(environment="staging")
        self.send(release="v3", msg="Other")
        response = self.client.get(f"/projects/{self.p.pk}/", {"deploy": did})
        groups = dict(response.context["groups"])
        self.assertEqual(
            [(k, [i.message for i in v]) for k, v in groups.items()],
            [
                ("New", ["First"]),
                ("Regressions", ["Broken"]),
                ("Recurring", ["Existing"]),
            ],
        )
        self.assertEqual(groups["Regressions"][0].count, 2)
        self.assertFalse(Issue.objects.get(pk=issue.pk).resolved)
        self.assertEqual(Alert.objects.filter(event__deploy_id=did).count(), 2)
        self.client.post(url)
        self.client.post(url)
        self.send()
        self.assertEqual(Event.objects.last().classification, "repeat")
        self.assertContains(self.client.get(f"/issues/{issue.pk}/"), "Regression")

    def test_redaction(self):
        self.send(
            msg='password="hide me" token=hide Bearer hide https://user:hide@host/ Cookie: sid=hide; more=hide',
            request={
                "cookies": "hide",
                "headers": {"Authorization": "hide"},
                "data": "hide",
            },
            extra={"private": "hide"},
        )
        self.assertNotIn("hide", str(Issue.objects.values().get()))
        self.assertNotIn("hide", str(Event.objects.values().get()))
        self.assertIn("[Filtered]", Issue.objects.get().message)

    def test_limits_and_invalid_payloads(self):
        for raw, encoding, expected in [
            (b"x" * (LIMIT + 1), "identity", 413),
            (gzip.compress(b"x" * (LIMIT + 1)), "gzip", 413),
            (b"oops", "gzip", 400),
            (b'{}\n{"type":"event","length":10}\n{}', "identity", 400),
        ]:
            self.assertEqual(
                self.client.post(
                    self.url,
                    raw,
                    content_type="text/plain",
                    headers={"Content-Encoding": encoding},
                ).status_code,
                expected,
            )
        self.assertEqual(self.send(exception={"values": [None]}).status_code, 400)
        self.assertEqual(Event.objects.count(), 0)

    @override_settings(RATE_LIMIT=1)
    @patch("tracker.api.time.time", return_value=600)
    def test_rate(self, _):
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send().status_code, 429)

    def test_map(self):
        debug = str(uuid.uuid4())
        self.assertEqual(
            self.ci(
                {
                    "version": 3,
                    "debug_id": debug,
                    "sources": ["app.ts"],
                    "names": [],
                    "sourcesContent": ["private"],
                    "mappings": "AAAA",
                },
                "maps",
            ).status_code,
            201,
        )
        self.assertNotIn("private", str(SourceMap.objects.get().data))
        self.send(
            exception={
                "values": [
                    {
                        "stacktrace": {
                            "frames": [
                                {"filename": "bundle.js", "lineno": 1, "colno": 1}
                            ]
                        }
                    }
                ]
            },
            debug_meta={"images": [{"code_file": "bundle.js", "debug_id": debug}]},
        )
        self.assertEqual(Event.objects.get().frames[0]["filename"], "app.ts")

    @patch(
        "tracker.management.commands.maintain.requests.post",
        side_effect=requests.Timeout,
    )
    def test_delivery_failure(self, post):
        self.send()
        self.send()
        post.assert_not_called()
        deliver(Alert.objects.get())
        self.assertEqual(Alert.objects.get().attempts, 1)
        self.assertEqual(Event.objects.count(), 2)

    def test_prune(self):
        self.send()
        old = timezone.now() - timedelta(days=40)
        Event.objects.update(created=old)
        Issue.objects.update(last_seen=old)
        prune()
        self.assertFalse(Issue.objects.exists())
        self.assertFalse(Event.objects.exists())

    def test_self_authenticated(self):
        raw = (
            json.dumps({"dsn": f"https://{self.p.key}@host/{self.p.id}"})
            + '\n{"type":"event"}\n{"exception":{"values":[{"type":"Error"}]}}'
        )
        url = self.url.split("?")[0]
        self.assertEqual(
            self.client.post(url, raw, content_type="text/plain").status_code, 200
        )
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(self.client.options(url)["Access-Control-Allow-Origin"], "*")

    def test_toggle_keeps_deploy(self):
        self.sign_in()
        self.send()
        pk = Issue.objects.get().pk
        self.assertRedirects(
            self.client.post(f"/issues/{pk}/toggle/?filters=deploy%3D3"),
            f"/issues/{pk}/?filters=deploy%3D3",
        )

    def test_delivery_success(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Receiver) as server:
            server.timeout = 4
            self.p.webhook = f"http://127.0.0.1:{server.server_port}/"
            self.p.save()
            self.send()
            thread = threading.Thread(target=server.handle_request)
            thread.start()
            deliver(Alert.objects.get())
            thread.join()
        self.assertEqual(received[0]["classification"], "new")
        self.assertFalse(Alert.objects.exists())

    @override_settings(PUBLIC_URL="https://errors.example.org")
    @patch("tracker.management.commands.maintain.requests.post")
    def test_ntfy_delivery(self, post):
        post.return_value.__enter__.return_value = MagicMock(status_code=200)
        self.p.ntfy = "https://push.example.org/shop-alerts"
        self.p.ntfy_token = "tk_secret"
        self.p.save()
        self.send(msg="Cart is empty")
        self.send(msg="Cart is empty")
        self.assertEqual(
            sorted(Alert.objects.values_list("channel", flat=True)), ["ntfy", "webhook"]
        )
        deliver(Alert.objects.get(channel="ntfy"))
        url = post.call_args.args[0]
        message = post.call_args.kwargs["json"]
        issue = Issue.objects.get()
        self.assertEqual(url, "https://push.example.org/")
        self.assertEqual(message["topic"], "shop-alerts")
        self.assertEqual(message["title"], "Store: New issue CartError")
        self.assertEqual(message["message"], "Cart is empty\nproduction · v2")
        self.assertEqual(
            message["click"], f"https://errors.example.org/issues/{issue.pk}/"
        )
        self.assertEqual(
            post.call_args.kwargs["headers"], {"Authorization": "Bearer tk_secret"}
        )
        self.assertEqual(
            list(Alert.objects.values_list("channel", flat=True)), ["webhook"]
        )
        issue.resolved = True
        issue.save()
        self.send(msg="Cart is empty")
        deliver(Alert.objects.get(channel="ntfy"))
        message = post.call_args.kwargs["json"]
        self.assertEqual(message["title"], "Store: Regression CartError")
        self.assertEqual(message["priority"], 4)

    @patch("tracker.management.commands.maintain.requests.post")
    def test_removed_channel_drops_alert(self, post):
        self.p.ntfy = "https://push.example.org/shop-alerts"
        self.p.save()
        self.send()
        self.p.ntfy = ""
        self.p.save()
        deliver(Alert.objects.get(channel="ntfy"))
        post.assert_not_called()
        self.assertFalse(Alert.objects.filter(channel="ntfy").exists())

    def test_event_context(self):
        payload = {
            "level": "error",
            "transaction": "App\\Controller\\VisitController::show",
            "server_name": "vps-1",
            "platform": "php",
            "sdk": {"name": "sentry.php.symfony", "version": "5.17.0"},
            "user": {"id": 42, "email": "owner@example.org", "ip_address": "10.0.0.1"},
            "tags": [["locale", "pl"], ["route", "visit_show"]],
            "contexts": {"runtime": {"name": "php", "version": "8.4.1"}},
            "request": {
                "method": "get",
                "url": "https://app.example.org/visits/7?token=hide#top",
                "headers": {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                    "Cookie": "hide",
                },
                "data": "hide",
            },
            "breadcrumbs": {
                "values": [
                    {
                        "timestamp": 1797497000.5,
                        "category": "http",
                        "type": "http",
                        "data": {
                            "method": "GET",
                            "url": "/api/v1/visits",
                            "status_code": 500,
                        },
                    },
                    {"timestamp": "2026-12-17T08:00:00Z", "message": "Bearer hide"},
                ]
            },
            "exception": {
                "values": [
                    {"type": "PDOException", "value": "Connection refused"},
                    {
                        "type": "CartError",
                        "value": "Broken",
                        "mechanism": {"type": "generic", "handled": False},
                        "stacktrace": {
                            "frames": [
                                {
                                    "filename": "vendor/lib.php",
                                    "function": "call",
                                    "in_app": False,
                                },
                                {
                                    "filename": "src/Cart.php",
                                    "function": "total",
                                    "lineno": 12,
                                    "in_app": True,
                                    "pre_context": ["$a = 1;"],
                                    "context_line": "    throw new CartError();",
                                    "post_context": ["}"],
                                    "vars": {"password": "hide"},
                                },
                            ]
                        },
                    },
                ]
            },
        }
        self.send(**payload)
        event = Event.objects.get()
        info = event.details
        self.assertNotIn("hide", json.dumps(info))
        self.assertNotIn("owner@example.org", json.dumps(info))
        self.assertEqual(event.user, "42")
        self.assertEqual(info["handled"], False)
        self.assertEqual(info["contexts"]["browser"], "Chrome 131")
        self.assertEqual(info["contexts"]["os"], "Windows 10/11")
        self.assertEqual(info["contexts"]["runtime"], "php 8.4.1")
        self.assertEqual(info["request"]["method"], "GET")
        self.assertEqual(info["chain"][0]["kind"], "PDOException")
        self.assertEqual(info["tags"], [["locale", "pl"], ["route", "visit_show"]])
        self.assertEqual(info["breadcrumbs"][0]["data"]["status_code"], "500")
        self.assertEqual(
            event.frames[0]["context"]["line"], "    throw new CartError();"
        )
        self.assertTrue(event.frames[0]["in_app"])
        self.sign_in()
        page = self.client.get(f"/issues/{event.issue_id}/")
        for text in (
            "Unhandled",
            "Chrome 131",
            "Caused by",
            "1 library frame",
            "throw new CartError();",
            "visit_show",
            "GET /api/v1/visits",
        ):
            self.assertContains(page, text)
        self.send(**payload)
        older = self.client.get(f"/issues/{event.issue_id}/?event={event.event_id}")
        self.assertContains(older, "Newer</a>")
