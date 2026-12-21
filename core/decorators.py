from functools import wraps

from django.core.exceptions import PermissionDenied


def sm_required(view):
    """Only the scrum master may change teams, members, capacity and settings."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        if not profile or not profile.is_sm:
            raise PermissionDenied("Only the scrum master can change this.")
        return view(request, *args, **kwargs)

    return wrapper
