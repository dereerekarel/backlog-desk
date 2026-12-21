from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from capacity.jira_sync import sync_sprints
from capacity.models import Member, Membership, Sprint, Team
from capacity.services import fill_roster
from core.demo import demo_client
from core.models import AppSettings, Profile


class Command(BaseCommand):
    help = "Fill the local database with demo teams, members and logins (use with DEMO_JIRA=1)."

    def handle(self, *args, **options):
        conf = AppSettings.load()
        conf.jira_url = conf.jira_url or "https://demo.atlassian.net"
        conf.field_horizon = conf.field_horizon or "horizon"
        conf.save()
        alpha, _ = Team.objects.get_or_create(
            jira_project_key="ALPHA", defaults={"name": "Alpha", "board_id": 1, "architecture_sprint": "Architecture"}
        )
        beta, _ = Team.objects.get_or_create(
            jira_project_key="BETA", defaults={"name": "Beta", "board_id": 2, "architecture_sprint": "Architecture"}
        )
        people = [("Ann", {alpha: 100}), ("Bob", {alpha: 100}), ("Chris", {alpha: 60, beta: 40}),
                  ("Dina", {beta: 100}), ("Eva", {beta: 100})]
        for name, shares in people:
            member, _ = Member.objects.get_or_create(name=name)
            for team, share in shares.items():
                Membership.objects.update_or_create(member=member, team=team, defaults={"share": share})
        client = demo_client()
        for team in (alpha, beta):
            sync_sprints(client, team)
            for sprint in Sprint.objects.filter(team=team):
                fill_roster(team, sprint.start, sprint.end)
        for username, role in (("sm", Profile.SM), ("po", Profile.PO)):
            user, created = User.objects.get_or_create(username=username)
            if created:
                user.set_password("demo-pass-123")
                user.save()
            user.profile.role = role
            user.profile.save()
        self.stdout.write(self.style.SUCCESS("Demo ready. Log in as sm or po with password demo-pass-123."))
