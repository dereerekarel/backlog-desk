from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, re_path

from backlog import views as backlog
from capacity import views as capacity
from core import views as core

urlpatterns = [
    path("healthz", core.healthz),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
    path("", backlog.dashboard, name="home"),
    path("me/jira/", core.my_token, name="my_token"),
    path("users/", core.users, name="users"),
    path("users/<int:pk>/role/", core.user_role, name="user_role"),
    path("settings/", core.app_settings, name="settings"),
    path("refresh/", core.refresh, name="refresh"),
    # backlog (PO)
    path("backlog/", backlog.backlog, name="backlog"),
    path("epics/", backlog.epics, name="epics"),
    re_path(r"^epics/(?P<key>[A-Z][A-Z0-9_]*-\d+)/$", backlog.epic_detail, name="epic_detail"),
    path("falling-behind/", backlog.falling_behind, name="falling_behind"),
    path("source-solution/", backlog.source_solution, name="source_solution"),
    path("architecture/", backlog.architecture, name="architecture"),
    path("priorities/", backlog.priorities, name="priorities"),
    path("priorities/move/", backlog.priorities_move, name="priorities_move"),
    # capacity (SM edits, PO reads)
    path("capacity/", capacity.capacity, name="capacity"),
    path("capacity/split/", capacity.split, name="split"),
    path("capacity/teams/", capacity.teams, name="teams"),
    path("capacity/teams/new/", capacity.team_edit, name="team_new"),
    path("capacity/teams/<int:pk>/", capacity.team_edit, name="team_edit"),
    path("capacity/members/new/", capacity.member_edit, name="member_new"),
    path("capacity/members/<int:pk>/", capacity.member_edit, name="member_edit"),
    path("capacity/holidays/add/", capacity.holiday_add, name="holiday_add"),
    path("capacity/holidays/<int:pk>/delete/", capacity.holiday_delete, name="holiday_delete"),
    path("capacity/teams/<int:pk>/delete/", capacity.team_delete, name="team_delete"),
    path("capacity/lookup/boards/", capacity.lookup_boards, name="lookup_boards"),
    path("capacity/lookup/sprints/", capacity.lookup_sprints, name="lookup_sprints"),
    path("capacity/planner/", capacity.planner, name="planner_home"),
    path("capacity/planner/<int:team_id>/", capacity.planner, name="planner_team"),
    path("capacity/planner/<int:team_id>/<int:sprint_id>/", capacity.planner, name="planner"),
    path("capacity/planner/<int:team_id>/<int:sprint_id>/summary/", capacity.planner_summary, name="planner_summary"),
    path("capacity/planner/<int:team_id>/cell/", capacity.planner_cell, name="planner_cell"),
]
