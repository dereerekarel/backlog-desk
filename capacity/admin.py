from django.contrib import admin

from .models import DayPlan, Holiday, Member, Membership, Sprint, Team

admin.site.register(Team)
admin.site.register(Member)
admin.site.register(Membership)
admin.site.register(Sprint, list_display=("name", "team", "state", "start", "end"))
admin.site.register(DayPlan, list_display=("member", "date", "half", "team", "activity", "from_roster"))
admin.site.register(Holiday, list_display=("date", "name", "automatic"))
