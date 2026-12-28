"""Count every minute of an employee's tracked activity once.

FinByz rule (Nov 2026), used by every Productify time figure that splits time between
tasks, projects or activity types: where activities overlap, the time goes to ONE
activity - a call wins over a meeting, a meeting over the desktop timer (Application
Usage log); between two meetings, the one with more FinByz participants wins (so a person
in two meetings at once takes the minutes from the smaller one, and only for that person),
on equal size a customer meeting wins over an internal one; otherwise, between two of the
same kind, the one started last wins.

Client meetings first (Mukesh, 28 Dec 2026), for meetings from CLIENT_FIRST_FROM on: an
on-site client meeting keeps its whole time, whatever call or meeting the person takes there;
any other client meeting wins over internal meetings (also bigger ones) and internal calls,
while a call with a client or an unknown number still wins over it. See client_level_sql().

Nightly timesheets (schedule.create_timesheet_logs) and the reports both use allocate()
below, so every figure splits an overlap the same way.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import get_datetime, getdate

CALL, MEETING, APPLICATION = 0, 1, 2
# Meetings before this day keep the old split (Mukesh: no correction of the past)
CLIENT_FIRST_FROM = "2026-12-24"
ON_SITE, CLIENT = 2, 1  # client_level of a meeting; 0 = not a client meeting, or an old one
NOT_CLIENT_PARTIES = ("Job Applicant", "Supplier")
ON_SITE_REASONS = ("In person", "Other")  # "Other" is mostly the travel to or from the client
CALL_LOG_FIELDS = ("custom_teams_meeting_log", "meeting_call_log")
SOURCE_NAMES = {CALL: "call", MEETING: "meeting", APPLICATION: "application"}


def allocate(intervals):
    """Split overlapping activity so each moment belongs to one activity.

    intervals: iterable of (start, end, rank, item) with rank CALL / MEETING / APPLICATION
    (lower wins) and item any value describing the activity (e.g. a dict with task/project).
    Between two meetings, the item with more "participants" (FinByz representatives) wins,
    then a customer meeting (is_internal falsy) over an internal one, then the one started last.
    A meeting item with "client_level" goes before that, see activity_order(); a call item
    needs "is_internal" for it.
    Returns non-overlapping (start, end, rank, item) segments in time order; a segment is
    the part of one interval that it wins, so the same interval can give several segments.
    """
    rows = []
    for order, (start, end, rank, item) in enumerate(intervals):
        if not start or not end:
            continue
        if not isinstance(start, datetime):
            start = get_datetime(start)
        if not isinstance(end, datetime):
            end = get_datetime(end)
        if end > start:
            rows.append((start, end, rank, order, item))
    rows.sort(key=lambda row: row[0])

    boundaries = sorted({moment for row in rows for moment in row[:2]})
    segments = []
    running = []
    position = 0
    for segment_start, segment_end in zip(boundaries, boundaries[1:]):
        running = [row for row in running if row[1] > segment_start]
        while position < len(rows) and rows[position][0] <= segment_start:
            running.append(rows[position])
            position += 1
        if not running:
            continue
        in_client_meeting = any(is_client_meeting(row[2], row[4]) for row in running)
        # order breaks ties, so items themselves are never compared
        _, _, rank, order, item = min(running, key=lambda row: (
            activity_order(row[2], row[4], in_client_meeting), _meeting_priority(row[2], row[4]), -row[0].timestamp(), row[3]
        ))
        if segments and segments[-1][4] == order and segments[-1][1] == segment_start:
            segments[-1][1] = segment_end
        else:
            segments.append([segment_start, segment_end, rank, item, order])
    return [(start, end, rank, item) for start, end, rank, item, _ in segments]


def activity_order(rank, item, in_client_meeting=False):
    """Which kind of activity wins, lower first: on-site client meeting, call, client
    meeting, internal call taken during a client meeting, other meeting, desktop timer."""
    if rank == APPLICATION:
        return 5
    details = item if isinstance(item, dict) else {}
    if rank == CALL:
        return 3 if in_client_meeting and details.get("is_internal") else 1
    return {ON_SITE: 0, CLIENT: 2}.get(int(details.get("client_level") or 0), 4)


def is_client_meeting(rank, item):
    return rank == MEETING and isinstance(item, dict) and bool(item.get("client_level"))


def client_level_sql(alias="m"):
    """SQL for the client_level of a Meeting row (no column name). Same rule as client_level()."""
    meta = frappe.get_meta("Meeting")
    on_site = "0"
    if meta.has_field("custom_manual_reason"):
        reasons = ", ".join(frappe.db.escape(reason) for reason in ON_SITE_REASONS)
        on_site = f"{alias}.custom_manual_reason IN ({reasons}) AND NOT ({has_call_log_sql(alias)})"
    parties = ", ".join(frappe.db.escape(party) for party in NOT_CLIENT_PARTIES)
    return f"""CASE
        WHEN {alias}.internal_meeting = 1 OR IFNULL({alias}.party_type, '') IN ({parties})
            OR {alias}.meeting_from < '{CLIENT_FIRST_FROM}' THEN 0
        WHEN {on_site} THEN {ON_SITE}
        ELSE {CLIENT} END"""


def has_call_log_sql(alias="m"):
    """SQL condition: the Meeting was taken from a Teams or Google Meet call."""
    meta = frappe.get_meta("Meeting")
    return " OR ".join(f"IFNULL({alias}.{f}, '') != ''" for f in CALL_LOG_FIELDS if meta.has_field(f)) or "0"


def client_level(doc):
    """client_level of a Meeting document, also before it is saved."""
    if doc.get("internal_meeting") or doc.get("party_type") in NOT_CLIENT_PARTIES:
        return 0
    if not doc.get("meeting_from") or get_datetime(doc.meeting_from) < get_datetime(CLIENT_FIRST_FROM):
        return 0
    by_hand = not any(doc.get(f) for f in CALL_LOG_FIELDS)
    return ON_SITE if by_hand and doc.get("custom_manual_reason") in ON_SITE_REASONS else CLIENT


def _meeting_priority(rank, item):
    """Sort key among meetings (lower wins): bigger meeting first, then customer meetings."""
    if rank != MEETING or not isinstance(item, dict):
        return (0, 0)
    return (-int(item.get("participants") or 0), 1 if item.get("is_internal") else 0)


def seconds_by(segments, key):
    """Total seconds of allocated segments per key(rank, item); keys that are None are skipped."""
    totals = defaultdict(float)
    for start, end, rank, item in segments:
        group = key(rank, item)
        if group is not None:
            totals[group] += (end - start).total_seconds()
    return totals


def employee_activity(employee, start_at, end_at):
    """All tracked activity of one employee overlapping [start_at, end_at), clipped to it,
    as allocate() input: (start, end, rank, item) with item = frappe._dict(task, project,
    issue, name, source). Calls that were missed or rejected are left out; meetings count
    only when submitted. Activity without a task or project is included on purpose: it
    still wins its time (a call with no task takes the minute from the task on the timer).
    """
    start_at, end_at = get_datetime(start_at), get_datetime(end_at)
    params = {
        "employee": employee, "start_at": start_at, "end_at": end_at,
        # A row dated the day before can run past midnight into the period
        "from_day": getdate(start_at) - timedelta(days=1), "to_day": getdate(end_at),
    }
    queries = (
        (APPLICATION, """
            SELECT name, task, project, issue, from_time AS start_time, to_time AS end_time,
                IF(IFNULL(url, '') = '', 0, 1) AS is_web
            FROM `tabApplication Usage log`
            WHERE employee = %(employee)s AND `date` BETWEEN %(from_day)s AND %(to_day)s
        """),
        (CALL, """
            SELECT name, task, project, issue, call_datetime AS start_time,
                ADDTIME(call_datetime, SEC_TO_TIME(duration)) AS end_time, calltype,
                IF(link_to IN ('Company', 'Employee'), 1, 0) AS is_internal
            FROM `tabEmployee Fincall`
            WHERE employee = %(employee)s AND `date` BETWEEN %(from_day)s AND %(to_day)s
                AND calltype NOT IN ('Missed', 'Rejected')
        """),
        (MEETING, f"""
            SELECT m.name, {client_level_sql("m")} AS client_level, m.task, m.project, m.issue, m.meeting_from AS start_time,
                m.meeting_to AS end_time, m.internal_meeting AS is_internal,
                (SELECT COUNT(*) FROM `tabMeeting Company Representative` p WHERE p.parent = m.name) AS participants
            FROM `tabMeeting` m
            JOIN `tabMeeting Company Representative` r ON r.parent = m.name
            WHERE r.employee = %(employee)s AND m.docstatus = 1
                AND m.meeting_from < %(end_at)s AND m.meeting_to > %(start_at)s
        """),
    )
    intervals = []
    for rank, query in queries:
        for row in frappe.db.sql(query, params, as_dict=True):
            if not row.start_time or not row.end_time:
                continue
            start = max(get_datetime(row.start_time), start_at)
            end = min(get_datetime(row.end_time), end_at)
            if end > start:
                row.source = SOURCE_NAMES[rank]
                intervals.append((start, end, rank, row))
    return intervals


def day_bounds(from_date, to_date):
    """[start of from_date, start of the day after to_date)."""
    return (
        datetime.combine(getdate(from_date), time.min),
        datetime.combine(getdate(to_date) + timedelta(days=1), time.min),
    )


def activity_breakdown(employee, from_date, to_date):
    """One employee's tracked time in the period (to_date included), every second counted
    once by the rule above, split into parts that add up to "total" (seconds):
    call_incoming / call_outgoing / call_other (calls with a customer or other party),
    call_internal_incoming / call_internal_outgoing / call_internal_other (link_to Employee or Company),
    meeting_internal / meeting_external, application_web (a URL) / application_app,
    plus the sums call, meeting and application. Idle time is not subtracted here.
    """
    totals = defaultdict(float)
    start_at, end_at = day_bounds(from_date, to_date)
    for start, end, rank, item in allocate(employee_activity(employee, start_at, end_at)):
        seconds = (end - start).total_seconds()
        if rank == CALL:
            kind = {"Incoming": "incoming", "Outgoing": "outgoing"}.get(item.calltype, "other")
            part = f"call_internal_{kind}" if item.is_internal else f"call_{kind}"
            group = "call"
        elif rank == MEETING:
            part = "meeting_internal" if item.is_internal else "meeting_external"
            group = "meeting"
        else:
            part = "application_web" if item.is_web else "application_app"
            group = "application"
        totals[part] += seconds
        totals[group] += seconds
        totals["total"] += seconds
    return {key: round(value) for key, value in totals.items()}
