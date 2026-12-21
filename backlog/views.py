from datetime import date, timedelta
from urllib.parse import urlencode

from django.conf import settings as django_settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from capacity import services as capacity_services
from capacity.jira_sync import done_points, ensure_sprints
from capacity.models import Membership, Team
from capacity.views import team_overview
from core.jira import JiraError, clear_cache, get_client
from core.models import AppSettings

from . import services

HORIZONS = [("14", "2 weeks"), ("30", "1 month"), ("120", "4 months")]
BUCKETS = ["Now", "Next", "Later"]


def _projects():
    return list(Team.objects.values_list("jira_project_key", flat=True))


def q(value):
    """Quote a value for JQL."""
    return '"%s"' % str(value).replace("\\", "\\\\").replace('"', '\\"')


def _scope(projects):
    return "project in (%s)" % ", ".join(q(p) for p in projects)


def _jira_page(request, template, build):
    """Render a page whose data comes from Jira; show a clear message when that fails."""
    projects = _projects()
    if not projects:
        return render(request, template, {"error": "No teams yet. The scrum master adds teams under Capacity, Teams."})
    try:
        client = get_client(request.user)
        context = build(client, projects)
    except JiraError as exc:
        context = {"error": str(exc)}
    return render(request, template, context)


def _children(client, epic_keys):
    children = []
    keys = list(epic_keys)
    for start in range(0, len(keys), 100):
        chunk = ", ".join(keys[start : start + 100])
        children.extend(client.items(f"parent in ({chunk})"))
    return children


# -- backlog --------------------------------------------------------------
def backlog(request):
    params = request.GET

    def build(client, projects):
        jql = _scope(projects)
        if params.get("status") != "all":
            jql += " AND statusCategory != Done"
        items = client.items(jql + " ORDER BY Rank")
        options = {
            "teams": sorted({i.project for i in items}),
            "types": sorted({i.type for i in items}),
            "sources": sorted({i.source for i in items if i.source}),
            "solutions": sorted({i.solution for i in items if i.solution}),
            "epics": sorted({(i.parent_key, i.parent_summary) for i in items if i.parent_key}),
        }
        for attr, param in (("project", "team"), ("type", "type"), ("source", "source"), ("solution", "solution"), ("parent_key", "epic")):
            if params.get(param):
                items = [i for i in items if getattr(i, attr) == params[param]]
        return {"items": items[:500], "total": len(items), "options": options, "params": params, "today": date.today()}

    return _jira_page(request, "backlog/backlog.html", build)


# -- epics ----------------------------------------------------------------
def epics(request):
    def build(client, projects):
        epic_items = client.items(_scope(projects) + " AND issuetype = Epic AND statusCategory != Done ORDER BY duedate ASC")
        children = _children(client, [e.key for e in epic_items])
        today = date.today()
        rows = [
            services.epic_progress(e, [c for c in children if c.parent_key == e.key], today) for e in epic_items
        ]
        rows.sort(key=lambda r: (-services.SEVERITY[r["health"]], r["epic"].due or date.max))
        team = request.GET.get("team")
        if team:
            rows = [r for r in rows if r["epic"].project == team]
        return {"rows": rows, "teams": projects, "team": team}

    return _jira_page(request, "backlog/epics.html", build)


def epic_detail(request, key):
    def build(client, projects):
        found = client.items(f'key = "{key}"')
        if not found:
            return {"error": f"{key} was not found in Jira."}
        children = client.items(f'parent = "{key}" ORDER BY Rank')
        row = services.epic_progress(found[0], children, date.today())
        order = {"indeterminate": 0, "new": 1, "done": 2}
        row["children"] = sorted(
            children, key=lambda c: (not c.blocked or c.is_done, not (c in row["overdue"]), order.get(c.status_category, 3), c.key)
        )
        return {"row": row}

    return _jira_page(request, "backlog/epic_detail.html", build)


