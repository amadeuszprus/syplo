import time
from typing import ClassVar

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from .models import Project


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AccessTests(TestCase):
    password = "synthetic-t3st-passphrase"
    credentials: ClassVar = {"username": "owner", "password": password}

    def create(self):
        return self.client.post(
            "/start/",
            {
                "username": "owner",
                "password1": self.password,
                "password2": self.password,
            },
        )

    def enter(self, drift=0):
        device = TOTPDevice.objects.get()
        code = f"{totp(device.bin_key, drift=drift):06d}"
        return self.client.post("/login/verify/", {"code": code})

    def setup_owner(self):
        self.create()
        self.assertRedirects(self.enter(), "/", fetch_redirect_response=False)

    def test_setup_once_and_mandatory_pairing(self):
        self.assertRedirects(self.client.get("/login/"), "/start/")
        self.assertRedirects(self.create(), "/login/verify/")
        self.assertTrue(User.objects.get().is_superuser)
        self.assertRedirects(
            Client().post(
                "/start/",
                {
                    "username": "other",
                    "password1": self.password,
                    "password2": self.password,
                },
            ),
            "/login/",
        )
        self.assertEqual(User.objects.count(), 1)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertRedirects(self.client.get("/"), "/login/?next=/")
        self.assertContains(self.client.get("/login/verify/"), "data:image/svg+xml")
        self.assertRedirects(self.enter(), "/")
        self.assertTrue(TOTPDevice.objects.get().confirmed)
        self.assertEqual(self.client.get("/admin/").status_code, 404)

    def test_session_without_factor_is_revoked(self):
        self.client.force_login(User.objects.create_superuser(**self.credentials))
        self.assertRedirects(
            self.client.get("/settings/team/"), "/login/?next=/settings/team/"
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_no_replay_or_secret_after_setup(self):
        self.create()
        self.enter(drift=1)
        self.client.post("/logout/")
        self.client.post("/login/", self.credentials)
        self.assertNotContains(self.client.get("/login/verify/"), "data:image/svg+xml")
        self.assertContains(self.enter(), "fresh six-digit")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(self.enter(), "Too many attempts")

    def test_challenge_expires(self):
        self.create()
        session = self.client.session
        session["challenge"] = {**session["challenge"], "expires": time.time() - 1}
        session.save()
        self.assertRedirects(self.enter(), "/login/")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_change_invalidates_pending_login(self):
        self.create()
        user = User.objects.get()
        user.set_password("another-password")
        user.save()
        self.assertRedirects(self.enter(), "/login/")

    def test_existing_user_and_return_path(self):
        User.objects.create_user(**self.credentials)
        self.client.post("/login/?next=/settings/account/", self.credentials)
        self.assertRedirects(self.enter(), "/settings/account/")
        self.assertEqual(self.client.get("/settings/team/").status_code, 403)
        self.assertEqual(self.client.get("/settings/notifications/").status_code, 403)
        self.assertEqual(
            self.client.post("/settings/project/", {"action": "rotate"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/settings/team/", {"action": "create"}).status_code, 403
        )

    def test_project_changes(self):
        self.setup_owner()
        project = Project.objects.create(name="Shop")
        old = project.token
        url = f"/settings/project/?project={project.pk}"
        self.client.post(url, {"action": "save", "name": "Cart"})
        self.client.post(
            f"/settings/notifications/?project={project.pk}",
            {"action": "notify", "webhook": "https://example.org/hook"},
        )
        self.client.post(url, {"action": "rotate", "password": "wrong"})
        project.refresh_from_db()
        self.assertEqual(project.name, "Cart")
        self.assertEqual(project.webhook, "https://example.org/hook")
        self.assertEqual(project.token, old)
        self.client.post(url, {"action": "rotate", "password": self.password})
        project.refresh_from_db()
        self.assertNotEqual(project.token, old)
        self.client.post(
            url, {"action": "delete", "password": self.password, "name": "Shop"}
        )
        self.assertTrue(Project.objects.exists())
        self.client.post(
            url, {"action": "delete", "password": self.password, "name": "Cart"}
        )
        self.assertFalse(Project.objects.exists())

    def test_ntfy_settings(self):
        self.setup_owner()
        project = Project.objects.create(name="Shop")
        url = f"/settings/notifications/?project={project.pk}"
        save = {"action": "notify", "webhook": ""}
        self.client.post(
            url,
            {**save, "ntfy": "https://push.example.org/alerts/", "ntfy_token": "tk_1"},
        )
        project.refresh_from_db()
        self.assertEqual(project.ntfy, "https://push.example.org/alerts")
        self.assertEqual(project.ntfy_token, "tk_1")
        self.assertNotContains(self.client.get(url), "tk_1")
        self.client.post(url, {**save, "ntfy": "https://push.example.org/alerts"})
        project.refresh_from_db()
        self.assertEqual(project.ntfy_token, "tk_1")
        response = self.client.post(
            url, {**save, "ntfy": "https://push.example.org/?topic=alerts"}
        )
        self.assertContains(response, "followed by the topic name")
        self.assertContains(self.client.get(url), "with a saved access token")
        self.client.post(
            url,
            {**save, "ntfy": "https://push.example.org/alerts", "remove_token": "on"},
        )
        project.refresh_from_db()
        self.assertEqual(project.ntfy_token, "")
        self.client.post(
            url,
            {**save, "ntfy": "https://push.example.org/alerts", "ntfy_token": "tk_1"},
        )
        self.client.post(url, {**save, "ntfy": ""})
        project.refresh_from_db()
        self.assertEqual((project.ntfy, project.ntfy_token), ("", ""))

    def test_team_access(self):
        self.setup_owner()
        url = "/settings/team/"
        self.client.post(
            url,
            {
                "action": "create",
                "username": "member",
                "role": "member",
                "password1": self.password,
                "password2": self.password,
            },
        )
        member = User.objects.get(username="member")
        member.otp_device = TOTPDevice.objects.create(user=member, name="Test")
        second = Client()
        second.force_login(member)
        session = second.session
        session[DEVICE_ID_SESSION_KEY] = member.otp_device.persistent_id
        session.save()
        self.assertEqual(second.get("/settings/account/").status_code, 200)
        payload = {"password": self.password, "member": member.pk}
        self.client.post(url, {**payload, "action": "disable"})
        self.client.post(url, {**payload, "action": "enable"})
        self.assertEqual(second.get("/settings/account/").status_code, 302)
        self.client.post(url, {**payload, "action": "reset"})
        self.assertFalse(TOTPDevice.objects.filter(user=member).exists())
        self.assertEqual(
            self.client.post(
                url,
                {
                    **payload,
                    "member": User.objects.get(username="owner").pk,
                    "action": "disable",
                },
            ).status_code,
            404,
        )

    def test_device_replacement(self):
        self.setup_owner()
        old = TOTPDevice.objects.get()
        result = self.client.post(
            "/settings/account/", {"action": "replace", "password": self.password}
        )
        self.assertRedirects(result, "/login/verify/")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(TOTPDevice.objects.filter(pk=old.pk, confirmed=True).exists())
        pending = TOTPDevice.objects.get(confirmed=False)
        response = self.client.post(
            "/login/verify/", {"code": f"{totp(pending.bin_key):06d}"}
        )
        self.assertRedirects(response, "/settings/account/")
        self.assertEqual(TOTPDevice.objects.get().pk, pending.pk)

    def test_bad_code_and_interrupted_setup(self):
        self.create()
        device = TOTPDevice.objects.get()
        valid = {totp(device.bin_key, drift=n) for n in (-1, 0, 1)}
        wrong = next(i for i in range(10) if i not in valid)
        self.assertContains(
            self.client.post("/login/verify/", {"code": f"{wrong:06d}"}),
            "fresh six-digit",
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        other = Client()
        other.post("/login/", self.credentials)
        self.assertRedirects(self.client.get("/login/verify/"), "/login/")
        self.assertFalse(TOTPDevice.objects.filter(pk=device.pk).exists())
        self.assertNotIn("_auth_user_id", other.session)
