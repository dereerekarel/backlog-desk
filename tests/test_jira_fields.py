from unittest import mock

from django.test import TestCase

from core.jira import JiraClient, JiraError, resolve_field_ids, to_item
from core.models import AppSettings

FIELDS = [
    {"id": "customfield_10016", "name": "Story point estimate"},
    {"id": "customfield_10100", "name": "Story point estimate"},  # team-managed copy
    {"id": "customfield_10200", "name": "Source"},
    {"id": "customfield_10300", "name": "source"},
]


class FieldNameTests(TestCase):
    def test_one_name_gives_the_id_of_every_project(self):
        self.assertEqual(resolve_field_ids("Story point estimate", FIELDS), ["customfield_10016", "customfield_10100"])
        self.assertEqual(resolve_field_ids("Source", FIELDS), ["customfield_10200", "customfield_10300"])

    def test_an_old_id_setting_still_finds_the_other_copies(self):
        self.assertEqual(resolve_field_ids("customfield_10100", FIELDS), ["customfield_10016", "customfield_10100"])
        self.assertEqual(resolve_field_ids("", FIELDS), [])

    def test_item_reads_the_copy_its_project_uses(self):
        conf = AppSettings(field_story_points="Story point estimate", field_source="Source")
        ids = {"field_story_points": ["customfield_10016", "customfield_10100"], "field_sprint": [],
               "field_source": ["customfield_10200", "customfield_10300"], "field_solution": [], "field_horizon": []}
        raw = {"key": "TM-1", "fields": {"customfield_10016": None, "customfield_10100": 5,
                                          "customfield_10300": {"value": "External"}}}
        item = to_item(raw, conf, "", ids)
        self.assertEqual(item.points, 5)
        self.assertTrue(item.has_points)
        self.assertEqual(item.source, "External")

    def test_set_field_uses_the_id_on_the_issue_screen(self):
        client = JiraClient("https://x.atlassian.net", "a@b.c", "t", user_id=99)
        calls = []

        def fake_request(method, path, **kwargs):
            calls.append((method, path, kwargs.get("json")))
            if path == "/rest/api/3/field":
                return FIELDS + [{"id": "customfield_20000", "name": "Horizon"}, {"id": "customfield_20001", "name": "Horizon"}]
            if path.endswith("/editmeta"):
                return {"fields": {"customfield_20001": {"name": "Horizon"}}}
            return None

        with mock.patch.object(client, "_request", side_effect=fake_request):
            client.set_field("TM-1", "Horizon", {"value": "Next"})
            self.assertEqual(calls[-1], ("PUT", "/rest/api/3/issue/TM-1", {"fields": {"customfield_20001": {"value": "Next"}}}))
            with mock.patch.object(client, "_request", return_value={"fields": {}}):
                with self.assertRaises(JiraError):
                    client.set_field("TM-2", "Unknown field", {"value": "Now"})
