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


def home(request):
    return render(request, "core/home.html")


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
    form = AppSettingsForm(request.POST or None, instance=conf)
    if request.method == "POST" and form.is_valid():
        form.save()
        clear_cache()
        messages.success(request, "Settings saved.")
        return redirect("settings")
    jira_fields, error = [], None
    if request.GET.get("fields"):
        try:
            jira_fields = sorted(
                (f for f in get_client(request.user).fields() if f.get("custom")), key=lambda f: f.get("name", "").lower()
            )
        except JiraError as exc:
            error = str(exc)
    return render(request, "core/settings.html", {"form": form, "jira_fields": jira_fields, "error": error})


@require_POST
def refresh(request):
    clear_cache()
    messages.info(request, "Fresh data will be read from Jira.")
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = "home"
    return redirect(target)
