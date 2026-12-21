from django import forms
from django.contrib.auth.models import User

from .models import AppSettings, Profile

FIELD_HINTS = {
    "field_story_points": ["story point estimate", "story points"],
    "field_sprint": ["sprint"],
    "field_source": ["source"],
    "field_solution": ["solution"],
    "field_horizon": ["horizon"],
}


class JiraTokenForm(forms.Form):
    jira_email = forms.EmailField(label="Jira email")
    jira_token = forms.CharField(
        label="Jira API token",
        widget=forms.PasswordInput(render_value=False),
        required=False,
        help_text="Create one at id.atlassian.com, Security, API tokens. Leave empty to keep the current token.",
    )


class NewUserForm(forms.Form):
    username = forms.CharField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, min_length=8)
    role = forms.ChoiceField(choices=Profile.ROLES)

    def clean_username(self):
        name = self.cleaned_data["username"]
        if User.objects.filter(username=name).exists():
            raise forms.ValidationError("This username is taken.")
        return name


def guess_field(name, jira_fields):
    """Pick the Jira field name that matches a hint, for a first-time setup."""
    for hint in FIELD_HINTS.get(name, []):
        for f in jira_fields:
            if f["name"].strip().lower() == hint:
                return f["name"]
    return ""


def field_name_choices(jira_fields, current=""):
    """One choice per field name; a name used by several projects shows how many."""
    counts = {}
    for f in jira_fields:
        counts[f["name"]] = counts.get(f["name"], 0) + 1
    by_id = {f["id"]: f["name"] for f in jira_fields}
    current = by_id.get(current, current)  # an older setting may still hold an id
    names = sorted(set(counts) | ({current} if current else set()), key=str.lower)
    return current, [("", "Not used")] + [
        (n, f"{n}  ·  {counts[n]} projects" if counts.get(n, 0) > 1 else n) for n in names
    ]


class AppSettingsForm(forms.ModelForm):
    class Meta:
        model = AppSettings
        fields = [
            "jira_url",
            "field_story_points",
            "field_sprint",
            "field_source",
            "field_solution",
            "field_horizon",
            "arch_question_label",
            "default_horizon_days",
            "at_risk_percent",
            "velocity_sprints",
        ]
        labels = {
            "field_story_points": "Story points field",
            "field_sprint": "Sprint field",
            "field_source": "Source field",
            "field_solution": "Solution field",
            "field_horizon": "Horizon field (Now / Next / Later)",
            "default_horizon_days": "Falling behind: default horizon (days)",
            "at_risk_percent": "At risk above (% of capacity)",
            "velocity_sprints": "Closed sprints used for velocity",
            "arch_question_label": "Label that marks architecture questions",
        }

    def __init__(self, *args, jira_fields=None, **kwargs):
        super().__init__(*args, **kwargs)
        if jira_fields:
            for name in FIELD_HINTS:
                current, choices = field_name_choices(jira_fields, getattr(self.instance, name))
                self.fields[name] = forms.ChoiceField(
                    label=self.Meta.labels[name], choices=choices, required=False,
                    help_text="Matched by name, so each project's own copy of the field is used",
                )
                if not self.is_bound:
                    self.initial[name] = current or guess_field(name, jira_fields)
