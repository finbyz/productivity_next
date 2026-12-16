"""Tasks and projects: task_status and project_status.

Tasks are assigned through Frappe's `_assign` list of user ids, not a link field, so
`assigned_to` takes a user id, not an Employee id. Hours come from the desktop agent
(`Application Usage log`), not Task.actual_time or Project.actual_time, which depend on
timesheets.
"""

from __future__ import annotations

from typing import Annotated, Literal

import frappe
from frappe.flow import tool
from frappe.utils import add_days, date_diff, nowdate

from productivity_next.flow_tools._scope import (
    ME,
    OPEN_STATES,
    PERIOD_HELP,
    ROW_LIMIT,
    answers,
    date_range,
    hours,
)

TASK_FIELDS = [
    "name", "subject", "status", "priority", "project", "type", "exp_start_date", "exp_end_date",
    "completed_on", "completed_by", "expected_time", "progress", "_assign",
]  # fmt: skip
PROJECT_FIELDS = [
    "name", "project_name", "status", "percent_complete", "priority", "project_type", "customer",
    "department", "expected_start_date", "expected_end_date", "actual_start_date", "actual_end_date",
]  # fmt: skip


@tool
@answers
def task_status(
    view: Literal["open", "overdue", "due_soon", "completed", "all"] = "open",
    assigned_to: Annotated[str, "'me', a user id (email), or empty for anyone"] = "me",
    project: str | None = None,
    days: Annotated[int, "Window in days for due_soon and completed"] = 7,
    limit: int = 50,
    *,
    ctx,
) -> dict:
    """Tasks that are open, overdue, due soon or completed, for a person or a project, with
    a count per status. Use for 'what do I need to finish', 'what is overdue', 'what did I
    complete last week', 'which tasks are late on project X'."""
    who = (assigned_to or "").strip()
    if who.lower() in ME:
        who = frappe.session.user
    # who and which project, kept apart from the view, so the status counts cover them all
    identity: list = []
    if who:
        identity.append(["Task", "_assign", "like", f"%{who}%"])  # how Frappe filters _assign
    if project:
        identity.append(["Task", "project", "=", project])
    days = int(days or 7)
    today = nowdate()
    rows = frappe.get_list(
        "Task",
        filters=identity + _view_filters(view, today, days),
        fields=TASK_FIELDS,
        order_by="completed_on desc" if view == "completed" else "exp_end_date asc",
        limit=max(1, min(int(limit or 50), ROW_LIMIT)),
    )
    summary = frappe.get_list(
        "Task", filters=identity, fields=["status", {"COUNT": "name", "as": "count"}], group_by="status", limit=50
    )
    return {
        "view": view,
        "assigned_to": who or "anyone",
        "project": project,
        "window_days": days,
        "count": len(rows),
        "by_status": {row.status: row.count for row in summary},
        "tasks": [_task(row, today) for row in rows],
        "note": "expected_hours comes from the task. For hours actually spent, call work_time "
        "with group_by='task'.",
    }


@tool
@answers
def project_status(
    project: Annotated[str | None, "One project; leave out for a list of projects"] = None,
    status: Annotated[str, "Project status to list when no project is given"] = "Open",
    period: Annotated[str, "Bounds the hours only. " + PERIOD_HELP] = "last 30 days",
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int = 20,
    *,
    ctx,
) -> dict:
    """How projects are going: percent complete, dates, open and overdue tasks, hours spent
    and who worked on them. Use for 'which projects are behind', 'status of project X',
    'who is working on X', 'how many hours went into X'. Task counts are as of now."""
    start, end = date_range(period, from_date, to_date)
    filters = {"name": project} if project else ({"status": status} if status else {})
    projects = frappe.get_list(
        "Project",
        filters=filters,
        fields=PROJECT_FIELDS,
        order_by="percent_complete asc",
        limit=max(1, min(int(limit or 20), ROW_LIMIT)),
    )
    if not projects:
        return {"projects": [], "note": f"No project matched {project or status!r}, or you cannot read it."}
    names = [row.name for row in projects]
    today = nowdate()
    tasks = _task_counts(names, today)
    spent, team = _project_hours(names, start, end)
    return {
        "hours_from": start,
        "hours_to": end,
        "count": len(projects),
        "projects": [_project(row, today, tasks, spent, team) for row in projects],
        "note": "hours_spent is desktop agent time on the project between hours_from and hours_to.",
    }


