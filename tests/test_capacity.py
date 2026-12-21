from datetime import date
from decimal import Decimal

from django.test import TestCase

from capacity import services
from capacity.models import DayPlan, Member, Membership, Sprint, Team
from core.jira import Item

# Two clean working weeks in 2027 without Belgian public holidays.
START, END = date(2027, 2, 1), date(2027, 2, 12)


class CapacityTests(TestCase):
    def setUp(self):
        self.team = Team.objects.create(name="Alpha", jira_project_key="ALPHA", board_id=1, run_fte=Decimal("1.0"), scrum_events_percent=0)
        self.other = Team.objects.create(name="Beta", jira_project_key="BETA", board_id=2, run_fte=Decimal("0"), scrum_events_percent=0)
        self.ann = Member.objects.create(name="Ann")
        self.bob = Member.objects.create(name="Bob")
        Membership.objects.create(member=self.ann, team=self.team, share=100)
        Membership.objects.create(member=self.bob, team=self.team, share=100)

    def test_working_days_skip_weekends_and_public_holidays(self):
        days = services.working_days(date(2026, 12, 21), date(2027, 1, 1))
        self.assertNotIn(date(2026, 12, 25), days)  # Christmas
        self.assertNotIn(date(2027, 1, 1), days)  # New Year
        self.assertNotIn(date(2026, 12, 26), days)  # Saturday
        self.assertEqual(len(days), 8)

    def test_unplanned_days_are_build_minus_run_duty(self):
        cap = services.team_capacity(self.team, START, END)
        self.assertEqual(cap.days, 10)
        self.assertEqual(cap.run, Decimal("10"))
        self.assertEqual(cap.build, Decimal("10"))
        self.assertEqual(len(cap.run_gap_days), 10)

    def test_leave_and_half_days(self):
        DayPlan.objects.create(member=self.ann, date=START, half="AM", activity=DayPlan.LEAVE)
        DayPlan.objects.create(member=self.ann, date=START, half="PM", activity=DayPlan.TRAINING)
        DayPlan.objects.create(member=self.bob, date=START, half="PM", team=self.team, activity=DayPlan.RUN)
        cap = services.team_capacity(self.team, START, START)
        self.assertEqual(cap.leave, Decimal("0.5"))
        self.assertEqual(cap.training, Decimal("0.5"))
        # Bob: 0.5 run planned + 0.5 build, and 0.5 more run is taken from build.
        self.assertEqual(cap.run, Decimal("1.0"))
        self.assertEqual(cap.build, Decimal("0"))

    def test_scrum_events_reduce_build_and_run_only(self):
        self.team.scrum_events_percent = 10
        self.team.save()
        DayPlan.objects.create(member=self.ann, date=START, half="AM", activity=DayPlan.LEAVE)
        DayPlan.objects.create(member=self.ann, date=START, half="PM", activity=DayPlan.TRAINING)
        cap = services.team_capacity(self.team, START, START)
        self.assertEqual(cap.leave, Decimal("0.5"))
        self.assertEqual(cap.training, Decimal("0.5"))
        # Bob's day: 1 run duty, 0 build; 10% of it goes to scrum events.
        self.assertEqual(cap.run, Decimal("0.9"))
        self.assertEqual(cap.build, Decimal("0"))
        self.assertEqual(cap.scrum, Decimal("0.1"))
        self.assertEqual(cap.total, Decimal("2"))

    def test_member_in_two_teams_counts_by_share(self):
        Membership.objects.filter(member=self.bob, team=self.team).update(share=60)
        Membership.objects.create(member=self.bob, team=self.other, share=40)
        self.team.run_fte = 0
        self.team.save()
        cap = services.team_capacity(self.team, START, START)
        self.assertEqual(cap.build, Decimal("1.6"))  # Ann 1 + Bob 0.6
        self.assertEqual(services.team_capacity(self.other, START, START).build, Decimal("0.4"))

    def test_roster_rotates_daily_and_skips_leave(self):
        DayPlan.objects.create(member=self.ann, date=START, half="AM", activity=DayPlan.LEAVE)
        DayPlan.objects.create(member=self.ann, date=START, half="PM", activity=DayPlan.LEAVE)
        gaps = services.fill_roster(self.team, START, END)
        self.assertEqual(gaps, [])
        runs = DayPlan.objects.filter(team=self.team, activity=DayPlan.RUN)
        self.assertEqual(runs.count(), 20)  # 1 FTE = 2 half days a day
        first_day = {p.member.name for p in runs.filter(date=START)}
        self.assertEqual(first_day, {"Bob"})
        on_duty = [runs.filter(date=d).first().member.name for d in services.working_days(START, END)]
        self.assertGreater(on_duty.count("Ann"), 3)
        self.assertGreater(on_duty.count("Bob"), 3)
        cap = services.team_capacity(self.team, START, END)
        self.assertTrue(cap.roster_complete)
        self.assertEqual(cap.run, Decimal("10"))

    def test_roster_refill_replaces_old_roster(self):
        services.fill_roster(self.team, START, END)
        services.fill_roster(self.team, START, END)
        self.assertEqual(DayPlan.objects.filter(team=self.team, activity=DayPlan.RUN).count(), 20)

    def test_points_per_manday_averages_closed_sprints(self):
        Sprint.objects.create(team=self.team, jira_id=10, name="S10", state="closed", start=START, end=END)
        rate, rows = services.points_per_manday(self.team, lambda s: 20, 3)
        self.assertEqual(rate, Decimal("2"))  # 20 points / 10 build mandays
        self.assertEqual(len(rows), 1)

    def test_split_adds_unused_capacity(self):
        items = [
            Item(key="A-1", points=5, solution="CRM", source="Tactical"),
            Item(key="A-2", points=3, solution="ERP", source="Tactical"),
            Item(key="A-3", points=2, solution="CRM", source="External"),
        ]
        rows = services.split(items, lambda i: i.solution, Decimal("2"), Decimal("20"))
        self.assertEqual([r["name"] for r in rows], ["CRM", "ERP", "Unused"])
        self.assertEqual(rows[0]["points"], Decimal("7"))
        self.assertEqual(rows[0]["mandays"], Decimal("3.5"))
        self.assertEqual(rows[2]["points"], Decimal("10"))
