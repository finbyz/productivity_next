"""Who is asking, and what the team did: whoami and team_activity."""

from __future__ import annotations

from typing import Annotated

import frappe
from frappe.flow import tool

from productivity_next.flow_tools._scope import (
    PERIOD_HELP,
    ROW_LIMIT,
    answers,
    date_range,
    hours,
    my_employee,
    no_employee,
    resolve_employees,
    within,
)

EMPLOYEE_HELP = "'me' for the user, an Employee id, or empty for everyone the user may see"


@tool
@answers
def whoami(*, ctx) -> dict:
    """Who the current user is: their Employee record, department, designation, who they
    report to, and the people who report to them. Call this first when a question says
    'my', 'me', 'our' or 'my team'. The other Productify tools take employee='me'."""
    employee = my_employee()
    if not employee:
        return {
            "user": frappe.session.user,
            "employee": None,
            "note": "No active Employee is linked to this user, so personal questions cannot be "
            "answered. Ask which employee they mean, or answer without a personal scope.",
        }
    rows = frappe.get_list(
        "Employee",
        filters={"name": employee},
        fields=["name", "employee_name", "department", "designation", "company", "reports_to", "date_of_joining"],
        limit=1,
    )
    team = frappe.get_list(
        "Employee",
        filters={"reports_to": employee, "status": "Active"},
        fields=["name", "employee_name", "designation"],
        limit=ROW_LIMIT,
    )
    # the projects the desktop agent saw them on; project membership is not kept up to date
    projects = frappe.get_list(
        "Application Usage log",
        filters={"employee": employee, "project": ["is", "set"]},
        fields=["project", {"COUNT": "name", "as": "uses"}],
        group_by="project",
        order_by="uses desc",
        limit=10,
    )
    return {
        "user": frappe.session.user,
        "employee": rows[0] if rows else {"name": employee},
        "is_manager": bool(team),
        "team": team,
        "team_size": len(team),
        "recent_projects": [row.project for row in projects],
    }


@tool
@answers
def team_activity(
    employee: Annotated[str, EMPLOYEE_HELP] = "me",
    period: Annotated[str, PERIOD_HELP] = "last 7 days",
    from_date: str | None = None,
    to_date: str | None = None,
    include_team: Annotated[bool, "Add the people who report to the user"] = False,
    project: str | None = None,
    *,
    ctx,
) -> dict:
    """Calls and meetings, and a per-person scorecard of hours, idle time, calls and
    meetings, ranked by hours. Use for 'how many calls did I make', 'who has the most
    missed calls', 'meetings last week', 'how is my team doing', 'who worked the most'."""
    start, end = date_range(period, from_date, to_date)
    employees = resolve_employees(employee, include_team)
    if employees == []:
        return no_employee()

    between = {"date": ["between", [start, end]]}
    if project:
        between["project"] = project
    calls = frappe.get_list(
        "Employee Fincall",
        filters=within(employees, **between),
        fields=["employee", "calltype", {"COUNT": "name", "as": "count"}, {"SUM": "duration", "as": "seconds"}],
        group_by="employee, calltype",
        limit=ROW_LIMIT * 2,
    )
    worked = _seconds_by_employee("Application Usage log", within(employees, **between))
    idle = _seconds_by_employee("Employee Idle Time", within(employees, **between))
    meetings = _meetings_by_employee(employees, start, end, project)

    board: dict[str, dict] = {}
    for emp, seconds in worked.items():
        _row(board, emp)["hours"] = hours(seconds)
    for emp, seconds in idle.items():
        _row(board, emp)["idle_hours"] = hours(seconds)
    for call in calls:
        entry = _row(board, call.employee)
        entry["calls"] += call.count
        entry["call_hours"] = round(entry["call_hours"] + hours(call.seconds), 2)
        entry["by_calltype"][call.calltype or "Unknown"] = call.count
    for emp, count in meetings.items():
        _row(board, emp)["meetings"] = count

    ranked = sorted(board.values(), key=lambda row: row["hours"], reverse=True)
    return {
        "from_date": start,
        "to_date": end,
        "project": project,
        "scope": "everyone you can see" if employees is None else employees,
        "people": len(ranked),
        "totals": {
            "hours": round(sum(row["hours"] for row in ranked), 2),
            "calls": sum(row["calls"] for row in ranked),
            "meetings": sum(row["meetings"] for row in ranked),
        },
        "rows": ranked[:ROW_LIMIT],
        "note": "Call types are Incoming, Outgoing, Missed, Rejected, International. "
        "Hours are desktop agent time, not timesheets.",
    }


def _seconds_by_employee(doctype: str, filters: dict) -> dict[str, float]:
    rows = frappe.get_list(
        doctype,
        filters=filters,
        fields=["employee", {"SUM": "duration", "as": "seconds"}],
        group_by="employee",
        limit=ROW_LIMIT,
    )
    return {row.employee: row.seconds for row in rows}


def _meetings_by_employee(employees: list[str] | None, start: str, end: str, project: str | None) -> dict[str, int]:
    """A Meeting names its organiser as a User, not an Employee, so ids are mapped both ways."""
    filters: dict = {"posting_date": ["between", [start, end]]}
    if employees:
        users = frappe.get_list(
            "Employee",
            filters={"name": ["in", employees], "user_id": ["is", "set"]},
            pluck="user_id",
            limit=ROW_LIMIT,
        )
        if not users:
            return {}
        filters["meeting_arranged_by"] = ["in", users]
    if project:
        filters["project"] = project
    meetings = frappe.get_list(
        "Meeting",
        filters=filters,
        fields=["meeting_arranged_by", {"COUNT": "name", "as": "count"}],
        group_by="meeting_arranged_by",
        limit=ROW_LIMIT,
    )
    organisers = [row.meeting_arranged_by for row in meetings if row.meeting_arranged_by]
    if not organisers:
        return {}
    owner_of = {
        row.user_id: row.name
        for row in frappe.get_list(
            "Employee", filters={"user_id": ["in", organisers]}, fields=["name", "user_id"], limit=ROW_LIMIT
        )
    }
    return {
        owner_of[row.meeting_arranged_by]: row.count for row in meetings if row.meeting_arranged_by in owner_of
    }


def _row(board: dict, employee: str) -> dict:
    return board.setdefault(
        employee,
        {"employee": employee, "hours": 0.0, "idle_hours": 0.0, "calls": 0, "call_hours": 0.0, "by_calltype": {}, "meetings": 0},
    )
