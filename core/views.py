from django.contrib import messages
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .decorators import sm_required
from .forms import AppSettingsForm, JiraTokenForm, NewUserForm
from .jira import JiraError, clear_cache, get_client
from .models import AppSettings, Profile


def healthz(request):
    return HttpResponse("ok")


def my_token(request):
    profile = request.user.profile
    form = JiraTokenForm(request.POST or None, initial={"jira_email": profile.jira_email})
    if request.method == "POST" and form.is_valid():
        profile.jira_email = form.cleaned_data["jira_email"]
        if form.cleaned_data["jira_token"]:
            profile.set_jira_token(form.cleaned_data["jira_token"])
        profile.save()
        try:
            me = get_client(request.user).myself()
            messages.success(request, f"Connected to Jira as {me.get('displayName', 'you')}.")
        except JiraError as exc:
            messages.error(request, str(exc))
            return redirect("my_token")
        target = request.POST.get("next", "")
        if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
            return redirect(target)
        return redirect("my_token")
    return render(request, "core/my_token.html", {"form": form, "profile": profile})


@sm_required
def users(request):
    form = NewUserForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.create_user(form.cleaned_data["username"], password=form.cleaned_data["password"])
        user.profile.role = form.cleaned_data["role"]
        user.profile.save()
        messages.success(request, f"{user.username} can now log in.")
        return redirect("users")
    people = Profile.objects.select_related("user").order_by("user__username")
    return render(request, "core/users.html", {"form": form, "people": people})


@sm_required
@require_POST
def user_role(request, pk):
    profile = Profile.objects.get(pk=pk)
    role = request.POST.get("role")
    if role in dict(Profile.ROLES):
        profile.role = role
        profile.save()
    return redirect("users")


@sm_required
def app_settings(request):
    conf = AppSettings.load()
    jira_fields, error = None, None
    if conf.jira_url:
        try:
            jira_fields = get_client(request.user).custom_fields()
        except JiraError as exc:
            error = f"Could not read the field list from Jira, so the fields are plain text for now. {exc}"
    form = AppSettingsForm(request.POST or None, instance=conf, jira_fields=jira_fields)
    if request.method == "POST" and form.is_valid():
        form.save()
        clear_cache()
        messages.success(request, "Settings saved.")
        return redirect("settings")
    return render(request, "core/settings.html", {"form": form, "error": error, "has_field_list": bool(jira_fields)})


@require_POST
def refresh(request):
    clear_cache()
    messages.info(request, "Fresh data will be read from Jira.")
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = "home"
    return redirect(target)
