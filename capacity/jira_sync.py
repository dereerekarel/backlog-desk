"""The capacity app's few Jira reads."""

from datetime import date, timedelta

from .models import Sprint, Team


def _day(value):
    return date.fromisoformat(value[:10]) if value else None


def sync_sprints(client, team: Team):
    """Copy the board's sprints (name, state, dates) into SQLite."""
    seen = 0
    for raw in client.board_sprints(team.board_id):
        # A board can show sprints of other projects; keep those that belong to this board.
        origin = raw.get("originBoardId")
        if origin and origin != team.board_id:
            continue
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
    return seen


def sprint_items(client, sprint: Sprint):
    return client.items(f"sprint = {sprint.jira_id} ORDER BY Rank")


def done_points(client, sprint: Sprint):
    """Story points finished inside the sprint (resolved before the day after it ended)."""
    after_end = (sprint.end + timedelta(days=1)).isoformat()
    items = client.items(f'sprint = {sprint.jira_id} AND statusCategory = Done AND resolved < "{after_end}"')
    return sum(i.points for i in items if not i.is_epic)
