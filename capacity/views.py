from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from core.decorators import sm_required
from core.jira import JiraError, get_client
from core.models import AppSettings

from . import services
from .forms import HolidayForm, MemberForm, TeamForm
from .jira_sync import ensure_sprints, roster_upcoming, sprint_stats, sync_sprints
from .models import DayPlan, Holiday, Member, Membership, Sprint, Team

ACTIVITIES = [DayPlan.BUILD, DayPlan.RUN, DayPlan.TRAINING, DayPlan.LEAVE]


def _client(request):
    try:
        return get_client(request.user), None
    except JiraError as exc:
        return None, str(exc)


def _sync_all(client):
    """Keep every team's sprints current; Jira problems are shown, not raised."""
    if not client:
        return None
    try:
        for team in Team.objects.all():
            ensure_sprints(client, team)
    except JiraError as exc:
        return str(exc)
    return None


# -- teams, members, holidays ---------------------------------------------
def teams(request):
    return render(
        request,
        "capacity/teams.html",
        {
            "teams": Team.objects.prefetch_related("memberships__member"),
            "members": Member.objects.prefetch_related("memberships__team"),
            "holidays": Holiday.objects.filter(date__gte=date.today())[:20],
            "holiday_form": HolidayForm(),
        },
    )


@sm_required
def team_edit(request, pk=None):
    team = get_object_or_404(Team, pk=pk) if pk else None
    client, error = _client(request)
    lookups = {}
    if client:
        try:
            lookups["projects"] = client.projects()
            project = request.POST.get("jira_project_key") or (team.jira_project_key if team else "")
            lookups["boards"] = client.boards(project) if project else []
            board = request.POST.get("board_id") or (team.board_id if team else None)
            lookups["sprint_names"] = [s["name"] for s in client.board_sprints(int(board))] if board else []
        except (JiraError, ValueError) as exc:
            error, lookups = str(exc), {}
    old_fte = team.run_fte if team else None
    form = TeamForm(request.POST or None, instance=team, **lookups)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        if client:
            try:
                sync_sprints(client, saved)
            except JiraError as exc:
                messages.error(request, str(exc))
        elif old_fte != saved.run_fte:
            roster_upcoming(saved)
        messages.success(request, f"{saved.name} saved. Sprints and run roster are up to date.")
        return redirect("teams")
    return render(
        request, "capacity/team_form.html", {"form": form, "title": team.name if team else "New team", "error": error, "team": team}
    )


@sm_required
def team_delete(request, pk):
    team = get_object_or_404(Team, pk=pk)
    if request.method == "POST":
        team.delete()
        messages.success(request, f"{team.name} removed. Nothing changed in Jira.")
        return redirect("teams")
    return render(request, "capacity/confirm.html", {"title": f"Remove {team.name}?", "text": "This removes the team, its sprints and its day plans from Backlog Desk. Jira is not touched."})


def lookup_boards(request):
    client, error = _client(request)
    project = request.GET.get("jira_project_key", "")
    boards = []
    if client and project:
        try:
            boards = client.boards(project)
        except JiraError as exc:
            error = str(exc)
    html = render_to_string("capacity/_options.html", {
        "options": [(b["id"], f'{b["name"]} ({b["type"]})') for b in boards],
        "empty": error or ("No boards in this project" if project else "Choose the project first"),
    })
    response = HttpResponse(html)
    response["HX-Trigger-After-Settle"] = "boardsLoaded"
    return response


def lookup_sprints(request):
    client, error = _client(request)
    names = []
    try:
        board = int(request.GET.get("board_id", "0"))
    except ValueError:
        board = 0
    if client and board:
        try:
            names = sorted({s["name"] for s in client.board_sprints(board)})
        except JiraError as exc:
            error = str(exc)
    return render(request, "capacity/_options.html", {"options": [("", "None")] + [(n, n) for n in names], "empty": error or "None"})


@sm_required
def member_edit(request, pk=None):
    member = get_object_or_404(Member, pk=pk) if pk else None
    client, error = _client(request)
    users = None
    if client:
        try:
            users = client.assignable_users(Team.objects.values_list("jira_project_key", flat=True))
        except JiraError as exc:
            error = str(exc)
    form = MemberForm(request.POST or None, instance=member, users=users)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        for team in saved.teams.all():
            roster_upcoming(team)
        messages.success(request, f"{saved.name} saved.")
        return redirect("teams")
    return render(request, "capacity/member_form.html", {"form": form, "title": member.name if member else "New person", "error": error})


