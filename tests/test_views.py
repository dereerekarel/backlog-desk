from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase

from capacity.models import DayPlan, Member, Membership, Sprint, Team
from core.models import AppSettings, Profile

from .fakes import FakeClient, item

TODAY = date.today()


def fake_jira():
    return FakeClient(
        items=[
            item("E-1", type="Epic", summary="Checkout", source="Tactical", horizon="Now", due=TODAY + timedelta(days=30)),
            item("E-2", type="Epic", summary="Upgrade", source="Run"),
            item("ALPHA-1", parent_key="E-1", parent_summary="Checkout", points=5, source="Tactical", solution="CRM",
                 due=TODAY + timedelta(days=10), sprint_ids=[2]),
            item("ALPHA-2", parent_key="E-1", parent_summary="Checkout", points=3, source="External", solution="ERP",
                 due=TODAY - timedelta(days=2), sprint_ids=[2]),
            item("ALPHA-3", labels=["architecture", "arch-question"], summary="Which queue?", blocks=["E-1"]),
            item("ALPHA-0", status_category="done", points=30, sprint_ids=[1], resolved=date(2027, 1, 14)),
        ],
        sprints=[
            {"id": 1, "name": "Sprint 1", "state": "closed", "startDate": "2027-01-04T09:00:00Z", "endDate": "2027-01-15T17:00:00Z", "originBoardId": 7},
            {"id": 2, "name": "Sprint 2", "state": "future", "startDate": (TODAY + timedelta(days=1)).isoformat(), "endDate": (TODAY + timedelta(days=14)).isoformat(), "originBoardId": 7},
        ],
        done_points={1: 30},
    )


