"""The capacity app's Jira reads: sprints, sprint contents and velocity."""

from datetime import date, timedelta

from django.core.cache import cache

from . import services
from .models import Sprint, Team

SYNC_SECONDS = 600


def _day(value):
    return date.fromisoformat(value[:10]) if value else None


def sync_sprints(client, team: Team):
    """Copy the board's sprints (name, state, dates) into SQLite, then roster run duty."""
    seen = 0
    for raw in client.board_sprints(team.board_id):
        origin = raw.get("originBoardId")
        if origin and origin != team.board_id:
            continue  # a sprint of another board that shows up here
        Sprint.objects.update_or_create(
            team=team,
            jira_id=raw["id"],
            defaults={
                "name": raw.get("name", ""),
                "state": raw.get("state", ""),
                "start": _day(raw.get("startDate")),
                "end": _day(raw.get("endDate")),
            },
        )
        seen += 1
    roster_upcoming(team)
    cache.set(f"sprints-synced:{team.pk}", True, SYNC_SECONDS)
    return seen


def ensure_sprints(client, team: Team):
    """Sync a team's sprints at most every 10 minutes, so pages stay current by themselves."""
    if not cache.get(f"sprints-synced:{team.pk}"):
        sync_sprints(client, team)


def roster_upcoming(team: Team):
    """Plan run duty for the rest of the active sprint and all future sprints."""
    today = date.today()
    for sprint in team.sprints.exclude(state="closed").exclude(start__isnull=True).exclude(end__isnull=True):
        start = max(sprint.start, today)
        if start <= sprint.end:
            services.fill_roster(team, start, sprint.end)


def sprint_items(client, sprint: Sprint):
    return [i for i in client.items(f"sprint = {sprint.jira_id} ORDER BY Rank") if not i.is_epic]


def sprint_stats(client, sprint: Sprint):
    """Committed and completed story points of a sprint, read from Jira."""
    items = sprint_items(client, sprint)
    committed = sum(i.points for i in items)
    limit = (sprint.end + timedelta(days=1)) if sprint.end else None
    completed = sum(
        i.points for i in items if i.is_done and (limit is None or i.resolved is None or i.resolved < limit)
    )
    return {
        "items": items,
        "committed": committed,
        "completed": completed,
        "count": len(items),
        "done_count": sum(1 for i in items if i.is_done),
        "unpointed": [i for i in items if not i.has_points],
    }


def done_points(client, sprint: Sprint):
    """Story points finished inside the sprint."""
    return sprint_stats(client, sprint)["completed"]
