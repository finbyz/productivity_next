"""Meeting auto-fill: pick the party, project, task and subject of a synced Meeting.

Selection only: nothing here saves or submits a Meeting. Every helper fails soft and
returns None when it cannot decide (a missing project, no activity data, ...), so the
field just stays blank for the user.

Site-specific names come from site_config, key "meeting_autofill" (all optional):
    {
        "party_projects": {"Lead": "Sales and Marketing", "Job Applicant": "HR & Admin",
                           "Supplier": "Purchase"},
        "own_customer": "Our Company Customer",  # its projects are not customer projects
        "party_purposes": {"Customer": "Customer Support", "Lead": "Demo/Sales/Marketing"}
    }
"""

from datetime import timedelta

import frappe
from frappe.utils import get_datetime, getdate, now_datetime

PARTY_PRIORITY = ("Customer", "Supplier", "Lead", "Job Applicant")
CLOSED_TASK_STATUSES = ("Completed", "Cancelled", "Template", "Request For Cancel")
SUBJECT_MAX_LENGTH = 140
TIMER_LEAD_MINUTES = 10  # the task a person had running just before the call counts too
PROJECT_DATE_SLACK_DAYS = 30


def settings():
	conf = frappe.conf.get("meeting_autofill")
	return conf if isinstance(conf, dict) else {}


def _open_project(name):
	"""The project's name when it exists and is open and active, else None."""
	if not name:
		return None
	row = frappe.db.get_value("Project", name, ["name", "status", "is_active"], as_dict=True)
	if not row or row.status != "Open" or row.is_active == "No":
		return None
	return row.name


def is_customer_project(project):
	"""A project of a real customer (not the company's own projects)."""
	if not project:
		return False
	customer = frappe.db.get_value("Project", project, "customer")
	return bool(customer) and customer != settings().get("own_customer")


def company_projects():
	return {p for p in (settings().get("party_projects") or {}).values() if p}


# ---------------------------------------------------------------------------
# Party
# ---------------------------------------------------------------------------

def best_party(candidates, applicant=None):
	"""candidates: list of (contact_name, party_type, party) for the external participants,
	in participant order. Returns the best one by PARTY_PRIORITY (Customer first), so a Lead
	contact listed before a Customer contact no longer wins. A Job Applicant in the call
	wins over a Lead (applicants often also have a website Lead); a Customer or Supplier
	still wins over the applicant. Returns None when no candidate has a party."""
	ranked = []
	for idx, (contact, party_type, party) in enumerate(candidates or []):
		if not (party_type and party) or party_type not in PARTY_PRIORITY:
			continue
		if applicant and party_type == "Lead":
			continue
		ranked.append((PARTY_PRIORITY.index(party_type), idx, (contact, party_type, party)))
	if not ranked:
		return None
	return min(ranked)[2]


# ---------------------------------------------------------------------------
# Purpose
# ---------------------------------------------------------------------------

def purpose_for_party(party_type):
	"""Meeting Purpose for a meeting with this party type (site_config party_purposes);
	without a party, the internal-meeting purpose. None when not set or not found."""
	try:
		if party_type:
			name = (settings().get("party_purposes") or {}).get(party_type)
			return name if name and frappe.db.exists("Meeting Purpose", name) else None
		return frappe.db.get_value("Meeting Purpose", {"internal_meeting": 1}, "name")
	except Exception:
		frappe.log_error(title="Meeting autofill: purpose")
		return None


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------

def project_for_party(party_type, party, on_date=None):
	"""Project for a meeting with this party, or None.
	Lead / Job Applicant / Supplier: the project named in site_config party_projects.
	Customer: ranked pick of the customer's open projects."""
	if not party_type or not party:
		return None
	try:
		if party_type == "Customer":
			return customer_call_project(party, on_date)
		return _open_project((settings().get("party_projects") or {}).get(party_type))
	except Exception:
		frappe.log_error(title="Meeting autofill: project for party")
		return None


LEAD_CALL_PROJECT = "Sales and Marketing"  # calls with a lead (no customer) only


