import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.models import User
from django.db import models


def _fernet():
    key = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


class Profile(models.Model):
    """Role and personal Jira credentials of a user.

    Every user talks to Jira with their own API token, so Jira history shows the
    real person behind each change.
    """

    SM = "SM"
    PO = "PO"
    ROLES = [(SM, "Scrum master"), (PO, "Product owner")]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=2, choices=ROLES, default=PO)
    jira_email = models.EmailField(blank=True)
    jira_token_encrypted = models.TextField(blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.role})"

    @property
    def is_sm(self):
        return self.role == self.SM or self.user.is_superuser

    def set_jira_token(self, token):
        self.jira_token_encrypted = _fernet().encrypt(token.encode()).decode() if token else ""

    def get_jira_token(self):
        if not self.jira_token_encrypted:
            return ""
        try:
            return _fernet().decrypt(self.jira_token_encrypted.encode()).decode()
        except InvalidToken:
            return ""

    @property
    def has_jira_token(self):
        return bool(self.jira_email and self.jira_token_encrypted)


class AppSettings(models.Model):
    """Single row with the Jira site and the names of the custom fields the tool reads.

    Fields are stored by name because team-managed projects each have their own
    copy of a custom field with a different id; the ids are looked up from Jira.
    """

    jira_url = models.URLField("Jira site URL", blank=True, help_text="For example https://yourcompany.atlassian.net")
    field_story_points = models.CharField(max_length=120, blank=True, help_text="Field name, for example Story point estimate")
    field_sprint = models.CharField(max_length=120, blank=True, default="Sprint")
    field_source = models.CharField(max_length=120, blank=True)
    field_solution = models.CharField(max_length=120, blank=True)
    field_horizon = models.CharField(
        max_length=120, blank=True, help_text="Select field with the options Now, Next and Later, set on epics"
    )
    arch_question_label = models.CharField(
        max_length=60,
        default="arch-question",
        help_text="Items in the architecture sprint with this label are questions; the rest are deliverables",
    )
    default_horizon_days = models.PositiveIntegerField(default=120, help_text="Falling behind: default horizon")
    at_risk_percent = models.PositiveIntegerField(
        default=90, help_text="Falling behind: At risk when the work due needs more than this % of capacity"
    )
    velocity_sprints = models.PositiveIntegerField(default=3, help_text="Closed sprints used for points per manday")

    class Meta:
        verbose_name_plural = "app settings"

    def __str__(self):
        return "App settings"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
