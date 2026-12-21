from decimal import Decimal

from django.db import models


class Team(models.Model):
    """A team is one Jira project with its Scrum board."""

    name = models.CharField(max_length=80)
    jira_project_key = models.CharField(max_length=20, unique=True)
    board_id = models.PositiveIntegerField(help_text="Id of the team's Scrum board in Jira")
    run_fte = models.DecimalField(
        "Run duty (FTE)", max_digits=3, decimal_places=1, default=Decimal("1.0"),
        help_text="People needed on run duty every working day",
    )
    scrum_events_percent = models.PositiveSmallIntegerField(
        "Scrum events (%)", default=10,
        help_text="Share of build and run time spent in scrum events; leave and training are not reduced",
    )
    architecture_sprint = models.CharField(
        max_length=120, blank=True, help_text="Name of the Jira sprint that holds architecture questions and deliverables"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Member(models.Model):
    name = models.CharField(max_length=80)
    jira_account_id = models.CharField(max_length=80, blank=True)
    active = models.BooleanField(default=True)
    teams = models.ManyToManyField(Team, through="Membership", related_name="members")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Membership(models.Model):
    """A member can work for several teams; share is the default % of their days."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="memberships")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="memberships")
    share = models.PositiveIntegerField(default=100, help_text="Default % of working time for this team")

    class Meta:
        unique_together = [("member", "team")]
        ordering = ["member__name"]

    def __str__(self):
        return f"{self.member} in {self.team} ({self.share}%)"


class Sprint(models.Model):
    """Copy of a Jira sprint's dates, refreshed from the team's board."""

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="sprints")
    jira_id = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    state = models.CharField(max_length=20)  # future, active, closed
    start = models.DateField(null=True, blank=True)
    end = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = [("team", "jira_id")]
        ordering = ["start", "jira_id"]

    def __str__(self):
        return self.name


class DayPlan(models.Model):
    """What a member does in one half day, for one team."""

    BUILD, RUN, TRAINING, LEAVE = "B", "R", "T", "L"
    ACTIVITIES = [(BUILD, "Build"), (RUN, "Run"), (TRAINING, "Training"), (LEAVE, "Leave")]
    AM, PM = "AM", "PM"
    HALVES = [(AM, "Morning"), (PM, "Afternoon")]

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="day_plans")
    date = models.DateField()
    half = models.CharField(max_length=2, choices=HALVES)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, null=True, blank=True, related_name="day_plans")
    activity = models.CharField(max_length=1, choices=ACTIVITIES)
    from_roster = models.BooleanField(default=False)

    class Meta:
        unique_together = [("member", "date", "half")]
        ordering = ["date", "half"]

    def __str__(self):
        return f"{self.member} {self.date} {self.half}: {self.get_activity_display()}"


class Holiday(models.Model):
    """A day off for everyone. Public holidays are added automatically."""

    date = models.DateField(unique=True)
    name = models.CharField(max_length=120)
    automatic = models.BooleanField(default=False)

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return f"{self.date} {self.name}"