def project_for_call(link_to, link_name, on_date=None):
	"""Project for a call by who was called. Customer: customer_call_project. Lead (no
	customer on that contact): the sales project. Anyone else: none. Never the sales
	project for a customer."""
	try:
		if link_to == "Customer" and link_name:
			return customer_call_project(link_name, on_date)
		if link_to == "Lead":
			return _open_project((settings().get("party_projects") or {}).get("Lead") or LEAD_CALL_PROJECT)
	except Exception:
		frappe.log_error(title="Call project: project_for_call")
	return None


def customer_call_project(customer, on_date=None):
	"""Project for a call or meeting with this customer.
	1. The customer's own 'Default Calls Project', if filled and the project still exists
	   (one client billed through several companies: all point to the one project).
	2. Otherwise the customer's own best project (rank_customer_projects)."""
	try:
		default = frappe.db.get_value("Customer", customer, "default_calls_project")
		if default and frappe.db.get_value("Project", default, "status") not in (None, "Cancelled"):
			return default
	except Exception:
		frappe.log_error(title="Call project: default_calls_project")
	return rank_customer_projects(customer, on_date)


def rank_customer_projects(customer, on_date=None):
	"""Open, active projects of the customer, best first:
	1. resource based, 2. hourly package, 3. milestone based, 4. others;
	inside a tier the project whose dates are live (start <= date + 30 days, end empty or
	>= date - 30 days), then the one with most activity hours in the last 30 days.
	Falls back to any open project, then the most recently changed one."""
	on_date = getdate(on_date or now_datetime())
	rows = frappe.get_all(
		"Project",
		filters={"customer": customer},
		fields=[
			"name", "status", "is_active", "resource_based_project", "based_on_hourly_package",
			"milestone_based_project", "expected_start_date", "expected_end_date",
			"project_start_date", "actual_start_date", "actual_end_date",
		],
		order_by="modified desc",
	)
	if not rows:
		return None
	active = [r for r in rows if r.status == "Open" and r.is_active != "No"]
	if not active:
		opened = [r for r in rows if r.status == "Open"]
		return (opened or rows)[0].name
	if len(active) == 1:
		return active[0].name

	hours = _recent_project_seconds([r.name for r in active], on_date)
	slack = timedelta(days=PROJECT_DATE_SLACK_DAYS)

	def key(r):
		if r.resource_based_project:
			tier = 0
		elif r.based_on_hourly_package:
			tier = 1
		elif r.milestone_based_project:
			tier = 2
		else:
			tier = 3
		start = r.expected_start_date or r.project_start_date or r.actual_start_date
		end = r.expected_end_date or r.actual_end_date
		live = (not start or getdate(start) <= on_date + slack) and (not end or getdate(end) >= on_date - slack)
		return (tier, 0 if live else 1, -hours.get(r.name, 0))

	return sorted(active, key=key)[0].name


def _recent_project_seconds(projects, on_date, days=30):
	if not projects:
		return {}
	rows = frappe.db.sql(
		"""SELECT project, SUM(duration) secs FROM `tabApplication Usage log`
		WHERE date BETWEEN %s AND %s AND project IN %s GROUP BY project""",
		(on_date - timedelta(days=days), on_date, tuple(projects)),
		as_dict=True,
	)
	return {r.project: r.secs or 0 for r in rows}


# ---------------------------------------------------------------------------
# Desktop timer signal
# ---------------------------------------------------------------------------

def _employees(meeting):
	return [r.employee for r in (meeting.get("meeting_company_representative") or []) if r.employee]