# -- falling behind -------------------------------------------------------
def _horizon(request, conf):
    """Horizon in days or a date, remembered in the user's session."""
    value = request.GET.get("horizon") or request.session.get("horizon") or str(conf.default_horizon_days)
    request.session["horizon"] = value
    today = date.today()
    try:
        end = date.fromisoformat(value)
    except ValueError:
        try:
            end = today + timedelta(days=int(value))
        except ValueError:
            value, end = str(conf.default_horizon_days), today + timedelta(days=conf.default_horizon_days)
    return value, end


def _forecast(client, items, end, conf):
    today = date.today()
    teams = {t.jira_project_key: t for t in Team.objects.all()}
    cache = {}

    def capacity_for_team(project):
        team = teams.get(project)
        if not team:
            return None
        if project not in cache:
            rate, _ = capacity_services.points_per_manday(team, lambda s: done_points(client, s), conf.velocity_sprints)
            cache[project] = (capacity_services.team_capacity(team, today, end).daily_build, rate)
        return cache[project]

    due = [i for i in items if i.due and i.due <= end]
    return services.forecast(due, today, end, capacity_for_team, conf.at_risk_percent)


def _gaps(client, items):
    epics_by_key = {i.key: i for i in items if i.is_epic}
    missing = sorted({i.parent_key for i in items if i.parent_key and i.parent_key not in epics_by_key})
    if missing:
        epics_by_key.update({e.key: e for e in client.items("key in (%s)" % ", ".join(missing[:100]))})
    return services.data_gaps(items, epics_by_key)


def falling_behind(request):
    conf = AppSettings.load()
    horizon, end = _horizon(request, conf)
    tab = request.GET.get("tab", "due")

    def build(client, projects):
        for team in Team.objects.all():
            ensure_sprints(client, team)
        context = {"horizon": horizon, "horizon_end": end, "horizons": HORIZONS, "tab": tab}
        items = client.items(_scope(projects) + " AND statusCategory != Done ORDER BY duedate")
        team = request.GET.get("team")
        if team:
            items = [i for i in items if i.project == team]
        context.update({"teams": projects, "team": team})
        if tab == "gaps":
            context["gaps"] = _gaps(client, items)
            return context
        rows = _forecast(client, items, end, conf)
        counts = {s: sum(1 for r in rows if r["status"] == s) for s in (services.LATE, services.AT_RISK, services.ON_TRACK, services.NO_FORECAST)}
        context.update({"rows": rows, "epics": services.epic_rollup(rows), "counts": counts})
        return context

    return _jira_page(request, "backlog/falling_behind.html", build)


# -- dashboard ------------------------------------------------------------
def dashboard(request):
    conf = AppSettings.load()
    profile = request.user.profile
    setup = [
        ("Jira site URL set", bool(conf.jira_url), "settings"),
        ("Your Jira token saved", profile.has_jira_token or django_settings.DEMO_JIRA, "my_token"),
        ("Story points and Sprint fields chosen", bool(conf.field_story_points and conf.field_sprint) or django_settings.DEMO_JIRA, "settings"),
        ("At least one team", Team.objects.exists(), "team_new"),
        ("People added to the teams", Membership.objects.exists(), "member_new"),
    ]
    context = {"setup": setup, "setup_done": all(done for _, done, _ in setup)}
    projects = _projects()
    if not projects:
        return render(request, "backlog/dashboard.html", context)
    try:
        client = get_client(request.user)
        today = date.today()
        end = today + timedelta(days=conf.default_horizon_days)
        for team in Team.objects.all():
            ensure_sprints(client, team)
        items = client.items(_scope(projects) + " AND statusCategory != Done ORDER BY duedate")
        rows = _forecast(client, items, end, conf)
        arch = []
        for team in Team.objects.exclude(architecture_sprint=""):
            arch += services.architecture_rows(
                client.items(f"project = {q(team.jira_project_key)} AND sprint = {q(team.architecture_sprint)} ORDER BY priority, duedate"),
                conf.arch_question_label,
            )
        work = [i for i in items if not i.is_epic]
        context.update({
            "today": today,
            "horizon_end": end,
            "late": [r for r in rows if r["status"] == services.LATE],
            "at_risk": [r for r in rows if r["status"] == services.AT_RISK],
            "overdue": [i for i in work if i.due and i.due < today],
            "external": [i for i in work if i.source.lower() == "external"],
            "gaps": _gaps(client, items),
            "questions": [r for r in arch if r["kind"] == "Question"],
            "deliverables": [r for r in arch if r["kind"] == "Deliverable"],
            "epics": services.epic_rollup(rows)[:6],
            "teams": [team_overview(t, client, conf) for t in Team.objects.all()],
            "by_source": services.group_by(items, "source"),
        })
    except JiraError as exc:
        context["error"] = str(exc)
    return render(request, "backlog/dashboard.html", context)


