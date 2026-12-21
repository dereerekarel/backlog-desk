def role(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    profile = getattr(user, "profile", None)
    return {
        "is_sm": bool(profile and profile.is_sm),
        "has_jira_token": bool(profile and profile.has_jira_token),
    }