def timer_signal(meeting):
	"""Seconds the participants' desktop timers spent on each (project, task) during the
	meeting (plus a few minutes before it). Returns {"projects": {p: s}, "tasks": {(p, t): s}}."""
	empty = {"projects": {}, "tasks": {}}
	employees = _employees(meeting)
	if not employees or not meeting.get("meeting_from") or not meeting.get("meeting_to"):
		return empty
	start = get_datetime(meeting.meeting_from) - timedelta(minutes=TIMER_LEAD_MINUTES)
	end = get_datetime(meeting.meeting_to)
	try:
		rows = frappe.db.sql(
			"""SELECT project, task,
				SUM(TIMESTAMPDIFF(SECOND, GREATEST(from_time, %(start)s), LEAST(to_time, %(end)s))) secs
			FROM `tabApplication Usage log`
			WHERE employee IN %(emps)s AND date BETWEEN %(d1)s AND %(d2)s
				AND from_time < %(end)s AND to_time > %(start)s
				AND IFNULL(project, '') != ''
			GROUP BY project, task""",
			{"start": start, "end": end, "emps": tuple(employees), "d1": start.date(), "d2": end.date()},
			as_dict=True,
		)
	except Exception:
		frappe.log_error(title="Meeting autofill: timer signal")
		return empty
	out = {"projects": {}, "tasks": {}}
	for r in rows:
		secs = max(r.secs or 0, 0)
		if not secs:
			continue
		out["projects"][r.project] = out["projects"].get(r.project, 0) + secs
		if r.task:
			out["tasks"][(r.project, r.task)] = secs
	return out


# ---------------------------------------------------------------------------
# Internal meeting project
# ---------------------------------------------------------------------------

def internal_project(meeting, timer=None):
	"""Project for an internal meeting (no party). Returns (project, source) or (None, None).
	1. the project the participants' timers were on for more than half the time;
	2. the project the same people met about most in the last 14 days;
	3. any timer project; 4. the organizer's most-used project in the last 7 days."""
	try:
		timer = timer if timer is not None else timer_signal(meeting)
		projects = {p: s for p, s in timer["projects"].items() if _open_project(p)}
		total = sum(projects.values())
		top = max(projects, key=projects.get) if projects else None
		if top and projects[top] * 2 > total:
			return top, "timer"

		recent = _recent_shared_meeting_project(meeting)
		if recent:
			return recent, "recent meetings"
		if top:
			return top, "timer"

		own = _organizer_recent_project(meeting)
		if own:
			return own, "organizer activity"
	except Exception:
		frappe.log_error(title="Meeting autofill: internal project")
	return None, None


def _recent_shared_meeting_project(meeting, days=14):
	employees = _employees(meeting)
	if len(employees) < 2 or not meeting.get("meeting_from"):
		return None
	since = get_datetime(meeting.meeting_from) - timedelta(days=days)
	rows = frappe.db.sql(
		"""SELECT m.project, COUNT(*) n FROM `tabMeeting` m
		WHERE m.docstatus = 1 AND m.meeting_from >= %(since)s AND IFNULL(m.project, '') != ''
			AND m.name != %(name)s
			AND (SELECT COUNT(DISTINCT r.employee) FROM `tabMeeting Company Representative` r
				WHERE r.parent = m.name AND r.parenttype = 'Meeting' AND r.employee IN %(emps)s) = %(count)s
		GROUP BY m.project ORDER BY n DESC""",
		{"since": since, "name": meeting.get("name") or "", "emps": tuple(employees), "count": len(set(employees))},
		as_dict=True,
	)
	for r in rows:
		if _open_project(r.project):
			return r.project
	return None


def _organizer_recent_project(meeting, days=7):
	user = meeting.get("meeting_arranged_by")
	employee = user and frappe.db.get_value("Employee", {"user_id": user}, "name")
	if not employee:
		return None
	on_date = getdate(meeting.get("meeting_from") or now_datetime())
	rows = frappe.db.sql(
		"""SELECT project, SUM(duration) secs FROM `tabApplication Usage log`
		WHERE employee = %s AND date BETWEEN %s AND %s AND IFNULL(project, '') != ''
		GROUP BY project ORDER BY secs DESC LIMIT 5""",
		(employee, on_date - timedelta(days=days), on_date),
		as_dict=True,
	)
	for r in rows:
		if _open_project(r.project):
			return r.project
	return None


# ---------------------------------------------------------------------------
# Task
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Recurring meetings (same Teams link and title)
# ---------------------------------------------------------------------------

SERIES_DAYS = 30


