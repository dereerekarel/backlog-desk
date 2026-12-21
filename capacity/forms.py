from django import forms

from .models import Holiday, Member, Membership, Team


class TeamForm(forms.ModelForm):
    """Project, board and architecture sprint are dropdowns filled from Jira when it is reachable."""

    class Meta:
        model = Team
        fields = ["jira_project_key", "name", "board_id", "run_fte", "scrum_events_percent", "architecture_sprint"]
        labels = {"jira_project_key": "Jira project", "board_id": "Scrum board", "run_fte": "Run duty per working day (FTE)"}
        widgets = {
            "run_fte": forms.NumberInput(attrs={"step": "0.5", "min": "0", "max": "9"}),
            "scrum_events_percent": forms.NumberInput(attrs={"step": "1", "min": "0", "max": "50"}),
        }

    def __init__(self, *args, projects=None, boards=None, sprint_names=None, **kwargs):
        super().__init__(*args, **kwargs)
        if projects:
            taken = set(Team.objects.exclude(pk=self.instance.pk).values_list("jira_project_key", flat=True))
            self.fields["jira_project_key"] = forms.ChoiceField(
                label="Jira project",
                choices=[("", "Choose a project")]
                + [(p["key"], f'{p["name"]} ({p["key"]})') for p in projects if p["key"] not in taken],
            )
            self.fields["jira_project_key"].widget.attrs.update(
                {"hx-get": "/capacity/lookup/boards/", "hx-target": "#id_board_id", "hx-trigger": "change", "data-autoname": "1"}
            )
        if boards is not None:
            self.fields["board_id"] = forms.TypedChoiceField(
                label="Scrum board",
                coerce=int,
                choices=[("", "Choose the project first")] if not boards else [(b["id"], f'{b["name"]} ({b["type"]})') for b in boards],
            )
            self.fields["board_id"].widget.attrs.update(
                {"hx-get": "/capacity/lookup/sprints/", "hx-target": "#id_architecture_sprint", "hx-trigger": "change, load, boardsLoaded from:body"}
            )
        if sprint_names is not None:
            current = self.instance.architecture_sprint
            names = sorted(set(sprint_names) | ({current} if current else set()))
            self.fields["architecture_sprint"] = forms.ChoiceField(
                label="Architecture sprint",
                required=False,
                choices=[("", "None")] + [(n, n) for n in names],
                help_text="The Jira sprint that holds architecture questions and deliverables",
            )
        self.fields["name"].help_text = "Filled in from the project; change it if you like"


class HolidayForm(forms.ModelForm):
    class Meta:
        model = Holiday
        fields = ["date", "name"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}


class MemberForm(forms.ModelForm):
    """A member, picked from Jira's users, plus their share in every team (0 = not in that team)."""

    class Meta:
        model = Member
        fields = ["jira_account_id", "name", "active"]
        labels = {"jira_account_id": "Jira user", "active": "Active (uncheck to archive)"}

    def __init__(self, *args, users=None, **kwargs):
        super().__init__(*args, **kwargs)
        if users:
            current = self.instance.jira_account_id
            taken = set(Member.objects.exclude(pk=self.instance.pk).exclude(jira_account_id="").values_list("jira_account_id", flat=True))
            choices = [("", "Choose a person")] + [(u["account_id"], u["name"]) for u in users if u["account_id"] not in taken or u["account_id"] == current]
            self.fields["jira_account_id"] = forms.ChoiceField(label="Jira user", choices=choices, required=False)
            self.fields["jira_account_id"].widget.attrs["data-autoname"] = "1"
        self.fields["name"].help_text = "Filled in from the Jira user; change it if you like"
        current_shares = {}
        if self.instance.pk:
            current_shares = {m.team_id: m.share for m in self.instance.memberships.all()}
        self.teams = list(Team.objects.all())
        for team in self.teams:
            self.fields[f"share_{team.pk}"] = forms.IntegerField(
                label=team.name, min_value=0, max_value=100, initial=current_shares.get(team.pk, 0),
                widget=forms.NumberInput(attrs={"step": "10"}),
            )

    def clean(self):
        data = super().clean()
        total = sum(data.get(f"share_{t.pk}") or 0 for t in self.teams)
        if self.teams and total == 0:
            raise forms.ValidationError("Give the person a share in at least one team.")
        if total > 100:
            raise forms.ValidationError(f"The shares add up to {total}%; keep them at 100% or less.")
        return data

    def share_fields(self):
        return [self[f"share_{t.pk}"] for t in self.teams]

    def save(self, commit=True):
        member = super().save(commit=True)
        for team in self.teams:
            share = self.cleaned_data.get(f"share_{team.pk}") or 0
            if share:
                Membership.objects.update_or_create(member=member, team=team, defaults={"share": share})
            else:
                Membership.objects.filter(member=member, team=team).delete()
        return member
