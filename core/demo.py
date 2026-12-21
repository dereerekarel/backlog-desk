"""Demo mode: a made-up Jira so the tool can be tried without a Jira site.

Turn it on with DEMO_JIRA=1 and run `python manage.py demo_setup` once.
The data lives in memory; moving an epic to Now/Next/Later lasts until restart.
"""

from __future__ import annotations

import random
import re
from datetime import date, timedelta

from .jira import Item

SOURCES = ["Tactical", "Run", "Continuous improvement", "External"]
SOLUTIONS = ["CRM", "ERP", "Web shop", "Data platform"]
NAMES = [
    "Login with SSO", "Invoice export", "Price rules", "Stock sync", "Order history", "GDPR purge job",
    "Search filters", "Payment retry", "Mobile layout", "Audit log", "Monitoring alerts", "Upgrade framework",
    "Customer portal", "Reporting API", "Batch import", "Address check",
]


def _sprint_dates(today):
    """Two-week sprints starting on Mondays: 3 closed, 1 active, 3 future."""
    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=7)
    sprints = []
    for n in range(7):
        start = first + timedelta(weeks=2 * n)
        end = start + timedelta(days=11)
        state = "closed" if end < today else ("active" if start <= today else "future")
        sprints.append((n + 1, start, end, state))
    return sprints


