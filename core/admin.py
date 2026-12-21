from django.contrib import admin

from .models import AppSettings, Profile

admin.site.register(Profile, list_display=("user", "role", "jira_email"), exclude=("jira_token_encrypted",))
admin.site.register(AppSettings)
