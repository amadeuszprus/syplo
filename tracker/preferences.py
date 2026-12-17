import re
import secrets
from urllib.parse import urlsplit

from django import forms
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import (
    PasswordChangeForm,
    SetPasswordForm,
    UserCreationForm,
)
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from django_otp.plugins.otp_totp.models import TOTPDevice

from .access import begin_challenge
from .models import Project
from .views import panel

TOPIC = re.compile(r"[-_A-Za-z0-9]{1,64}")


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ("name",)


class NotifyForm(forms.ModelForm):
    ntfy = forms.URLField(
        required=False,
        assume_scheme="https",
        max_length=200,
        label="Topic address",
        widget=forms.URLInput(attrs={"placeholder": "https://ntfy.sh/my-team-alerts"}),
    )
    ntfy_token = forms.CharField(
        required=False,
        max_length=200,
        label="Access token",
        widget=forms.PasswordInput(
            attrs={"autocomplete": "off", "placeholder": "tk_..."}
        ),
    )
    remove_token = forms.BooleanField(required=False, label="Remove the saved token")
    webhook = forms.URLField(
        required=False,
        assume_scheme="https",
        max_length=200,
        label="Webhook URL",
        widget=forms.URLInput(attrs={"placeholder": "https://example.org/hooks/syplo"}),
    )

    class Meta:
        model = Project
        fields = ("ntfy", "ntfy_token", "webhook")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.saved_token = self.instance.ntfy_token
        if self.saved_token:
            self.fields["ntfy_token"].widget.attrs["placeholder"] = (
                "Leave blank to keep the saved token"
            )

    def clean_ntfy(self):
        url = self.cleaned_data["ntfy"]
        parts = urlsplit(url)
        topic = parts.path.rstrip("/").rpartition("/")[2]
        if url and (parts.query or parts.fragment or not TOPIC.fullmatch(topic)):
            raise forms.ValidationError(
                "Enter the server address followed by the topic name, "
                "for example https://ntfy.sh/my-team-alerts."
            )
        return url.rstrip("/")

    def clean(self):
        data = super().clean()
        if not data.get("ntfy") or data.get("remove_token"):
            data["ntfy_token"] = ""
        elif not data.get("ntfy_token"):
            data["ntfy_token"] = self.saved_token
        return data


class NewMember(UserCreationForm):
    role = forms.ChoiceField(choices=[("member", "Member"), ("admin", "Administrator")])

    class Meta(UserCreationForm.Meta):
        fields = ("username", "email")


def chosen_project(request):
    pk = request.GET.get("project", "")
    if pk.isdecimal() and len(pk) < 19:
        return get_object_or_404(Project, pk=pk)
    return Project.objects.first()


@never_cache
@login_required
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def settings(request, tab):
    project = chosen_project(request)
    admin = request.user.is_superuser
    if tab != "account" and not admin:
        return HttpResponseForbidden()
    action = request.POST.get("action")
    post = request.POST if request.method == "POST" else None
    data = {}
    if tab == "account":
        if action == "replace":
            if not request.user.check_password(request.POST.get("password", "")):
                messages.error(request, "Check your current password.")
                return redirect(request.get_full_path())
            return begin_challenge(
                request,
                request.user,
                request.get_full_path(),
                replace=request.user.otp_device.pk,
            )
        form = PasswordChangeForm(request.user, post)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Password updated.")
            return redirect(request.get_full_path())
    elif tab == "project":
        if not project:
            return redirect("home")
        form = ProjectForm(post if action == "save" else None, instance=project)
        if form.is_valid():
            project.save(update_fields=["name"])
            messages.success(request, "Project saved.")
            return redirect(request.get_full_path())
        if action in ("rotate", "delete"):
            if not request.user.check_password(request.POST.get("password", "")):
                messages.error(request, "Check your current password.")
            elif action == "rotate":
                project.token = secrets.token_hex(32)
                project.save(update_fields=["token"])
                messages.success(request, "Token rotated. Update your CI secret.")
            elif request.POST.get("name") == project.name:
                project.delete()
                messages.success(request, "Project deleted.")
                return redirect("home")
            else:
                messages.error(request, "Enter the exact project name to delete it.")
            return redirect(request.get_full_path())
    elif tab == "notifications":
        if not project:
            return redirect("home")
        data["saved"] = {
            "ntfy": project.ntfy,
            "token": bool(project.ntfy_token),
            "webhook": project.webhook,
        }
        form = NotifyForm(post if action == "notify" else None, instance=project)
        if form.is_valid():
            project.save(update_fields=["ntfy", "ntfy_token", "webhook"])
            messages.success(request, "Notifications saved.")
            return redirect(request.get_full_path())
    else:
        form = NewMember(post if action == "create" else None)
        if form.is_valid():
            member = form.save(commit=False)
            member.is_staff = member.is_superuser = form.cleaned_data["role"] == "admin"
            member.save()
            messages.success(
                request, "Account created. The first sign-in requires an authenticator."
            )
            return redirect(request.get_full_path())
        if action in ("disable", "enable", "reset", "role", "password"):
            member_id = request.POST.get("member", "")
            member = get_object_or_404(
                User.objects.exclude(pk=request.user.pk),
                pk=member_id if member_id.isdecimal() and len(member_id) < 19 else 0,
            )
            if not request.user.check_password(request.POST.get("password", "")):
                messages.error(request, "Check your current password.")
                return redirect(request.get_full_path())
            with transaction.atomic():
                member.refresh_from_db()
                if not User.objects.filter(
                    pk=request.user.pk, is_active=True, is_superuser=True
                ).exists():
                    return HttpResponseForbidden()
                if action == "reset":
                    TOTPDevice.objects.filter(user=member).delete()
                elif action == "password":
                    change = SetPasswordForm(member, request.POST)
                    if change.is_valid():
                        change.save()
                    else:
                        for errors in change.errors.values():
                            for error in errors:
                                messages.error(request, error)
                        return redirect(request.get_full_path())
                elif action == "role":
                    member.is_staff = member.is_superuser = (
                        request.POST.get("role") == "admin"
                    )
                    member.save(update_fields=["is_staff", "is_superuser"])
                else:
                    member.is_active = action == "enable"
                    member.save(update_fields=["is_active"])
                    if not member.is_active:
                        # Keep the factor, but invalidate previous login sessions.
                        for device in TOTPDevice.objects.filter(user=member):
                            device.delete()
                            device.pk = None
                            device.save()
            messages.success(request, "Account updated.")
            return redirect(request.get_full_path())
        data["members"] = User.objects.annotate(
            paired=Exists(
                TOTPDevice.objects.filter(user_id=OuterRef("pk"), confirmed=True)
            )
        ).order_by("username")
    return panel(request, "settings", project, tab=tab, form=form, **data)
