from django import forms
from django.contrib.auth.models import User

from .models import AppSettings, Profile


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
