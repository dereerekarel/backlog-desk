from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.decorators import sm_required
from core.jira import JiraError, get_client
from core.models import AppSettings

from . import services
from .forms import HolidayForm, MemberForm, TeamForm
from .jira_sync import done_points, sprint_items, sync_sprints
from .models import DayPlan, Holiday, Member, Membership, Sprint, Team

CYCLE = ["", DayPlan.BUILD, DayPlan.RUN, DayPlan.TRAINING, DayPlan.LEAVE]


# -- teams, members, holidays ---------------------------------------------
def teams(request):
    return render(
        request,
        "capacity/teams.html",
        {
            "teams": Team.objects.prefetch_related("memberships__member"),
            "members": Member.objects.prefetch_related("memberships__team"),
            "holidays": Holiday.objects.filter(date__gte=date.today())[:30],
            "holiday_form": HolidayForm(),
        },
    )


@sm_required
def team_edit(request, pk=None):
    team = get_object_or_404(Team, pk=pk) if pk else None
    form = TeamForm(request.POST or None, instance=team)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Team saved.")
        return redirect("teams")
    return render(request, "capacity/form.html", {"form": form, "title": "Team" if team else "New team"})


@sm_required
def member_edit(request, pk=None):
    member = get_object_or_404(Member, pk=pk) if pk else None
    form = MemberForm(request.POST or None, instance=member)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Member saved.")
        return redirect("teams")
    return render(request, "capacity/member_form.html", {"form": form, "title": member.name if member else "New member"})


@sm_required
@require_POST
def holiday_add(request):
    form = HolidayForm(request.POST)
    if form.is_valid():
        form.save()
        messages.success(request, "Day off added for everyone.")
    else:
        messages.error(request, "That date is already a day off.")
    return redirect("teams")


@sm_required
@require_POST
def holiday_delete(request, pk):
    Holiday.objects.filter(pk=pk, automatic=False).delete()
    return redirect("teams")


@sm_required
@require_POST
def sprints_sync(request, team_id):
    team = get_object_or_404(Team, pk=team_id)
    try:
        count = sync_sprints(get_client(request.user), team)
        messages.success(request, f"{count} sprints read from the {team.name} board.")
    except JiraError as exc:
        messages.error(request, str(exc))
    if request.POST.get("back") == "capacity":
        return redirect("capacity")
    return redirect("planner_team", team.pk)


# -- day planner ----------------------------------------------------------
def _pick_sprint(team, sprint_id=None):
    sprints = list(team.sprints.exclude(state="closed").exclude(start__isnull=True))
    if sprint_id:
        return get_object_or_404(Sprint, pk=sprint_id, team=team), sprints
    return (sprints[0] if sprints else None), sprints


def _cell(member, day, half, team, plan):
    if plan is None:
        return {"code": "", "label": "", "editable": True}
    if plan.activity in (DayPlan.LEAVE, DayPlan.TRAINING) or plan.team_id == team.pk:
        return {"code": plan.activity, "label": plan.get_activity_display(), "editable": True, "roster": plan.from_roster}
    return {"code": "O", "label": f"{plan.get_activity_display()} for {plan.team}", "editable": False}


def planner(request, team_id, sprint_id=None):
    team = get_object_or_404(Team, pk=team_id)
    sprint, sprints = _pick_sprint(team, sprint_id)
    context = {"team": team, "teams": Team.objects.all(), "sprint": sprint, "sprints": sprints}
    if sprint:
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
                    cell = _cell(ms.member, day, half, team, plans.get((ms.member_id, day, half)))
                    cell.update({"member": ms.member, "day": day, "half": half})
                    cells.append(cell)
            rows.append({"membership": ms, "cells": cells})
        context.update({"days": days, "rows": rows, "cap": services.team_capacity(team, sprint.start, sprint.end)})
    return render(request, "capacity/planner.html", context)


