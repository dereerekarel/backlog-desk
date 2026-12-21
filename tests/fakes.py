"""A stand-in for JiraClient so pages and rules can be tested without Jira."""

from datetime import date

from core.jira import Item


def item(key, **kwargs):
    defaults = {"summary": key, "type": "Story", "status": "To Do", "status_category": "new", "project": "ALPHA"}
    defaults.update(kwargs)
    if "points" in kwargs:
        defaults.setdefault("has_points", True)
    return Item(key=key, **defaults)


class FakeClient:
    def __init__(self, items=None, sprints=None, done_points=None):
        self.all = items or []
        self.sprints = sprints or []
        self.done = done_points or {}
        self.updates = []
        self.queries = []

    def items(self, jql, conf=None):
        self.queries.append(jql)
        if "resolved <" in jql:  # done points of a closed sprint
            sprint_id = int(jql.split("sprint = ")[1].split()[0])
            return [item(f"D-{sprint_id}", status_category="done", points=self.done.get(sprint_id, 0))]
        if "issuetype = Epic" in jql:
            return [i for i in self.all if i.is_epic and not i.is_done]
        if jql.startswith("parent in") or jql.startswith("parent ="):
            return [i for i in self.all if i.parent_key and i.parent_key in jql]
        if jql.startswith("key"):
            return [i for i in self.all if f'"{i.key}"' in jql or f"({i.key}" in jql or f" {i.key}" in jql]
        if jql.startswith("sprint = "):
            sprint_id = int(jql.split("sprint = ")[1].split()[0])
            return [i for i in self.all if sprint_id in i.sprint_ids]
        if "AND sprint =" in jql:
            return [i for i in self.all if "architecture" in i.labels]
        result = list(self.all)
        if "statusCategory != Done" in jql:
            result = [i for i in result if not i.is_done]
        if "duedate <=" in jql:
            end = date.fromisoformat(jql.split('duedate <= "')[1][:10])
            result = [i for i in result if i.due and i.due <= end]
        return result

    def board_sprints(self, board_id, states=None):
        return self.sprints

    def set_field(self, key, field, value):
        return self.update_fields(key, {field: value})

    def update_fields(self, key, fields):
        self.updates.append((key, fields))

    def projects(self):
        return [{"key": "ALPHA", "name": "Alpha"}, {"key": "NEW", "name": "New project"}]

    def boards(self, project_key):
        return [{"id": 7, "name": "Alpha board", "type": "scrum"}]

    def assignable_users(self, project_keys):
        return [{"account_id": "acc-1", "name": "Ann Peeters"}, {"account_id": "acc-2", "name": "Bob Janssens"}]

    def custom_fields(self):
        return [{"id": "customfield_10016", "name": "Story point estimate"}, {"id": "customfield_10020", "name": "Sprint"}]

    def myself(self):
        return {"displayName": "Test User"}

    def fields(self):
        return [{"id": "customfield_10016", "name": "Story Points", "custom": True}]
