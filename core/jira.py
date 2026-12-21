"""Thin Jira Cloud client plus the Item shape every page works with.

Only this module talks to Jira. Pages ask for items with JQL and get plain
`Item` objects back, cached for a few minutes per user.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

import requests
from django.conf import settings
from django.core.cache import cache

from .models import AppSettings

TIMEOUT = 30
MAX_ISSUES = 3000
BASE_FIELDS = [
    "summary",
    "status",
    "issuetype",
    "assignee",
    "duedate",
    "parent",
    "labels",
    "priority",
    "issuelinks",
    "project",
    "created",
    "resolutiondate",
]


class JiraError(Exception):
    pass


class JiraNotConfigured(JiraError):
    pass


@dataclass
class Item:
    key: str
    summary: str = ""
    type: str = ""
    status: str = ""
    status_category: str = ""  # "new", "indeterminate" or "done"
    project: str = ""
    assignee: str = ""
    assignee_id: str = ""
    due: date | None = None
    parent_key: str = ""
    parent_summary: str = ""
    labels: list[str] = field(default_factory=list)
    priority: str = ""
    priority_id: int = 99
    points: float = 0.0
    has_points: bool = False
    source: str = ""
    solution: str = ""
    horizon: str = ""
    sprint_ids: list[int] = field(default_factory=list)
    blocked: bool = False
    blocks: list[str] = field(default_factory=list)
    url: str = ""
    resolved: date | None = None

    @property
    def is_done(self):
        return self.status_category == "done"

    @property
    def is_epic(self):
        return self.type.lower() == "epic"


def _text(value):
    """Turn a Jira field value (option, user, list, string) into plain text."""
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("value") or value.get("name") or value.get("displayName") or "")
    if isinstance(value, list):
        return ", ".join(t for t in (_text(v) for v in value) if t)
    return str(value)


def _date(value):
    try:
        return date.fromisoformat(value[:10]) if value else None
    except (TypeError, ValueError):
        return None


FIELD_ATTRS = ("field_story_points", "field_sprint", "field_source", "field_solution", "field_horizon")


def resolve_field_ids(value, all_fields):
    """All field ids for a configured field.

    `value` is a field name (or, in older setups, an id). Team-managed projects
    each carry their own copy of a custom field, with the same name and a
    different id, so one name can give several ids.
    """
    if not value:
        return []
    by_id = {f["id"]: f.get("name", "") for f in all_fields}
    name = by_id.get(value, value).strip().lower()
    ids = [f["id"] for f in all_fields if f.get("name", "").strip().lower() == name]
    if value in by_id and value not in ids:
        ids.insert(0, value)
    return ids or [value]


def _pick(fields, ids):
    """The first of these ids that has a value on the issue."""
    for fid in ids:
        if fields.get(fid) is not None:
            return fields[fid]
    return None


def to_item(raw, conf: AppSettings, base_url="", ids=None):
    """Turn a Jira issue into an Item. `ids` maps each FIELD_ATTRS entry to its field ids."""
    if ids is None:
        ids = {attr: [getattr(conf, attr)] if getattr(conf, attr) else [] for attr in FIELD_ATTRS}
    f = raw.get("fields", {})
    status = f.get("status") or {}
    parent = f.get("parent") or {}
    assignee = f.get("assignee") or {}
    priority = f.get("priority") or {}
    points_raw = _pick(f, ids["field_story_points"])
    sprints = _pick(f, ids["field_sprint"])
    links = f.get("issuelinks") or []
    blocked, blocks = False, []
    for link in links:
        kind = (link.get("type") or {}).get("name", "").lower()
        if kind != "blocks":
            continue
        if "inwardIssue" in link:  # "is blocked by" the inward issue
            inward = link["inwardIssue"]
            if (inward.get("fields", {}).get("status", {}).get("statusCategory", {}) or {}).get("key") != "done":
                blocked = True
        if "outwardIssue" in link:
            blocks.append(link["outwardIssue"].get("key", ""))
    try:
        priority_id = int(priority.get("id", 99))
    except (TypeError, ValueError):
        priority_id = 99
    return Item(
        key=raw.get("key", ""),
        summary=f.get("summary") or "",
        type=(f.get("issuetype") or {}).get("name", ""),
        status=status.get("name", ""),
        status_category=(status.get("statusCategory") or {}).get("key", ""),
        project=(f.get("project") or {}).get("key", ""),
        assignee=assignee.get("displayName", ""),
        assignee_id=assignee.get("accountId", ""),
        due=_date(f.get("duedate")),
        parent_key=parent.get("key", ""),
        parent_summary=(parent.get("fields") or {}).get("summary", ""),
        labels=list(f.get("labels") or []),
        priority=priority.get("name", ""),
        priority_id=priority_id,
        points=float(points_raw or 0),
        has_points=points_raw is not None,
        source=_text(_pick(f, ids["field_source"])),
        solution=_text(_pick(f, ids["field_solution"])),
        horizon=_text(_pick(f, ids["field_horizon"])),
        sprint_ids=[s.get("id") for s in sprints if isinstance(s, dict)] if isinstance(sprints, list) else [],
        blocked=blocked,
        blocks=blocks,
        url=f"{base_url.rstrip('/')}/browse/{raw.get('key', '')}" if base_url else "",
        resolved=_date(f.get("resolutiondate")),
    )


class JiraClient:
    def __init__(self, base_url, email, token, user_id=0):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.auth = (email, token)
        self.session.headers.update({"Accept": "application/json", "Content-Type": "application/json"})
        self.user_id = user_id

    # -- low level -------------------------------------------------------
    def _request(self, method, path, **kwargs):
        try:
            resp = self.session.request(method, f"{self.base_url}{path}", timeout=TIMEOUT, **kwargs)
        except requests.RequestException as exc:
            raise JiraError(f"Jira could not be reached: {exc}") from exc
        if resp.status_code >= 400:
            detail = resp.text[:300]
            try:
                body = resp.json()
                detail = "; ".join(body.get("errorMessages", []) + [f"{k}: {v}" for k, v in body.get("errors", {}).items()]) or detail
            except ValueError:
                pass
            raise JiraError(f"Jira answered {resp.status_code}: {detail}")
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    # -- platform API ----------------------------------------------------
    def myself(self):
        return self._request("GET", "/rest/api/3/myself")

    def fields(self):
        return self._request("GET", "/rest/api/3/field")

    def search(self, jql, fields):
        """Enhanced JQL search (POST /rest/api/3/search/jql), following page tokens."""
        issues, token = [], None
        while True:
            body = {"jql": jql, "fields": fields, "maxResults": 100}
            if token:
                body["nextPageToken"] = token
            data = self._request("POST", "/rest/api/3/search/jql", json=body)
            issues.extend(data.get("issues", []))
            token = data.get("nextPageToken")
            if not token or data.get("isLast") or len(issues) >= MAX_ISSUES:
                return issues

    def update_fields(self, key, fields):
        return self._request("PUT", f"/rest/api/3/issue/{key}", json={"fields": fields})

    def set_field(self, key, field, value):
        """Set a configured field (by name) on one issue, using the id of that issue's project."""
        ids = self.field_ids(field)
        meta = (self._request("GET", f"/rest/api/3/issue/{key}/editmeta") or {}).get("fields", {})
        fid = next((i for i in ids if i in meta), None)
        if fid is None:
            wanted = field.strip().lower()
            fid = next((i for i, m in meta.items() if (m.get("name") or "").strip().lower() == wanted), None)
        if fid is None:
            raise JiraError(f"The field {field} cannot be edited on {key}. Add it to the screen of that project.")
        return self.update_fields(key, {fid: value})

    # -- agile API -------------------------------------------------------
    def board_sprints(self, board_id, states="active,future,closed"):
        sprints, start = [], 0
        while True:
            data = self._request(
                "GET", f"/rest/agile/1.0/board/{board_id}/sprint", params={"state": states, "startAt": start, "maxResults": 50}
            )
            values = data.get("values", [])
            sprints.extend(values)
            if data.get("isLast", True) or not values:
                return sprints
            start += len(values)

    # -- lookups for dropdowns (cached) ---------------------------------
    def _cached(self, name, fetch):
        key = f"jira:{self.user_id}:lookup:{name}"
        value = cache.get(key)
        if value is None:
            value = fetch()
            cache.set(key, value)
        return value

    def projects(self):
        """All projects the user can see: [{key, name}]."""

        def fetch():
            found, start = [], 0
            while True:
                data = self._request("GET", "/rest/api/3/project/search", params={"startAt": start, "maxResults": 100, "orderBy": "name"})
                values = data.get("values", [])
                found += [{"key": p["key"], "name": p.get("name", p["key"])} for p in values]
                if data.get("isLast", True) or not values:
                    return found
                start += len(values)

        return self._cached("projects", fetch)

    def boards(self, project_key):
        """Boards of a project: [{id, name, type}], Scrum boards first."""

        def fetch():
            data = self._request("GET", "/rest/agile/1.0/board", params={"projectKeyOrId": project_key, "maxResults": 50})
            boards = [{"id": b["id"], "name": b.get("name", ""), "type": b.get("type", "")} for b in data.get("values", [])]
            return sorted(boards, key=lambda b: (b["type"] != "scrum", b["name"]))

        return self._cached(f"boards:{project_key}", fetch)

    def assignable_users(self, project_keys):
        """People who can be assigned in these projects: [{account_id, name}]."""
        keys = ",".join(sorted(project_keys))

        def fetch():
            if not keys:
                return []
            data = self._request(
                "GET", "/rest/api/3/user/assignable/multiProjectSearch", params={"projectKeys": keys, "maxResults": 1000}
            )
            users = [
                {"account_id": u["accountId"], "name": u.get("displayName", "")}
                for u in data or []
                if u.get("accountType") in (None, "atlassian") and u.get("active", True)
            ]
            return sorted(users, key=lambda u: u["name"].lower())

        return self._cached(f"users:{keys}", fetch)

    def all_fields(self):
        return self._cached("all-fields", lambda: [{"id": f["id"], "name": f.get("name", "")} for f in self.fields()])

    def field_ids(self, value):
        return resolve_field_ids(value, self.all_fields())

    def field_map(self, conf):
        return {attr: self.field_ids(getattr(conf, attr)) for attr in FIELD_ATTRS}

    def custom_fields(self):
        return self._cached("fields", lambda: sorted(
            ({"id": f["id"], "name": f.get("name", "")} for f in self.fields() if f.get("custom") or f["id"] in ("duedate",)),
            key=lambda f: f["name"].lower(),
        ))

    # -- cached item queries ---------------------------------------------
    def items(self, jql, conf: AppSettings | None = None):
        conf = conf or AppSettings.load()
        ids = self.field_map(conf)
        wanted = BASE_FIELDS + sorted({fid for group in ids.values() for fid in group})
        key = "jira:%s:%s" % (self.user_id, hashlib.sha1(("|".join(wanted) + jql).encode()).hexdigest())
        cached = cache.get(key)
        if cached is not None:
            return cached
        result = [to_item(raw, conf, self.base_url, ids) for raw in self.search(jql, wanted)]
        cache.set(key, result)
        return result


def get_client(user) -> JiraClient:
    if settings.DEMO_JIRA:
        from .demo import demo_client

        return demo_client()
    conf = AppSettings.load()
    profile = getattr(user, "profile", None)
    if not conf.jira_url:
        raise JiraNotConfigured("The Jira site URL is not set yet. The scrum master sets it under Settings.")
    if not profile or not profile.has_jira_token:
        raise JiraNotConfigured("Add your Jira email and API token under My Jira token first.")
    return JiraClient(conf.jira_url, profile.jira_email, profile.get_jira_token(), user_id=user.pk)


def clear_cache():
    cache.clear()