@sm_required
@require_POST
def planner_cell(request, team_id):
    team = get_object_or_404(Team, pk=team_id)
    member = get_object_or_404(Member, pk=request.POST["member"])
    day = date.fromisoformat(request.POST["day"])
    half = request.POST["half"]
    plan = DayPlan.objects.filter(member=member, date=day, half=half).first()
    current = plan.activity if plan and (plan.team_id == team.pk or plan.activity in (DayPlan.LEAVE, DayPlan.TRAINING)) else ""
    if plan and not current:  # planned for another team: leave it alone
        cell = _cell(member, day, half, team, plan)
    else:
        nxt = CYCLE[(CYCLE.index(current) + 1) % len(CYCLE)]
        if not nxt:
            if plan:
                plan.delete()
            plan = None
        else:
            plan, _ = DayPlan.objects.update_or_create(
                member=member, date=day, half=half,
                defaults={"activity": nxt, "team": None if nxt in (DayPlan.LEAVE, DayPlan.TRAINING) else team, "from_roster": False},
            )
        cell = _cell(member, day, half, team, plan)
    cell.update({"member": member, "day": day, "half": half})
    return render(request, "capacity/_cell.html", {"cell": cell, "team": team})


@sm_required
@require_POST
def roster_fill(request, team_id, sprint_id):
    team = get_object_or_404(Team, pk=team_id)
    sprint = get_object_or_404(Sprint, pk=sprint_id, team=team)
    gaps = services.fill_roster(team, sprint.start, sprint.end)
    if gaps:
        messages.warning(request, f"Run duty is not covered on {len(gaps)} day(s): " + ", ".join(d.strftime("%a %d %b") for d in gaps))
    else:
        messages.success(request, "Run roster filled for the whole sprint.")
    return redirect("planner", team.pk, sprint.pk)


# -- capacity and split ---------------------------------------------------
def _rate(client, team, conf):
    return services.points_per_manday(team, lambda s: done_points(client, s), conf.velocity_sprints)


def capacity(request):
    conf = AppSettings.load()
    error, client = None, None
    try:
        client = get_client(request.user)
    except JiraError as exc:
        error = str(exc)
    blocks = []
    for team in Team.objects.all():
        rate, history = (None, [])
        if client:
            try:
                rate, history = _rate(client, team, conf)
            except JiraError as exc:
                error = str(exc)
        rows = []
        for sprint in team.sprints.exclude(state="closed").exclude(start__isnull=True)[:4]:
            cap = services.team_capacity(team, sprint.start, sprint.end)
            capacity_points = cap.build * rate if rate else None
            planned = None
            if client and not error:
                try:
                    planned = Decimal(str(sum(i.points for i in sprint_items(client, sprint) if not i.is_epic)))
                except JiraError as exc:
                    error = str(exc)
            load = (planned / capacity_points * 100) if planned is not None and capacity_points else None
            rows.append({"sprint": sprint, "cap": cap, "capacity_points": capacity_points, "planned": planned, "load": load})
        blocks.append({"team": team, "rate": rate, "history": history, "rows": rows})
    return render(request, "capacity/capacity.html", {"blocks": blocks, "error": error})


def split(request):
    conf = AppSettings.load()
    team_list = list(Team.objects.all())
    team = get_object_or_404(Team, pk=request.GET["team"]) if request.GET.get("team") else (team_list[0] if team_list else None)
    context = {"teams": team_list, "team": team}
    if not team:
        return render(request, "capacity/split.html", context)
    sprints = list(team.sprints.exclude(state="closed").exclude(start__isnull=True))
    sprint = get_object_or_404(Sprint, pk=request.GET["sprint"], team=team) if request.GET.get("sprint") else (sprints[0] if sprints else None)
    context.update({"sprints": sprints, "sprint": sprint})
    if not sprint:
        return render(request, "capacity/split.html", context)
    try:
        client = get_client(request.user)
        rate, _ = _rate(client, team, conf)
        items = [i for i in sprint_items(client, sprint) if not i.is_epic]
    except JiraError as exc:
        context["error"] = str(exc)
        return render(request, "capacity/split.html", context)
    cap = services.team_capacity(team, sprint.start, sprint.end)
    capacity_points = cap.build * rate if rate else None
    epic_names = {i.parent_key: f"{i.parent_key} {i.parent_summary}" for i in items if i.parent_key}
    context.update(
        {
            "cap": cap,
            "rate": rate,
            "capacity_points": capacity_points,
            "planned": sum(Decimal(str(i.points)) for i in items),
            "groups": [
                ("Solution", services.split(items, lambda i: i.solution, rate, capacity_points)),
                ("Source", services.split(items, lambda i: i.source, rate, capacity_points)),
                ("Epic", services.split(items, lambda i: epic_names.get(i.parent_key, ""), rate, capacity_points)),
            ],
            "unpointed": [i for i in items if not i.has_points],
        }
    )
    return render(request, "capacity/split.html", context)