def series_meeting(join_web_url, subject, before, exclude=None, external_emails=None):
	"""The last submitted Meeting of the same recurring Teams meeting: same join link and
	same Teams title, within SERIES_DAYS before `before`. What the team filled there
	(party, project, task, corrections included) is the best guess for the next one.
	With `external_emails`, at least one of them must be a party representative of that
	Meeting (a reused personal link with a generic title must not carry a party over).
	Returns a dict (name, party_type, party, project, task) or None. Never raises."""
	if not join_web_url or not (subject or "").strip() or not before:
		return None
	try:
		before = get_datetime(before)
		rows = frappe.db.sql(
			"""SELECT m.name, m.party_type, m.party, m.project, m.task
			FROM `tabMeeting` m
			JOIN `tabTeams Meeting Log` t ON t.name = m.custom_teams_meeting_log
			WHERE m.docstatus = 1 AND m.join_web_url = %(url)s AND t.meeting_subject = %(subject)s
				AND m.meeting_from < %(before)s AND m.meeting_from >= %(since)s
				AND m.name != %(exclude)s
			ORDER BY m.meeting_from DESC LIMIT 1""",
			{
				"url": join_web_url,
				"subject": subject.strip(),
				"before": before,
				"since": before - timedelta(days=SERIES_DAYS),
				"exclude": exclude or "",
			},
			as_dict=True,
		)
		if not rows:
			return None
		found = rows[0]
		if external_emails is not None:
			emails = {e.strip().lower() for e in external_emails if e}
			reps = {
				(e or "").strip().lower()
				for e in frappe.get_all(
					"Meeting Party Representative", filters={"parent": found.name}, pluck="email_id"
				)
			}
			if not emails & reps:
				return None
		return found
	except Exception:
		frappe.log_error(title="Meeting autofill: series")
		return None


def series_for(meeting):
	"""series_meeting() for a Meeting document (its Teams log gives the title)."""
	log = meeting.get("custom_teams_meeting_log")
	if not log:
		return None
	subject = frappe.db.get_value("Teams Meeting Log", log, "meeting_subject")
	return series_meeting(meeting.get("join_web_url"), subject, meeting.get("meeting_from"), meeting.get("name"))


def _open_task(task, project, on_date=None):
	"""Task of the project that was still open on the meeting day (a task completed later
	that day, before this runs, still counts)."""
	row = frappe.db.get_value("Task", task, ["project", "status", "completed_on"], as_dict=True)
	if not row or row.project != project:
		return False
	if row.status not in CLOSED_TASK_STATUSES:
		return True
	return row.status == "Completed" and bool(on_date and row.completed_on) and getdate(row.completed_on) >= getdate(on_date)


def pick_task(meeting, project, timer=None):
	"""Task of `project` the meeting was most likely about. Returns (task, source) or (None, None).
	0. the task of the last meeting of the same recurring Teams meeting, if still open;
	1. the open task of that project the participants' timers were on longest;
	2. an In-Progress (then Overdue / Scheduled / Open) task of that project assigned to a participant."""
	if not project:
		return None, None
	try:
		series = series_for(meeting)
		if series and series.project == project and series.task and _open_task(
			series.task, project, meeting.get("meeting_from")
		):
			return series.task, "last meeting in series"

		timer = timer if timer is not None else timer_signal(meeting)
		tasks = sorted(
			((s, t) for (p, t), s in timer["tasks"].items() if p == project),
			reverse=True,
		)
		for _secs, task in tasks:
			if _open_task(task, project, meeting.get("meeting_from")):
				return task, "timer"

		users = [
			u for u in frappe.get_all(
				"Employee", filters={"name": ["in", _employees(meeting) or [""]]}, pluck="user_id"
			) if u
		]
		if users:
			rows = frappe.db.sql(
				"""SELECT name FROM `tabTask`
				WHERE project = %(project)s AND status NOT IN %(closed)s AND assignee IN %(users)s
				ORDER BY CASE status WHEN 'In-Progress' THEN 0 WHEN 'Overdue' THEN 1
					WHEN 'Scheduled' THEN 2 WHEN 'Open' THEN 3 ELSE 4 END, modified DESC
				LIMIT 1""",
				{"project": project, "closed": CLOSED_TASK_STATUSES, "users": tuple(users)},
			)
			if rows:
				return rows[0][0], "assigned task"
	except Exception:
		frappe.log_error(title="Meeting autofill: task")
	return None, None