@sm_required
@require_POST
def holiday_add(request):
    form = HolidayForm(request.POST)
    if form.is_valid():
        form.save()
        for team in Team.objects.all():
            roster_upcoming(team)
        messages.success(request, "Day off added for everyone.")
    else:
        messages.error(request, "That date is already a day off.")
    return redirect("teams")


@sm_required
@require_POST
def holiday_delete(request, pk):
    Holiday.objects.filter(pk=pk, automatic=False).delete()
    return redirect("teams")


# -- day planner ----------------------------------------------------------
def _cell(team, plan):
    if plan is None:
        return {"code": "", "label": "Not planned: Build by team share", "editable": True}
    if plan.activity in (DayPlan.LEAVE, DayPlan.TRAINING) or plan.team_id == team.pk:
        label = plan.get_activity_display() + (" (run roster)" if plan.from_roster else "")
        return {"code": plan.activity, "label": label, "editable": True, "roster": plan.from_roster}
    return {"code": "O", "label": f"{plan.get_activity_display()} for {plan.team}", "editable": False}


def _planner_context(team, sprint):
    days = services.working_days(sprint.start, sprint.end)
    memberships = list(Membership.objects.filter(team=team, member__active=True).select_related("member"))
    plans = {
        (p.member_id, p.date, p.half): p
        for p in DayPlan.objects.filter(member__in=[m.member for m in memberships], date__range=(sprint.start, sprint.end)).select_related("team")
    }
    rows = []
    for ms in memberships:
        cells = []
        for day in days:
            for half in (DayPlan.AM, DayPlan.PM):
                cell = _cell(team, plans.get((ms.member_id, day, half)))
                cell.update({"member": ms.member, "day": day, "half": half})
                cells.append(cell)
        rows.append({"membership": ms, "cells": cells})
    return {"days": days, "rows": rows, "cap": services.team_capacity(team, sprint.start, sprint.end), "today": date.today()}


def planner(request, team_id=None, sprint_id=None):
    team_list = list(Team.objects.all())
    if not team_list:
        return render(request, "capacity/planner.html", {"teams": []})
    team = get_object_or_404(Team, pk=team_id) if team_id else team_list[0]
    client, error = _client(request)
    try:
        if client:
            ensure_sprints(client, team)
    except JiraError as exc:
        error = str(exc)
    sprints = list(team.sprints.exclude(state="closed").exclude(start__isnull=True).exclude(end__isnull=True))
    sprint = get_object_or_404(Sprint, pk=sprint_id, team=team) if sprint_id else (sprints[0] if sprints else None)
    context = {"team": team, "teams": team_list, "sprint": sprint, "sprints": sprints, "error": error, "activities": DayPlan.ACTIVITIES}
    if sprint:
        context.update(_planner_context(team, sprint))
    return render(request, "capacity/planner.html", context)


def planner_summary(request, team_id, sprint_id):
    team = get_object_or_404(Team, pk=team_id)
    sprint = get_object_or_404(Sprint, pk=sprint_id, team=team)
    return render(request, "capacity/_planner_summary.html", {"cap": services.team_capacity(team, sprint.start, sprint.end), "team": team})


@sm_required
@require_POST
def planner_cell(request, team_id):
    """Paint one half day with the chosen activity ('' clears it)."""
    team = get_object_or_404(Team, pk=team_id)
    member = get_object_or_404(Member, pk=request.POST["member"])
    day = date.fromisoformat(request.POST["day"])
    half = request.POST["half"]
    activity = request.POST.get("activity", "")
    plan = DayPlan.objects.filter(member=member, date=day, half=half).first()
    foreign = plan and plan.team_id not in (None, team.pk) and plan.activity in (DayPlan.BUILD, DayPlan.RUN)
    if not foreign:
        if activity in ACTIVITIES:
            plan, _ = DayPlan.objects.update_or_create(
                member=member, date=day, half=half,
                defaults={"activity": activity, "team": None if activity in (DayPlan.LEAVE, DayPlan.TRAINING) else team, "from_roster": False},
            )
        elif plan:
            plan.delete()
            plan = None
        # Keep run duty covered around the change.
        for t in member.teams.all():
            services.fill_roster(t, day, day)
        plan = DayPlan.objects.filter(member=member, date=day, half=half).select_related("team").first()
    cell = _cell(team, plan)
    cell.update({"member": member, "day": day, "half": half})
    response = render(request, "capacity/_cell.html", {"cell": cell, "team": team})
    response["HX-Trigger"] = "planChanged"
    return response


