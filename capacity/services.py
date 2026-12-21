"""Capacity rules, kept free of HTTP so they are easy to test.

Rules
- A working day is Monday to Friday and not a holiday. It is one manday: a
  morning and an afternoon of 0.5 each.
- A planned half day counts for its activity. Build and Run count for the team
  on the plan; Leave and Training count for every team of the member, weighted
  by the member's share.
- A half day nobody planned counts as Build, divided over the member's teams by
  their share.
- Every team has a run duty of `run_fte` per working day. On a day where the
  roster did not plan enough Run, the missing part is taken from Build.
- Scrum events take `scrum_events_percent` of every day's Build and Run.
  Leave and Training are not reduced.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import holidays as holiday_lib
from django.conf import settings

from .models import DayPlan, Holiday, Membership, Sprint, Team

HALF = Decimal("0.5")
ZERO = Decimal("0")
ACTIVITY_NAMES = dict(DayPlan.ACTIVITIES)


# -- calendar -------------------------------------------------------------
def ensure_holidays(years):
    for year in years:
        if Holiday.objects.filter(automatic=True, date__year=year).exists():
            continue
        for day, name in holiday_lib.country_holidays(settings.HOLIDAY_COUNTRY, years=year).items():
            Holiday.objects.get_or_create(date=day, defaults={"name": name, "automatic": True})


def working_days(start: date, end: date) -> list[date]:
    if not start or not end or end < start:
        return []
    ensure_holidays(range(start.year, end.year + 1))
    off = set(Holiday.objects.filter(date__range=(start, end)).values_list("date", flat=True))
    days, day = [], start
    while day <= end:
        if day.weekday() < 5 and day not in off:
            days.append(day)
        day += timedelta(days=1)
    return days


# -- capacity per day -----------------------------------------------------
@dataclass
class Capacity:
    days: int = 0
    build: Decimal = ZERO
    run: Decimal = ZERO
    training: Decimal = ZERO
    leave: Decimal = ZERO
    scrum: Decimal = ZERO
    run_needed: Decimal = ZERO
    run_gap_days: list[date] = field(default_factory=list)
    daily_build: dict = field(default_factory=dict)

    @property
    def total(self):
        return self.build + self.run + self.training + self.leave + self.scrum

    @property
    def roster_complete(self):
        return not self.run_gap_days


def _load(team: Team, days: list[date]):
    memberships = list(
        Membership.objects.filter(team=team, member__active=True).select_related("member")
    )
    member_ids = [m.member_id for m in memberships]
    shares = defaultdict(dict)  # member_id -> {team_id: share}
    for ms in Membership.objects.filter(member_id__in=member_ids, member__active=True):
        shares[ms.member_id][ms.team_id] = ms.share
    plans = {}
    if days:
        for p in DayPlan.objects.filter(member_id__in=member_ids, date__range=(days[0], days[-1])):
            plans[(p.member_id, p.date, p.half)] = p
    return memberships, shares, plans


def _weight(shares, member_id, team_id):
    total = sum(shares[member_id].values()) or 100
    return Decimal(shares[member_id].get(team_id, 0)) / Decimal(total)


def team_capacity(team: Team, start: date, end: date) -> Capacity:
    days = working_days(start, end)
    memberships, shares, plans = _load(team, days)
    cap = Capacity(days=len(days))
    run_fte = Decimal(team.run_fte)
    factor = 1 - Decimal(team.scrum_events_percent or 0) / 100
    for day in days:
        build = run = ZERO
        for ms in memberships:
            weight = _weight(shares, ms.member_id, team.pk)
            for half in (DayPlan.AM, DayPlan.PM):
                plan = plans.get((ms.member_id, day, half))
                if plan is None:
                    build += HALF * weight
                elif plan.activity in (DayPlan.LEAVE, DayPlan.TRAINING):
                    if plan.activity == DayPlan.LEAVE:
                        cap.leave += HALF * weight
                    else:
                        cap.training += HALF * weight
                elif plan.team_id == team.pk:
                    if plan.activity == DayPlan.RUN:
                        run += HALF
                    else:
                        build += HALF
        if run < run_fte:
            missing = min(run_fte - run, build)
            build -= missing
            run += missing
            if day >= date.today():
                cap.run_gap_days.append(day)
        scrum = (build + run) * (1 - factor)
        build *= factor
        run *= factor
        cap.scrum += scrum
        cap.build += build
        cap.run += run
        cap.run_needed += run_fte
        cap.daily_build[day] = build
    return cap


# -- run roster -----------------------------------------------------------
def _weekday_index(day: date) -> int:
    """Count of weekdays since a fixed Monday, so the rotation continues across sprints."""
    delta = (day - date(2024, 1, 1)).days
    return (delta // 7) * 5 + min(day.weekday(), 4)


def fill_roster(team: Team, start: date, end: date) -> list[date]:
    """Plan Run half days round robin, only in half days nobody planned yet.

    Returns the working days that still lack run cover.
    """
    DayPlan.objects.filter(team=team, from_roster=True, date__range=(start, end)).delete()
    days = working_days(start, end)
    memberships, _shares, plans = _load(team, days)
    members = [ms.member for ms in memberships]
    halves_needed = int(Decimal(team.run_fte) * 2)
    gaps = []
    if not members:
        return days if halves_needed else []
    for day in days:
        already = sum(
            1 for m in members for h in (DayPlan.AM, DayPlan.PM)
            if (p := plans.get((m.pk, day, h))) and p.team_id == team.pk and p.activity == DayPlan.RUN
        )
        needed = halves_needed - already
        offset = _weekday_index(day) % len(members)
        for member in members[offset:] + members[:offset]:
            if needed <= 0:
                break
            for half in (DayPlan.AM, DayPlan.PM):
                if needed <= 0:
                    break
                if (member.pk, day, half) in plans:
                    continue
                plan = DayPlan.objects.create(
                    member=member, date=day, half=half, team=team, activity=DayPlan.RUN, from_roster=True
                )
                plans[(member.pk, day, half)] = plan
                needed -= 1
        if needed > 0:
            gaps.append(day)
    return gaps


# -- velocity -------------------------------------------------------------
def points_per_manday(team: Team, done_points_for_sprint, how_many: int = 3):
    """Average story points per build manday over the last closed sprints.

    `done_points_for_sprint(sprint)` returns the story points finished in that
    sprint; it is passed in so this function stays free of Jira calls.
    Returns (rate, rows) where rows explain the average.
    """
    sprints = list(
        Sprint.objects.filter(team=team, state="closed", start__isnull=False, end__isnull=False).order_by("-end")[:how_many]
    )
    rows, rates = [], []
    for sprint in sprints:
        cap = team_capacity(team, sprint.start, sprint.end)
        points = Decimal(str(done_points_for_sprint(sprint)))
        rate = points / cap.build if cap.build else None
        rows.append({"sprint": sprint, "points": points, "build": cap.build, "rate": rate})
        if rate is not None:
            rates.append(rate)
    average = sum(rates) / len(rates) if rates else None
    return average, rows


# -- split of a sprint ----------------------------------------------------
def split(items, key, rate, capacity_points):
    """Group planned items by `key` (solution, source or epic) into rows for the PO."""
    groups = defaultdict(Decimal)
    for item in items:
        groups[key(item) or "(not set)"] += Decimal(str(item.points))
    base = capacity_points if capacity_points else sum(groups.values())
    rows = []
    for name, points in sorted(groups.items(), key=lambda kv: -kv[1]):
        rows.append(
            {
                "name": name,
                "points": points,
                "pct": (points / base * 100) if base else ZERO,
                "mandays": (points / rate) if rate else None,
            }
        )
    planned = sum(groups.values())
    if capacity_points and capacity_points > planned:
        unused = capacity_points - planned
        rows.append(
            {"name": "Unused", "points": unused, "pct": unused / capacity_points * 100, "mandays": unused / rate if rate else None, "unused": True}
        )
    return rows