# -- source and solution --------------------------------------------------
def source_solution(request):
    def build(client, projects):
        items = client.items(_scope(projects) + " AND (statusCategory != Done OR resolved >= -90d)")
        team = request.GET.get("team")
        if team:
            items = [i for i in items if i.project == team]
        external = [i for i in items if i.source.lower() == "external" and not i.is_done and not i.is_epic]
        external.sort(key=lambda i: (i.due or date.max, i.key))
        return {
            "by_solution": services.group_by(items, "solution"),
            "by_source": services.group_by(items, "source"),
            "external": external,
            "teams": projects,
            "team": team,
            "today": date.today(),
        }

    return _jira_page(request, "backlog/source_solution.html", build)


# -- architecture ---------------------------------------------------------
def architecture(request):
    conf = AppSettings.load()

    def build(client, projects):
        blocks = []
        for team in Team.objects.exclude(architecture_sprint=""):
            items = client.items(f"project = {q(team.jira_project_key)} AND sprint = {q(team.architecture_sprint)} ORDER BY priority, duedate")
            blocks.append({"team": team, "rows": services.architecture_rows(items, conf.arch_question_label)})
        return {"blocks": blocks, "label": conf.arch_question_label, "today": date.today()}

    return _jira_page(request, "backlog/architecture.html", build)


# -- priorities -----------------------------------------------------------
def priorities(request):
    conf = AppSettings.load()

    def build(client, projects):
        if not conf.field_horizon:
            return {"error": "Set the Horizon field id under Settings first (a select field with Now, Next and Later)."}
        epic_items = client.items(_scope(projects) + " AND issuetype = Epic AND statusCategory != Done ORDER BY Rank")
        team = request.GET.get("team")
        if team:
            epic_items = [e for e in epic_items if e.project == team]
        columns = [(b, [e for e in epic_items if e.horizon == b]) for b in BUCKETS]
        unsorted = [e for e in epic_items if e.horizon not in BUCKETS]
        return {"columns": columns, "unsorted": unsorted, "buckets": BUCKETS, "teams": projects, "team": team}

    return _jira_page(request, "backlog/priorities.html", build)


@require_POST
def priorities_move(request):
    conf = AppSettings.load()
    key, bucket = request.POST.get("key", ""), request.POST.get("bucket", "")
    ajax = request.headers.get("X-Requested-With") == "fetch"
    if bucket not in BUCKETS or not conf.field_horizon:
        if ajax:
            return HttpResponse("Unknown bucket", status=400)
        messages.error(request, "Unknown bucket.")
        return redirect("priorities")
    try:
        get_client(request.user).set_field(key, conf.field_horizon, {"value": bucket})
        clear_cache()
    except JiraError as exc:
        if ajax:
            return HttpResponse(str(exc), status=502)
        messages.error(request, str(exc))
    else:
        if ajax:
            return HttpResponse("ok")
        messages.success(request, f"{key} moved to {bucket}.")
    team = request.POST.get("team")
    url = reverse("priorities")
    return redirect(f"{url}?{urlencode({'team': team})}" if team else url)