# -- sprints, velocity and capacity ---------------------------------------
def _velocity(client, team, conf, closed):
    history = []
    for sprint in closed:
        stats = sprint_stats(client, sprint)
        cap = services.team_capacity(team, sprint.start, sprint.end)
        rate = Decimal(str(stats["completed"])) / cap.build if cap.build else None
        history.append({"sprint": sprint, "committed": stats["committed"], "completed": stats["completed"], "build": cap.build, "rate": rate})
    rates = [h["rate"] for h in history[: conf.velocity_sprints] if h["rate"] is not None]
    rate = sum(rates) / len(rates) if rates else None
    return rate, history


def team_overview(team, client, conf):
    """Everything the sprint pages and the dashboard show for one team."""
    closed = list(team.sprints.filter(state="closed").exclude(start__isnull=True).exclude(end__isnull=True).order_by("-end")[:6])
    rate, history = _velocity(client, team, conf, closed)
    top = max([max(h["committed"], h["completed"]) for h in history] + [1])
    for h in history:
        h["committed_pct"] = h["committed"] / top * 100
        h["completed_pct"] = h["completed"] / top * 100
    upcoming = []
    for sprint in team.sprints.exclude(state="closed").exclude(start__isnull=True).exclude(end__isnull=True)[:4]:
        cap = services.team_capacity(team, sprint.start, sprint.end)
        stats = sprint_stats(client, sprint)
        capacity_points = cap.build * rate if rate else None
        planned = Decimal(str(stats["committed"]))
        load = planned / capacity_points * 100 if capacity_points else None
        days = services.working_days(sprint.start, sprint.end)
        upcoming.append({
            "sprint": sprint, "cap": cap, "stats": stats, "capacity_points": capacity_points, "planned": planned, "load": load,
            "days_left": sum(1 for d in days if d >= date.today()), "days_total": len(days),
            "done_pct": (stats["completed"] / stats["committed"] * 100) if stats["committed"] else 0,
        })
    return {"team": team, "rate": rate, "history": list(reversed(history)), "upcoming": upcoming}


def capacity(request):
    conf = AppSettings.load()
    client, error = _client(request)
    error = error or _sync_all(client)
    blocks = []
    if client and not error:
        try:
            blocks = [team_overview(team, client, conf) for team in Team.objects.all()]
        except JiraError as exc:
            error = str(exc)
    return render(request, "capacity/capacity.html", {"blocks": blocks, "error": error, "has_teams": Team.objects.exists()})


def split(request):
    conf = AppSettings.load()
    team_list = list(Team.objects.all())
    team = get_object_or_404(Team, pk=request.GET["team"]) if request.GET.get("team") else (team_list[0] if team_list else None)
    context = {"teams": team_list, "team": team}
    if not team:
        return render(request, "capacity/split.html", context)
    client, error = _client(request)
    if error:
        context["error"] = error
        return render(request, "capacity/split.html", context)
    try:
        ensure_sprints(client, team)
        sprints = list(team.sprints.exclude(start__isnull=True).exclude(end__isnull=True).order_by("-start")[:10])
        current = [s for s in sprints if s.state != "closed"]
        sprint = (
            get_object_or_404(Sprint, pk=request.GET["sprint"], team=team) if request.GET.get("sprint")
            else (current[-1] if current else (sprints[0] if sprints else None))
        )
        context.update({"sprints": sprints, "sprint": sprint})
        if not sprint:
            return render(request, "capacity/split.html", context)
        closed = list(team.sprints.filter(state="closed").exclude(start__isnull=True).exclude(end__isnull=True).order_by("-end")[: conf.velocity_sprints])
        rate, _ = _velocity(client, team, conf, closed)
        stats = sprint_stats(client, sprint)
    except JiraError as exc:
        context["error"] = str(exc)
        return render(request, "capacity/split.html", context)
    items = stats["items"]
    cap = services.team_capacity(team, sprint.start, sprint.end)
    capacity_points = cap.build * rate if rate else None
    epic_names = {i.parent_key: f"{i.parent_key} {i.parent_summary}" for i in items if i.parent_key}
    palette = ["bg-indigo-500", "bg-sky-500", "bg-emerald-500", "bg-amber-500", "bg-rose-500", "bg-violet-500", "bg-teal-500", "bg-orange-500"]
    groups = []
    for title, key in (("Solution", lambda i: i.solution), ("Source", lambda i: i.source), ("Epic", lambda i: epic_names.get(i.parent_key, ""))):
        rows = services.split(items, key, rate, capacity_points)
        for n, row in enumerate(rows):
            row["color"] = "bg-slate-200" if row.get("unused") else palette[n % len(palette)]
        groups.append((title, rows))
    context.update({
        "cap": cap, "rate": rate, "capacity_points": capacity_points, "planned": Decimal(str(stats["committed"])),
        "groups": groups, "unpointed": stats["unpointed"],
    })
    return render(request, "capacity/split.html", context)