# ---------------------------------------------------------------------------
# Subject
# ---------------------------------------------------------------------------

def _party_title(party_type, party):
	field = {
		"Customer": "customer_name",
		"Supplier": "supplier_name",
		"Lead": "company_name",
		"Job Applicant": "applicant_name",
	}.get(party_type)
	title = field and frappe.db.get_value(party_type, party, field)
	if not title and party_type == "Lead":
		title = frappe.db.get_value("Lead", party, "lead_name")
	return title or party


def _join_names(names):
	names = [" ".join(n.split()) for n in names if n]
	if len(names) <= 2:
		return " and ".join(names)
	return ", ".join(names[:-1]) + " and " + names[-1]


def build_subject(meeting, task=None):
	"""Subject for a meeting without one (calls without a transcript), or None:
	external: "<Party>: <task subject>" or "Meeting with <Party>";
	internal: "<task subject> - call with <names>" or "Call with <names>"."""
	try:
		task_subject = task and frappe.db.get_value("Task", task, "subject")
		if meeting.get("party_type") and meeting.get("party"):
			title = _party_title(meeting.party_type, meeting.party)
			subject = f"{title}: {task_subject}" if task_subject else f"Meeting with {title}"
		else:
			organizer = meeting.get("meeting_arranged_by")
			reps = meeting.get("meeting_company_representative") or []
			names = [
				r.employee_name or r.employee for r in reps
				if not organizer or (r.get("emp_user_id") or frappe.db.get_value("Employee", r.employee, "user_id")) != organizer
			] or [r.employee_name or r.employee for r in reps]
			people = _join_names(names)
			if not people:
				return None
			subject = f"{task_subject} - call with {people}" if task_subject else f"Call with {people}"
		return subject.strip()[:SUBJECT_MAX_LENGTH]
	except Exception:
		frappe.log_error(title="Meeting autofill: subject")
		return None


# ---------------------------------------------------------------------------
# One call for a Meeting
# ---------------------------------------------------------------------------

def suggest(meeting):
	"""What to fill on a Meeting (a Document or dict-like). Only keys it could decide, and
	only for fields that are empty or set by an earlier rule. Never raises.
	Returns {"project": .., "purpose": .., "task": .., "subject": .., "sources": {field: why}}."""
	out = {"sources": {}}
	try:
		timer = timer_signal(meeting)
		project = meeting.get("project")
		party_type, party = meeting.get("party_type"), meeting.get("party")

		wanted = project_for_party(party_type, party, meeting.get("meeting_from")) if party else None
		# a Lead converted to a Customer keeps the Lead's company project: replace it
		if wanted and (not project or (party_type == "Customer" and project in company_projects())):
			if wanted != project:
				out["project"] = project = wanted
				out["sources"]["project"] = f"{party_type} rule"
		elif not project and not party:
			found, source = internal_project(meeting, timer)
			if found:
				out["project"] = project = found
				out["sources"]["project"] = source

		if not meeting.get("purpose"):
			purpose = purpose_for_party(party_type if party else None)
			if purpose:
				out["purpose"] = purpose
				out["sources"]["purpose"] = f"{party_type} rule" if party else "internal rule"

		task = meeting.get("task")
		if not task and project and is_customer_project(project):
			found, source = pick_task(meeting, project, timer)
			if found:
				out["task"] = task = found
				out["sources"]["task"] = source

		if not (meeting.get("subject") or "").strip():
			subject = build_subject(meeting, task)
			if subject:
				out["subject"] = subject
				out["sources"]["subject"] = "task and participants" if task else "participants"
	except Exception:
		frappe.log_error(title="Meeting autofill: suggest")
	return out