class ViewTests(TestCase):
    def setUp(self):
        AppSettings.objects.create(pk=1, jira_url="https://example.atlassian.net", field_horizon="customfield_1")
        self.team = Team.objects.create(name="Alpha", jira_project_key="ALPHA", board_id=7, architecture_sprint="Architecture")
        ann = Member.objects.create(name="Ann")
        Membership.objects.create(member=ann, team=self.team)
        self.sm = User.objects.create_user("sam", password="pw-123456")
        self.sm.profile.role = Profile.SM
        self.sm.profile.save()
        self.po = User.objects.create_user("pat", password="pw-123456")
        self.jira = fake_jira()
        patches = [mock.patch(f"{mod}.get_client", return_value=self.jira) for mod in ("backlog.views", "capacity.views", "core.views")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_login_required(self):
        self.assertEqual(self.client.get("/epics/").status_code, 302)
        self.assertEqual(self.client.get("/healthz").status_code, 200)

    def test_po_cannot_change_settings_or_capacity(self):
        self.client.force_login(self.po)
        self.assertEqual(self.client.get("/settings/").status_code, 403)
        self.assertEqual(self.client.get("/users/").status_code, 403)
        self.assertEqual(self.client.get("/capacity/teams/new/").status_code, 403)
        self.assertEqual(self.client.get("/capacity/members/new/").status_code, 403)

    def test_po_pages_render(self):
        self.client.force_login(self.po)
        for url in ["/", "/backlog/", "/epics/", "/epics/E-1/", "/falling-behind/", "/falling-behind/?tab=gaps",
                    "/source-solution/", "/architecture/", "/priorities/", "/capacity/", "/capacity/split/", "/capacity/teams/",
                    "/capacity/planner/", f"/capacity/planner/{self.team.pk}/", "/me/jira/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_falling_behind_shows_late_item_and_horizon(self):
        self.client.force_login(self.po)
        resp = self.client.get("/falling-behind/?horizon=30")
        keys = [r["item"].key for r in resp.context["rows"]]
        self.assertEqual(keys[0], "ALPHA-2")
        self.assertEqual(resp.context["rows"][0]["status"], "Late")
        self.assertEqual(self.client.get("/falling-behind/").context["horizon"], "30")  # remembered

    def test_sm_flow_sync_plan_split(self):
        self.client.force_login(self.sm)
        self.client.get(f"/capacity/planner/{self.team.pk}/")  # reads sprints and rosters run duty by itself
        self.assertEqual(Sprint.objects.filter(team=self.team).count(), 2)
        self.assertTrue(DayPlan.objects.filter(team=self.team, activity=DayPlan.RUN, from_roster=True).exists())
        sprint = Sprint.objects.get(jira_id=2)
        day = next(d for d in (sprint.start + timedelta(days=n) for n in range(14)) if d.weekday() < 5)
        url = f"/capacity/planner/{self.team.pk}/cell/"
        member = Member.objects.get(name="Ann")
        resp = self.client.post(url, {"member": member.pk, "day": day.isoformat(), "half": "AM", "activity": "L"})
        self.assertEqual(resp["HX-Trigger"], "planChanged")
        self.assertEqual(DayPlan.objects.get(member=member, date=day, half="AM").activity, DayPlan.LEAVE)
        self.client.post(url, {"member": member.pk, "day": day.isoformat(), "half": "AM", "activity": ""})
        plan = DayPlan.objects.filter(member=member, date=day, half="AM").first()
        self.assertTrue(plan is None or plan.from_roster)  # cleared, or taken back by the run roster
        resp = self.client.get(f"/capacity/split/?team={self.team.pk}&sprint={sprint.pk}")
        names = [r["name"] for r in resp.context["groups"][0][1]]
        self.assertIn("CRM", names)
        Team.objects.filter(pk=self.team.pk).update(run_fte=0)  # Ann alone would spend every day on run duty
        resp = self.client.get("/capacity/")
        block = resp.context["blocks"][0]
        self.assertEqual(block["history"][0]["completed"], 30)
        self.assertGreaterEqual(block["rate"], 3)  # 30 points over at most 10 build mandays

    def test_team_form_uses_jira_dropdowns(self):
        self.client.force_login(self.sm)
        resp = self.client.get("/capacity/teams/new/")
        self.assertContains(resp, '<option value="NEW">New project (NEW)</option>', html=True)
        self.assertNotContains(resp, 'value="ALPHA"')  # already a team
        self.assertContains(self.client.get("/capacity/lookup/boards/?jira_project_key=NEW"), "Alpha board (scrum)")
        resp = self.client.post("/capacity/teams/new/", {"jira_project_key": "NEW", "name": "New", "board_id": 7, "run_fte": "0.5", "scrum_events_percent": "15", "architecture_sprint": ""})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Team.objects.filter(jira_project_key="NEW", board_id=7, scrum_events_percent=15).exists())

    def test_member_form_picks_jira_user(self):
        self.client.force_login(self.sm)
        self.assertContains(self.client.get("/capacity/members/new/"), "Bob Janssens")
        resp = self.client.post("/capacity/members/new/", {"jira_account_id": "acc-2", "name": "Bob Janssens", "active": "on", f"share_{self.team.pk}": 100})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Member.objects.get(name="Bob Janssens").jira_account_id, "acc-2")

    def test_settings_preselect_fields_by_name(self):
        self.client.force_login(self.sm)
        form = self.client.get("/settings/").context["form"]
        self.assertEqual(form.initial["field_story_points"], "Story point estimate")
        self.assertEqual(form.initial["field_sprint"], "Sprint")

    def test_dashboard(self):
        self.client.force_login(self.po)
        resp = self.client.get("/")
        self.assertEqual([r["item"].key for r in resp.context["late"]], ["ALPHA-2"])
        self.assertEqual(len(resp.context["questions"]), 1)

    def test_po_cannot_edit_planner(self):
        self.client.force_login(self.po)
        resp = self.client.post(f"/capacity/planner/{self.team.pk}/cell/", {"member": 1, "day": "2027-02-01", "half": "AM"})
        self.assertEqual(resp.status_code, 403)

    def test_priorities_move_writes_horizon(self):
        self.client.force_login(self.po)
        resp = self.client.post("/priorities/move/", {"key": "E-2", "bucket": "Next"}, headers={"X-Requested-With": "fetch"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.jira.updates, [("E-2", {"customfield_1": {"value": "Next"}})])

    def test_token_is_encrypted(self):
        profile = self.po.profile
        profile.jira_email = "pat@example.com"
        profile.set_jira_token("secret-token")
        profile.save()
        profile.refresh_from_db()
        self.assertNotIn("secret-token", profile.jira_token_encrypted)
        self.assertEqual(profile.get_jira_token(), "secret-token")


class TokenPopupTests(TestCase):
    def setUp(self):
        AppSettings.objects.create(pk=1, jira_url="https://example.atlassian.net")
        self.user = User.objects.create_user("new", password="pw-123456")
        self.client.force_login(self.user)

    def test_popup_shows_until_token_saved_then_returns_to_page(self):
        self.assertContains(self.client.get("/"), "jira-token-dialog")
        self.assertNotContains(self.client.get("/me/jira/"), "jira-token-dialog")
        with mock.patch("core.views.get_client") as client:
            client.return_value.myself.return_value = {"displayName": "New"}
            resp = self.client.post("/me/jira/", {"jira_email": "new@example.com", "jira_token": "tok", "next": "/epics/"})
        self.assertRedirects(resp, "/epics/", fetch_redirect_response=False)
        self.assertNotContains(self.client.get("/"), "jira-token-dialog")
