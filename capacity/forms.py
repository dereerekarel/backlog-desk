from django import forms

from .models import Holiday, Member, Membership, Team


class TeamForm(forms.ModelForm):
    class Meta:
        model = Team
        fields = ["name", "jira_project_key", "board_id", "run_fte", "architecture_sprint"]


class HolidayForm(forms.ModelForm):
    class Meta:
        model = Holiday
        fields = ["date", "name"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}


class MemberForm(forms.ModelForm):
    """A member plus their share in every team (0 = not in that team)."""

    class Meta:
        model = Member
        fields = ["name", "jira_account_id", "active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = {}
        if self.instance.pk:
            current = {m.team_id: m.share for m in self.instance.memberships.all()}
        self.teams = list(Team.objects.all())
        for team in self.teams:
            self.fields[f"share_{team.pk}"] = forms.IntegerField(
                label=f"% for {team.name}", min_value=0, max_value=100, initial=current.get(team.pk, 0)
            )

    def clean(self):
        data = super().clean()
        total = sum(data.get(f"share_{t.pk}") or 0 for t in self.teams)
        if self.teams and total == 0:
            raise forms.ValidationError("Give the member a share in at least one team.")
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
