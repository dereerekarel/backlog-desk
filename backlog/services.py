"""Backlog rules (health, forecast, data gaps), free of HTTP so they are easy to test."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

ON_TRACK, AT_RISK, LATE, NO_FORECAST = "On track", "At risk", "Late", "No forecast"
SEVERITY = {ON_TRACK: 0, NO_FORECAST: 1, AT_RISK: 2, LATE: 3}


# -- epics ----------------------------------------------------------------
def epic_progress(epic, children, today: date):
    total = sum(c.points for c in children)
    done = sum(c.points for c in children if c.is_done)
    if total:
        pct = done / total * 100
    else:  # nothing pointed: fall back to item counts
        pct = (sum(1 for c in children if c.is_done) / len(children) * 100) if children else 0
    if epic.due and epic.due < today and not epic.is_done:
        health = LATE
    elif epic.due and epic.due <= today + timedelta(days=14) and pct < 70:
        health = AT_RISK
    else:
        health = ON_TRACK
    return {
        "epic": epic,
        "children": children,
        "points_total": total,
        "points_done": done,
        "pct": round(pct),
        "health": health,
        "overdue": [c for c in children if c.due and c.due < today and not c.is_done],
        "blocked": [c for c in children if c.blocked and not c.is_done],
    }


# -- falling behind -------------------------------------------------------
def forecast(items, today: date, horizon_end: date, capacity_for_team, at_risk_percent=90):
    """Mark open items due before `horizon_end` On track, At risk or Late.

    Per team, open items are taken in due date order and their remaining story
    points are added up. At each due date that total is compared with the
    team's build capacity in points from today until then.

    `capacity_for_team(project_key)` returns (daily_build: {date: mandays}, rate)
    or None when the project is not a known team.
    """
    due_items = [i for i in items if not i.is_done and i.due and i.due <= horizon_end and not i.is_epic]
    by_team = defaultdict(list)
    for item in due_items:
        by_team[item.project].append(item)
    rows = []
    for project, team_items in by_team.items():
        info = capacity_for_team(project)
        daily, rate = info if info else ({}, None)
        team_items.sort(key=lambda i: (i.due, i.priority_id, i.key))
        needed = Decimal("0")
        for item in team_items:
            needed += Decimal(str(item.points))
            if item.due < today:
                status, available = LATE, None
            elif not rate:
                status, available = NO_FORECAST, None
            else:
                mandays = sum((v for d, v in daily.items() if today <= d <= item.due), Decimal("0"))
                available = mandays * rate
                if needed > available:
                    status = LATE
                elif needed > available * Decimal(at_risk_percent) / 100:
                    status = AT_RISK
                else:
                    status = ON_TRACK
            rows.append(
                {
                    "item": item,
                    "status": status,
                    "needed": needed,
                    "available": available,
                    "days_late": (today - item.due).days if item.due < today else 0,
                }
            )
    rows.sort(key=lambda r: (-SEVERITY[r["status"]], r["item"].due, r["item"].key))
    return rows


def epic_rollup(rows):
    """Worst status per epic among its forecast items."""
    epics = {}
    for row in rows:
        item = row["item"]
        if not item.parent_key:
            continue
        current = epics.get(item.parent_key)
        if not current or SEVERITY[row["status"]] > SEVERITY[current["status"]]:
            epics[item.parent_key] = {"key": item.parent_key, "summary": item.parent_summary, "status": row["status"], "url": item.url[: -len(item.key)] + item.parent_key if item.url else ""}
    return sorted(epics.values(), key=lambda e: -SEVERITY[e["status"]])


# -- data gaps ------------------------------------------------------------
def data_gaps(items, epics_by_key):
    """Items whose missing or conflicting data makes the numbers wrong."""
    gaps = []
    for item in items:
        if item.is_done:
            continue
        problems = []
        if not item.source:
            problems.append("no source")
        if not item.solution and not item.is_epic:
            problems.append("no solution")
        if not item.is_epic:
            if not item.has_points:
                problems.append("no story points")
            if not item.due:
                problems.append("no due date")
            if not item.parent_key:
                problems.append("no epic")
        epic = epics_by_key.get(item.parent_key)
        if epic:
            if item.source and epic.source and item.source != epic.source:
                problems.append(f"source differs from epic ({epic.source})")
            if item.due and epic.due and item.due > epic.due:
                problems.append(f"due after its epic ({epic.due:%d %b %Y})")
        if problems:
            gaps.append({"item": item, "problems": problems})
    return gaps


# -- grouping -------------------------------------------------------------
def group_by(items, attr):
    """Open work per value of `attr` (source or solution)."""
    groups = defaultdict(list)
    for item in items:
        if not item.is_epic:
            groups[getattr(item, attr) or "(not set)"].append(item)
    today = date.today()
    rows = []
    for name, members in groups.items():
        total = sum(i.points for i in members)
        done = sum(i.points for i in members if i.is_done)
        rows.append(
            {
                "name": name,
                "count": sum(1 for i in members if not i.is_done),
                "points_open": total - done,
                "pct_done": round(done / total * 100) if total else 0,
                "overdue": sum(1 for i in members if i.due and i.due < today and not i.is_done),
            }
        )
    return sorted(rows, key=lambda r: -r["points_open"])


def architecture_rows(items, question_label):
    rows = []
    for item in items:
        if item.is_done:
            continue
        kind = "Question" if question_label and question_label in item.labels else "Deliverable"
        rows.append({"item": item, "kind": kind})
    rows.sort(key=lambda r: (r["item"].priority_id, r["item"].due or date.max, r["item"].key))
    return rows