class DemoClient:
    base_url = "https://demo.atlassian.net"

    def __init__(self):
        rng = random.Random(7)
        today = date.today()
        self.today = today
        self.sprint_dates = _sprint_dates(today)
        self.issues: list[Item] = []
        for p_index, project in enumerate(["ALPHA", "BETA"]):
            epics = []
            for e in range(4):
                key = f"{project}-{e + 1}"
                epic = Item(
                    key=key, summary=f"{['Checkout', 'Self service', 'Platform upgrade', 'Partner requests'][e]} ({project.title()})",
                    type="Epic", status="In Progress", status_category="indeterminate", project=project,
                    source=SOURCES[e], horizon=["Now", "Next", "Later", ""][e],
                    due=today + timedelta(days=30 + 25 * e), url=f"{self.base_url}/browse/{key}",
                )
                epics.append(epic)
                self.issues.append(epic)
            number = 10
            for sprint_id, start, end, state in self.sprint_dates:
                for _ in range(6):
                    number += 1
                    epic = rng.choice(epics)
                    key = f"{project}-{number}"
                    done = state == "closed" or (state == "active" and rng.random() < 0.4)
                    due = end + timedelta(days=rng.choice([-3, 0, 3, 10]))
                    self.issues.append(
                        Item(
                            key=key, summary=rng.choice(NAMES), type=rng.choice(["Story", "Story", "Bug", "Task"]),
                            status="Done" if done else ("In Progress" if state == "active" else "To Do"),
                            status_category="done" if done else ("indeterminate" if state == "active" else "new"),
                            project=project, assignee=rng.choice(["Ann", "Bob", "Chris", "Dina", "Eva", ""]),
                            due=due, parent_key=epic.key, parent_summary=epic.summary,
                            points=float(rng.choice([1, 2, 3, 5, 8])), has_points=rng.random() > 0.08,
                            source=epic.source if rng.random() > 0.1 else rng.choice(SOURCES),
                            solution=rng.choice(SOLUTIONS) if rng.random() > 0.08 else "",
                            sprint_ids=[p_index * 100 + sprint_id], url=f"{self.base_url}/browse/{key}",
                            labels=[], resolved=(end - timedelta(days=1)) if done else None,
                        )
                    )
            for a in range(4):
                number += 1
                key = f"{project}-{number}"
                self.issues.append(
                    Item(
                        key=key, summary=["Which message queue?", "Data retention policy", "Target architecture CRM", "API gateway choice"][a],
                        type="Task", status="To Do", status_category="new", project=project,
                        labels=["architecture"] + (["arch-question"] if a % 2 == 0 else []),
                        priority=["Highest", "High", "Medium", "Low"][a], priority_id=a + 1,
                        due=today + timedelta(days=7 * (a + 1)), assignee=["Eva", "Ann", "", "Bob"][a],
                        blocks=[epics[a].key], url=f"{self.base_url}/browse/{key}",
                    )
                )
        for item in self.issues:
            if not item.has_points:
                item.points = 0.0

    # -- the JiraClient methods the app uses ------------------------------
    def myself(self):
        return {"displayName": "Demo user"}

    def fields(self):
        return [{"id": "demo", "name": "Demo mode uses built-in fields", "custom": True}]

    def projects(self):
        return [{"key": "ALPHA", "name": "Alpha webshop"}, {"key": "BETA", "name": "Beta platform"}, {"key": "OPS", "name": "Operations"}]

    def boards(self, project_key):
        ids = {"ALPHA": 1, "BETA": 2, "OPS": 3}
        return [{"id": ids.get(project_key, 9), "name": f"{project_key} board", "type": "scrum"}]

    def assignable_users(self, project_keys):
        names = ["Ann Peeters", "Bob Janssens", "Chris Maes", "Dina Claes", "Eva Wouters", "Frank Jacobs", "Greet Mertens"]
        return [{"account_id": f"demo-{n.split()[0].lower()}", "name": n} for n in names]

    def custom_fields(self):
        return [{"id": "demo_points", "name": "Story point estimate"}, {"id": "demo_sprint", "name": "Sprint"},
                {"id": "demo_source", "name": "Source"}, {"id": "demo_solution", "name": "Solution"}, {"id": "horizon", "name": "Horizon"}]

    def board_sprints(self, board_id, states=None):
        offset = 0 if board_id == 1 else 100
        return [
            {"id": offset + sid, "name": f"Sprint {sid}", "state": state, "startDate": start.isoformat(),
             "endDate": end.isoformat(), "originBoardId": board_id}
            for sid, start, end, state in self.sprint_dates
        ]

    def set_field(self, key, field, value):
        return self.update_fields(key, {field: value})

    def update_fields(self, key, fields):
        for item in self.issues:
            if item.key == key:
                for value in fields.values():
                    item.horizon = value.get("value", "") if isinstance(value, dict) else str(value)

    def items(self, jql, conf=None):
        result = list(self.issues)
        if m := re.search(r"project in \(([^)]*)\)", jql):
            keys = re.findall(r'"([^"]+)"', m.group(1))
            result = [i for i in result if i.project in keys]
        if m := re.search(r'project = "([^"]+)"', jql):
            result = [i for i in result if i.project == m.group(1)]
        if "AND sprint = \"" in jql:
            result = [i for i in result if "architecture" in i.labels]
        elif m := re.search(r"sprint = (\d+)", jql):
            result = [i for i in result if int(m.group(1)) in i.sprint_ids]
        if m := re.search(r"parent (?:in \(([^)]*)\)|= \"([^\"]+)\")", jql):
            keys = (m.group(1) or m.group(2)).replace(" ", "").split(",")
            result = [i for i in result if i.parent_key in keys]
        if m := re.search(r"key (?:in \(([^)]*)\)|= \"([^\"]+)\")", jql):
            keys = (m.group(1) or m.group(2)).replace(" ", "").split(",")
            result = [i for i in result if i.key in keys]
        if "issuetype = Epic" in jql:
            result = [i for i in result if i.is_epic]
        if "statusCategory = Done" in jql:
            result = [i for i in result if i.is_done]
        if "(statusCategory != Done OR resolved" in jql:
            pass  # open items plus recently done ones: keep all
        elif "statusCategory != Done" in jql:
            result = [i for i in result if not i.is_done]
        if m := re.search(r'duedate <= "(\d{4}-\d{2}-\d{2})"', jql):
            end = date.fromisoformat(m.group(1))
            result = [i for i in result if i.due and i.due <= end]
        return result


_DEMO = None


def demo_client():
    global _DEMO
    if _DEMO is None:
        _DEMO = DemoClient()
    return _DEMO
