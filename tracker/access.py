"""Password verification starts a short challenge. Only TOTP completes login."""

import base64
import re
import secrets
import time
from io import BytesIO

import qrcode
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.db import transaction
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from django_otp.plugins.otp_totp.models import TOTPDevice
from qrcode.image.svg import SvgPathImage


def require_factor(get_response):
    def middleware(request):
        if request.user.is_authenticated and not request.user.is_verified():
            logout(request)
        return get_response(request)

    return middleware


def qr_data(device):
    out = BytesIO()
    qrcode.make(device.config_url, image_factory=SvgPathImage).save(out)
    return "data:image/svg+xml;base64," + base64.b64encode(out.getvalue()).decode()


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def bootstrap(request):
    if User.objects.exists():
        return redirect("login")
    form = UserCreationForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        # SQLite BEGIN IMMEDIATE serializes two browsers racing to claim a fresh install.
        with transaction.atomic():
            if User.objects.exists():
                return redirect("login")
            user = form.save(commit=False)
            user.is_superuser = user.is_staff = True
            user.save()
        return begin_challenge(request, user, "/")
    return render(request, "bootstrap.html", {"form": form})


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated:
        return redirect("home")
    if not User.objects.exists():
        return redirect("bootstrap")
    target = request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(
        target, allowed_hosts=set(), require_https=True
    ) or not target.startswith("/"):
        target = "/"
    form = AuthenticationForm(
        request, data=request.POST if request.method == "POST" else None
    )
    if form.is_valid():
        return begin_challenge(request, form.get_user(), target)
    return render(request, "login.html", {"form": form})


def begin_challenge(request, user, target, replace=None):
    request.session.flush()
    rotate_token(request)
    with transaction.atomic():
        devices = TOTPDevice.objects.filter(user=user)
        device = devices.filter(confirmed=True).first()
        enrolling = device is None or replace is not None
        if enrolling:
            devices.filter(confirmed=False).delete()
            device = devices.create(user=user, name="Authenticator", confirmed=False)
    request.session["challenge"] = {
        "user": user.pk,
        "hash": user.get_session_auth_hash(),
        "device": device.pk,
        "enroll": enrolling,
        "replace": replace,
        "expires": time.time() + 300,
        "next": target,
    }
    request.session.set_expiry(300)
    return redirect("verify")


def expired(request):
    request.session.flush()
    messages.error(request, "Sign in again to start a new verification.")
    return redirect("login")


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def verify(request):
    if request.user.is_authenticated:
        return redirect("home")
    challenge = request.session.get("challenge")
    if not challenge or challenge["expires"] <= time.time():
        return expired(request)
    enrolling = challenge["enroll"]
    error = ""
    with transaction.atomic():
        device = (
            TOTPDevice.objects.select_related("user")
            .filter(
                pk=challenge["device"],
                user_id=challenge["user"],
                user__is_active=True,
                confirmed=not enrolling,
            )
            .first()
        )
        if not device or not secrets.compare_digest(
            device.user.get_session_auth_hash(), challenge["hash"]
        ):
            return expired(request)
        if request.method == "POST":
            code = request.POST.get("code", "").strip()
            if not device.verify_is_allowed()[0]:
                error = "Too many attempts. Wait a moment before trying again."
            elif re.fullmatch("[0-9]{6}", code) and device.verify_token(code):
                if challenge.get("replace"):
                    old = TOTPDevice.objects.filter(
                        pk=challenge["replace"], user=device.user, confirmed=True
                    )
                    if not old.exists():
                        return expired(request)
                    old.delete()
                if enrolling:
                    device.confirmed = True
                    device.save(update_fields=["confirmed"])
                user = device.user
                user.otp_device = device
                request.session.pop("challenge")
                request.session.set_expiry(None)
                login(request, user)
                return redirect(challenge["next"])
            else:
                error = "Use a fresh six-digit code from your authenticator."
    context = {"error": error, "enroll": enrolling, "username": device.user.username}
    if enrolling:
        context.update(
            qr=qr_data(device), secret=base64.b32encode(device.bin_key).decode()
        )
    return render(request, "verify.html", context)
