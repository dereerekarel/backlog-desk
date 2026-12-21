def role(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    profile = getattr(user, "profile", None)
    from django.conf import settings

    return {
        "demo": settings.DEMO_JIRA,
        "is_sm": bool(profile and profile.is_sm),
        "has_jira_token": settings.DEMO_JIRA or bool(profile and profile.has_jira_token),
    }
