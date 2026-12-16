"""Where time went, from the desktop agent: work_time.

The desktop agent writes an `Application Usage log` row per application window, with a
duration and the project, task and issue it belongs to. That is where hours are kept;
Task.actual_time and Timesheet depend on timesheets, which are rarely filled in. Idle
time and check-in/check-out come from their own doctypes and are reported alongside,
because "at my desk for 9 hours" and "9 hours on projects" are different answers.
"""

from __future__ import annotations

from typing import Annotated, Literal

import frappe
from frappe.flow import tool

from productivity_next.flow_tools._scope import (
    PERIOD_HELP,
    ROW_LIMIT,
    answers,
    date_range,
    hours,
    no_employee,
    resolve_employees,
    within,
)
from productivity_next.flow_tools.people import EMPLOYEE_HELP

GROUPS = {"employee": "employee", "date": "date", "project": "project", "task": "task", "application": "application_name"}


@tool
@answers
def work_time(
    employee: Annotated[str, EMPLOYEE_HELP] = "me",
    group_by: Literal["employee", "date", "project", "task", "application"] = "date",
    period: Annotated[str, PERIOD_HELP] = "last 7 days",
    from_date: str | None = None,
    to_date: str | None = None,
    project: str | None = None,
    include_team: Annotated[bool, "Add the people who report to the user"] = False,
    *,
    ctx,
) -> dict:
    """Hours actually worked, measured by the desktop agent, for a person or a team over a
    period, with idle hours and first check-in and last check-out. Use for 'how many hours
    did I work', 'time on project X', 'time per task', 'who was idle' and any utilisation
    question. Do not use Timesheet for hours; it is rarely filled in."""
    start, end = date_range(period, from_date, to_date)
    employees = resolve_employees(employee, include_team)
    if employees == []:
        return no_employee()
    field = GROUPS[group_by]
    usage = within(employees, date=["between", [start, end]])
    if project:
        usage["project"] = project
    rows = frappe.get_list(
        "Application Usage log",
        filters=usage,
        fields=[field, {"SUM": "duration", "as": "seconds"}, {"COUNT": "name", "as": "entries"}],
        group_by=field,
        order_by="seconds desc",
        limit=ROW_LIMIT,
    )
    tracked = [
        {group_by: row.get(field), "hours": hours(row.seconds), "entries": row.entries}
        for row in rows
        if row.get(field) is not None
    ]
    return {
        "scope": "everyone you can see" if employees is None else employees,
        "from_date": start,
        "to_date": end,
        "project": project,
        "grouped_by": group_by,
        "tracked_hours": round(sum(row["hours"] for row in tracked), 2),
        "idle_hours": _idle_hours(employees, start, end),
        "rows": tracked,
        "attendance": _attendance(employees, start, end),
        "source": "Application Usage log, written by the desktop agent. Hours are time at the "
        "machine attributed to work, not approved timesheet hours.",
    }


def _idle_hours(employees: list[str] | None, start: str, end: str) -> float:
    idle = frappe.get_list(
        "Employee Idle Time",
        filters=within(employees, date=["between", [start, end]]),
        fields=[{"SUM": "duration", "as": "seconds"}],
        limit=1,
    )
    return hours(idle[0].seconds) if idle and idle[0].seconds else 0.0


def _attendance(employees: list[str] | None, start: str, end: str) -> list[dict]:
    punches = frappe.get_list(
        "Application Checkin Checkout",
        filters=within(employees, time=["between", [f"{start} 00:00:00", f"{end} 23:59:59"]]),
        fields=["employee", {"MIN": "time", "as": "first_in"}, {"MAX": "time", "as": "last_out"}, {"COUNT": "name", "as": "punches"}],
        group_by="employee",
        limit=ROW_LIMIT,
    )
    return [
        {"employee": row.employee, "first_in": row.first_in, "last_out": row.last_out, "punches": row.punches}
        for row in punches
    ]