def _view_filters(view: str, today: str, days: int) -> list:
    open_ = ["Task", "status", "in", OPEN_STATES]
    return {
        "open": [open_],
        "overdue": [open_, ["Task", "exp_end_date", "<", today], ["Task", "exp_end_date", "is", "set"]],
        "due_soon": [open_, ["Task", "exp_end_date", "between", [today, add_days(today, days)]]],
        "completed": [["Task", "status", "=", "Completed"], ["Task", "completed_on", ">=", add_days(today, -days)]],
        "all": [],
    }[view]


def _task(row, today: str) -> dict:
    late = bool(row.exp_end_date and row.status in OPEN_STATES and str(row.exp_end_date) < today)
    return {
        "task": row.name,
        "subject": row.subject,
        "status": row.status,
        "priority": row.priority,
        "project": row.project,
        "type": row.type,
        "due": row.exp_end_date,
        "overdue": late,
        "days_late": date_diff(today, row.exp_end_date) if late else 0,
        "completed_on": row.completed_on,
        "expected_hours": row.expected_time,
        "assigned_to": frappe.parse_json(row._assign or "[]"),
    }


def _task_counts(names: list[str], today: str) -> dict:
    by_status: dict = {}
    for row in frappe.get_list(
        "Task",
        filters={"project": ["in", names]},
        fields=["project", "status", {"COUNT": "name", "as": "count"}],
        group_by="project, status",
        limit=ROW_LIMIT * 2,
    ):
        by_status.setdefault(row.project, {})[row.status] = row.count
    overdue = frappe.get_list(
        "Task",
        filters={"project": ["in", names], "status": ["in", OPEN_STATES], "exp_end_date": ["<", today]},
        fields=["project", {"COUNT": "name", "as": "count"}],
        group_by="project",
        limit=ROW_LIMIT,
    )
    return {"by_status": by_status, "overdue": {row.project: row.count for row in overdue}}


def _project_hours(names: list[str], start: str, end: str) -> tuple[dict, dict]:
    """Hours per project, and per person on each project, most first."""
    between = {"project": ["in", names], "date": ["between", [start, end]]}
    totals = frappe.get_list(
        "Application Usage log",
        filters=between,
        fields=["project", {"SUM": "duration", "as": "seconds"}],
        group_by="project",
        limit=ROW_LIMIT,
    )
    people = frappe.get_list(
        "Application Usage log",
        filters=between,
        fields=["project", "employee", {"SUM": "duration", "as": "seconds"}],
        group_by="project, employee",
        order_by="seconds desc",
        limit=ROW_LIMIT * 2,
    )
    team: dict = {}
    for row in people:
        team.setdefault(row.project, []).append({"employee": row.employee, "hours": hours(row.seconds)})
    return {row.project: hours(row.seconds) for row in totals}, team


def _project(row, today: str, tasks: dict, spent: dict, team: dict) -> dict:
    states = tasks["by_status"].get(row.name, {})
    return {
        "project": row.name,
        "title": row.project_name,
        "status": row.status,
        "percent_complete": row.percent_complete,
        "priority": row.priority,
        "customer": row.customer,
        "expected_end_date": row.expected_end_date,
        "past_due_date": bool(row.expected_end_date and str(row.expected_end_date) < today and row.status == "Open"),
        "tasks_open": sum(count for state, count in states.items() if state in OPEN_STATES),
        "tasks_overdue": tasks["overdue"].get(row.name, 0),
        "tasks_by_status": states,
        "hours_spent": spent.get(row.name, 0.0),
        "worked_on_by": team.get(row.name, [])[:10],
    }
