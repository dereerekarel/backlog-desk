from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from capacity import services as capacity_services
from capacity.jira_sync import done_points
from capacity.models import Team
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
        return {"items": items[:500], "total": len(items), "options": options, "params": params}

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
        return {"rows": rows}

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


def falling_behind(request):
    conf = AppSettings.load()
    horizon, end = _horizon(request, conf)
    tab = request.GET.get("tab", "due")

    def build(client, projects):
        today = date.today()
        context = {"horizon": horizon, "horizon_end": end, "horizons": HORIZONS, "tab": tab}
        if tab == "gaps":
            items = client.items(_scope(projects) + " AND statusCategory != Done ORDER BY project, duedate")
            epics_by_key = {i.key: i for i in items if i.is_epic}
            missing = {i.parent_key for i in items if i.parent_key and i.parent_key not in epics_by_key}
            if missing:
                epics_by_key.update({e.key: e for e in client.items("key in (%s)" % ", ".join(sorted(missing)[:100]))})
            context["gaps"] = services.data_gaps(items, epics_by_key)
            return context
        items = client.items(_scope(projects) + f' AND statusCategory != Done AND duedate <= "{end.isoformat()}" ORDER BY duedate')
        teams = {t.jira_project_key: t for t in Team.objects.all()}
        cache = {}

        def capacity_for_team(project):
            team = teams.get(project)
            if not team:
                return None
            if project not in cache:
                rate, _ = capacity_services.points_per_manday(team, lambda s: done_points(client, s), conf.velocity_sprints)
                cap = capacity_services.team_capacity(team, today, end)
                cache[project] = (cap.daily_build, rate)
            return cache[project]

        rows = services.forecast(items, today, end, capacity_for_team, conf.at_risk_percent)
        context.update({"rows": rows, "epics": services.epic_rollup(rows)})
        return context

    return _jira_page(request, "backlog/falling_behind.html", build)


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
    if bucket not in BUCKETS or not conf.field_horizon:
        messages.error(request, "Unknown bucket.")
        return redirect("priorities")
    try:
        get_client(request.user).update_fields(key, {conf.field_horizon: {"value": bucket}})
        clear_cache()
        messages.success(request, f"{key} moved to {bucket}.")
    except JiraError as exc:
        messages.error(request, str(exc))
    team = request.POST.get("team")
    url = reverse("priorities")
    return redirect(f"{url}?{urlencode({'team': team})}" if team else url)
