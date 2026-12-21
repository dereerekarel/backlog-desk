# Backlog Desk

A small Django + Tailwind layer on top of Jira Cloud. Jira stays the delivery
space and keeps all backlog data. Backlog Desk adds:

- **For the product owner (PO):** one backlog across teams, Now / Next / Later
  priorities on epics, epic progress and health, a *Falling behind* list with a
  horizon you pick (default 4 months) and a forecast per item, a data gaps
  check, open work per Source and Solution with external requests, the
  architecture questions and deliverables, and the split of each sprint's
  capacity over Solution, Source and Epic.
- **For the scrum master (SM):** teams (one per Jira project), members who can
  work for several teams, a half-day planner (Build, Run, Training, Leave), a
  run duty roster, Belgian public holidays blocked automatically, and sprint
  capacity in mandays and story points.

Only capacity data and logins live in SQLite. Everything else is read from and
written to Jira with each user's own API token.

## Run it locally

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser      # becomes the first scrum master
python manage.py runserver
```

Open http://localhost:8000 and log in.

### Try it without Jira (demo mode)

```sh
export DEMO_JIRA=1
python manage.py migrate
python manage.py demo_setup     # 2 teams, 5 members, sprints, run roster, logins
python manage.py runserver
```

Log in as `sm` (scrum master) or `po` (product owner), password
`demo-pass-123`. Jira is replaced by made-up sample data in memory, so you
can click through every page. Leave `DEMO_JIRA` unset to use your real Jira.

## First setup (scrum master)

1. **My Jira token:** enter your Atlassian email and an API token
   (id.atlassian.com, Security, API tokens).
2. **Settings:** enter the Jira site URL. Click *Read fields from Jira* and copy
   the ids of Story Points, Sprint, Source, Solution and Horizon into the form.
   Horizon is a select field on epics with the options Now, Next and Later.
3. **Teams:** add a team per Jira project with its Scrum board id (the number
   in the board's URL), its run duty in FTE and the name of its architecture
   sprint.
4. **New member:** add people and their % per team.
5. **Day planner:** click *Read sprints from Jira*, then *Fill run roster*,
   then click half days to plan leave, training or extra run.
6. **Users:** create logins for product owners. Each user adds their own Jira
   token.

## How the numbers are calculated

- A working day is Monday to Friday and not a holiday; it is 1 manday split into
  a morning and an afternoon. A half day nobody planned counts as Build, divided
  over the member's teams by their share.
- Every team has a run duty of X FTE per working day. On a day where the roster
  has less Run planned, the missing part is taken from Build.
- **Points per build manday** = story points resolved inside a closed sprint /
  build mandays of that sprint, averaged over the last 3 closed sprints.
- **Sprint capacity in points** = build mandays x points per build manday.
- **Falling behind forecast:** per team, open items due within the horizon are
  taken in due date order. At each due date the remaining points are compared
  with the team's build capacity in points from today until then: *Late* when
  it does not fit, *At risk* above 90% (a setting), otherwise *On track*.
- **Architecture:** items in the team's architecture sprint; items with the
  label `arch-question` (a setting) are questions, the rest are deliverables.

## Tests

```sh
python manage.py test tests
```

The tests use a fake Jira client, so they need no Jira access.

## Styling

`static/css/app.css` is built from `assets/input.css` with the standalone
Tailwind CLI. After changing templates run `scripts/tailwind.sh` (add
`--watch` while developing). The Docker build does this by itself.

## Deploy on OpenShift

```sh
docker build -t backlog-desk .
```

Push the image to your registry, then apply `openshift/deployment.yaml` after
creating the secret described at its top. Keep **one replica**: the SQLite file
lives on the persistent volume mounted at `/data`. The start script runs the
migrations and creates the first scrum master from `DJANGO_SUPERUSER_USERNAME`
and `DJANGO_SUPERUSER_PASSWORD`.

| Variable | Meaning |
| --- | --- |
| `SECRET_KEY` | Required in production; also encrypts the stored Jira tokens |
| `DEBUG` | `0` in production (the image default) |
| `ALLOWED_HOSTS` | Comma-separated host names |
| `CSRF_TRUSTED_ORIGINS` | For example `https://backlog-desk.apps.example.com` |
| `DB_PATH` | SQLite file, default `/data/db.sqlite3` in the image |
| `JIRA_CACHE_SECONDS` | How long Jira answers are cached, default 300 |
| `HOLIDAY_COUNTRY` | Public holidays country, default `BE` |

Changing `SECRET_KEY` makes stored Jira tokens unreadable; users then enter
their token again.

## Code map

| Path | What it holds |
| --- | --- |
| `core/jira.py` | Jira client (enhanced JQL search, field updates, board sprints) and the `Item` shape |
| `core/` | Roles, profiles with encrypted tokens, settings, users |
| `capacity/services.py` | Working days, capacity, run roster, points per manday, sprint split |
| `capacity/` | Teams, members, planner, capacity and split pages |
| `backlog/services.py` | Epic health, forecast, data gaps, grouping, architecture list |
| `backlog/` | PO pages |
| `tests/` | Rules and page tests with a fake Jira |
