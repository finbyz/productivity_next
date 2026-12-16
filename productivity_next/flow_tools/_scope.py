"""Shared parts of the Productify Flow tools: who a question is about, dates and hours.

Every read goes through `frappe.get_list`, never `get_all` or `db.count`, so the user
permissions already on the site decide what comes back. An employee who may only read
their own Employee row sees only their own hours; nothing here grants more.
"""

from __future__ import annotations

import functools
from typing import Any

import frappe
from frappe.utils import add_days, add_months, getdate, nowdate

# a tool answers for one screen, not for an export
ROW_LIMIT = 200
ME = ("me", "self", "myself")
OPEN_STATES = ["Open", "Working", "Pending Review", "Overdue"]

PERIODS = {
    "today": lambda: (nowdate(), nowdate()),
    "yesterday": lambda: (add_days(nowdate(), -1), add_days(nowdate(), -1)),
    "this week": lambda: (add_days(nowdate(), -getdate(nowdate()).weekday()), nowdate()),
    "last 7 days": lambda: (add_days(nowdate(), -6), nowdate()),
    "last 30 days": lambda: (add_days(nowdate(), -29), nowdate()),
    "this month": lambda: (getdate(nowdate()).replace(day=1), nowdate()),
    "last month": lambda: (
        add_months(getdate(nowdate()).replace(day=1), -1),
        add_days(getdate(nowdate()).replace(day=1), -1),
    ),
}
PERIOD_HELP = (
    "One of today, yesterday, this week, last 7 days, last 30 days, this month, last month. "
    "from_date and to_date (YYYY-MM-DD) win over it."
)


def answers(fn):
    """A refusal or a bad argument comes back as {"error": ...} the agent can act on,
    not a traceback in the middle of a chat."""

    @functools.wraps(fn)
    def inner(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except frappe.PermissionError as exc:
            return {
                "error": str(exc) or "You do not have permission to read the records this needs.",
                "permission_denied": True,
            }
        except ValueError as exc:
            return {"error": str(exc)}

    return inner


def my_employee() -> str | None:
    """The active Employee linked to the session user. It takes no argument, so it can
    only answer "who am I"; that is why it is the one read without a permission check."""
    return frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")


def resolve_employees(employee: str | None, include_team: bool = False) -> list[str] | None:
    """Employee ids a question is about. None means everyone the user may see (an empty
    `employee`). An empty list means "me" was asked but no Employee is linked."""
    if not (employee or "").strip():
        return None
    if employee.strip().lower() not in ME:
        return [employee.strip()]
    mine = my_employee()
    if not mine:
        return []
    if not include_team:
        return [mine]
    reports = frappe.get_list(
        "Employee", filters={"reports_to": mine, "status": "Active"}, pluck="name", limit=ROW_LIMIT
    )
    return [mine, *reports]


def no_employee() -> dict:
    return {
        "error": "This user has no active Employee record linked. Call whoami, pass an "
        "employee id, or leave employee empty for everyone you can see."
    }


def date_range(period: str | None, from_date: str | None, to_date: str | None) -> tuple[str, str]:
    """Explicit dates win, then a named period, else the last 7 days. An unknown period is
    refused, never read as "all time"."""
    if from_date or to_date:
        start, end = str(from_date or to_date), str(to_date or from_date)
        return (start, end) if getdate(start) <= getdate(end) else (end, start)
    key = (period or "last 7 days").strip().lower()
    if key not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}, got {period!r}")
    start, end = PERIODS[key]()
    return str(start), str(end)


def hours(seconds: Any) -> float:
    """Desktop agent durations are seconds; answers are in hours."""
    try:
        return round((float(seconds) or 0) / 3600.0, 2)
    except (TypeError, ValueError):
        return 0.0


def within(employees: list[str] | None, **filters) -> dict:
    """`filters` limited to `employees`, unless the question is about everyone."""
    if employees:
        filters["employee"] = ["in", employees]
    return filters
