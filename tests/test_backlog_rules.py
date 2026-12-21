from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from backlog import services

from .fakes import item

TODAY = date(2027, 2, 1)


class ForecastTests(SimpleTestCase):
    def capacity(self, project):
        # 1 build manday every day for 60 days, 2 points per manday.
        return {TODAY + timedelta(days=n): Decimal("1") for n in range(60)}, Decimal("2")

    def test_statuses(self):
        items = [
            item("A-1", due=TODAY - timedelta(days=3), points=1),  # already late
            item("A-2", due=TODAY + timedelta(days=4), points=5),  # 6 needed, 10 available
            item("A-3", due=TODAY + timedelta(days=4), points=4),  # 10 needed, 10 available: at risk
            item("A-4", due=TODAY + timedelta(days=5), points=8),  # 18 needed, 12 available: late
            item("A-5", due=TODAY + timedelta(days=200), points=1),  # outside horizon
        ]
        rows = services.forecast(items, TODAY, TODAY + timedelta(days=120), self.capacity, 90)
        status = {r["item"].key: r["status"] for r in rows}
        self.assertEqual(status, {"A-1": "Late", "A-2": "On track", "A-3": "At risk", "A-4": "Late"})
        self.assertEqual(rows[0]["item"].key, "A-1")  # worst first, then by due date

    def test_unknown_team_has_no_forecast(self):
        rows = services.forecast([item("X-1", project="X", due=TODAY + timedelta(days=2), points=1)], TODAY, TODAY + timedelta(days=30), lambda p: None)
        self.assertEqual(rows[0]["status"], "No forecast")

    def test_epic_rollup_takes_worst_child(self):
        rows = [
            {"item": item("A-1", parent_key="E-1"), "status": "On track"},
            {"item": item("A-2", parent_key="E-1"), "status": "Late"},
        ]
        self.assertEqual(services.epic_rollup(rows)[0]["status"], "Late")


class RuleTests(SimpleTestCase):
    def test_epic_progress_and_health(self):
        epic = item("E-1", type="Epic", due=TODAY + timedelta(days=7))
        kids = [item("A-1", points=3, status_category="done"), item("A-2", points=7, due=TODAY - timedelta(days=1))]
        row = services.epic_progress(epic, kids, TODAY)
        self.assertEqual(row["pct"], 30)
        self.assertEqual(row["health"], "At risk")
        self.assertEqual([i.key for i in row["overdue"]], ["A-2"])

    def test_data_gaps(self):
        epic = item("E-1", type="Epic", source="Tactical", due=TODAY)
        ok = item("A-1", source="Tactical", solution="CRM", points=3, due=TODAY, parent_key="E-1")
        bad = item("A-2", source="Run", parent_key="E-1", due=TODAY + timedelta(days=5))
        gaps = services.data_gaps([epic, ok, bad], {"E-1": epic})
        self.assertEqual(len(gaps), 1)
        problems = gaps[0]["problems"]
        self.assertIn("no solution", problems)
        self.assertIn("no story points", problems)
        self.assertTrue(any(p.startswith("source differs") for p in problems))
        self.assertTrue(any(p.startswith("due after its epic") for p in problems))

    def test_architecture_kinds(self):
        rows = services.architecture_rows(
            [item("A-1", labels=["arch-question"], priority_id=2), item("A-2", priority_id=1)], "arch-question"
        )
        self.assertEqual([(r["item"].key, r["kind"]) for r in rows], [("A-2", "Deliverable"), ("A-1", "Question")])
