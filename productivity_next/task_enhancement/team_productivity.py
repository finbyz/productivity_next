"""Team task totals and range-based activity for the signed-in reporting manager."""

import hashlib
import json
from collections import defaultdict
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import flt, get_datetime, now_datetime, nowdate

from productivity_next.productivity_next.report.project_time_analysis.project_time_analysis import (
	get_billable_summary,
	get_total_working_hours,
)
from productivity_next.access import staff_only


TEAM_CACHE_SECONDS = 3 * 60 * 60
RESPONSE_CACHE_SECONDS = 60 * 60
TEAM_CACHE_PREFIX = "productivity_next:team_productivity:team:v5"
RESPONSE_CACHE_PREFIX = "productivity_next:team_productivity:response:v13"
MAX_TREE_DEPTH = 50
# Working hours for today count from this time (site time, IST) up to now.
OFFICE_START = time(9, 30)


def _date_range(from_date, to_date):
	try:
		start = datetime.strptime(str(from_date), "%Y-%m-%d").date()
		end = datetime.strptime(str(to_date), "%Y-%m-%d").date()
	except (TypeError, ValueError):
		frappe.throw("From Date and To Date must be valid YYYY-MM-DD dates.", frappe.ValidationError)
	if start > end:
		frappe.throw("From Date cannot be after To Date.", frappe.ValidationError)
	return start, end


def _subscribed_employees():
	"""Employees on the Productify Subscription user list who are not marked Inactive."""
	return set(
		frappe.get_all(
			"List of User",
			filters={
				"parent": "Productify Subscription",
				"parenttype": "Productify Subscription",
				"parentfield": "list_of_users",
				"status": ["!=", "Inactive"],
				"employee": ["is", "set"],
			},
			pluck="employee",
			limit_page_length=0,
		)
	)


def _only_subscribed(team):
	"""Keep subscribed members and attach each to its nearest subscribed senior in the team."""
	subscribed = _subscribed_employees()
	by_name = {row.name: row for row in team}
	kept = []
	for row in team:
		if row.name not in subscribed:
			continue
		parent = row.reports_to
		seen = {row.name}
		while parent in by_name and parent not in subscribed and parent not in seen:
			seen.add(parent)
			parent = by_name[parent].reports_to
		kept.append(frappe._dict(row, reports_to=parent))
	return kept


def _use_user_photos(team):
	"""Show the User photo when the Employee photo is empty or private (the app shows only public photos)."""
	missing = [row for row in team if row.user_id and (not row.image or "/private/" in row.image)]
	if not missing:
		return team
	photos = dict(
		frappe.get_all(
			"User",
			filters={"name": ["in", [row.user_id for row in missing]], "user_image": ["is", "set"]},
			fields=["name", "user_image"],
			as_list=True,
			limit_page_length=0,
		)
	)
	for row in missing:
		photo = photos.get(row.user_id)
		if photo and "/private/" not in photo:
			row.image = photo
	return team


def _manager_team():
	user = frappe.session.user
	if user == "Guest":
		frappe.throw("Login required", frappe.PermissionError)
	cache = frappe.cache()
	key = f"{TEAM_CACHE_PREFIX}:{hashlib.sha256(user.encode()).hexdigest()}"
	team = cache.get_value(key, expires=True)
	if team is not None:
		return team

	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name", "user_id", "image", "reports_to"],
		order_by="employee_name",
		limit_page_length=0,
	)
	managers = [row for row in employees if row.user_id == user]
	children = defaultdict(list)
	for row in employees:
		children[row.reports_to].append(row)

	# Non-managers should not receive a productivity row for themselves.
	if not managers or not any(children[manager.name] for manager in managers):
		team = []
	else:
		team = []
		seen = set()
		stack = [(manager, 0) for manager in reversed(managers)]
		while stack:
			employee, depth = stack.pop()
			if employee.name in seen or depth > MAX_TREE_DEPTH:
				continue
			seen.add(employee.name)
			team.append(employee)
			stack.extend(
				(child, depth + 1)
				for child in reversed(children[employee.name])
			)
		# Reportees are found through the Employee tree, but only those added to
		# Productify Subscription are shown.
		team = _use_user_photos(_only_subscribed(team))
	cache.set_value(key, team, expires_in_sec=TEAM_CACHE_SECONDS)
	return team


def _task_counts(team, start, end):
	"""Count tasks by their assignee for each team member."""
	users = sorted({row.user_id for row in team if row.user_id})
	counts = defaultdict(lambda: {"total": 0, "completed": 0, "pending": 0, "overdue": 0, "task_types": {}})
	if not users:
		return counts

	placeholders = ", ".join(["%s"] * len(users))
	today = datetime.strptime(nowdate(), "%Y-%m-%d").date()
	rows = frappe.db.sql(
		f"""
		SELECT task.assignee, task.`type`, COUNT(*) AS total,
			SUM(task.status = 'Completed') AS completed,
			SUM(task.status != 'Completed'
				AND (task.status = 'Overdue' OR task.exp_end_date < %s)) AS overdue
		FROM `tabTask` AS task
		WHERE task.assignee IN ({placeholders})
			AND (
				(
					task.status NOT IN ('Unplanned', 'Template', 'Cancelled', 'Completed')
					AND task.exp_start_date <= %s
				)
				OR (
					task.status = 'Completed'
					AND task.completed_on BETWEEN %s AND %s
				)
			)
		GROUP BY task.assignee, task.`type`
		""",
		(today, *users, end, start, end),
		as_dict=True,
	)
	for row in rows:
		count = int(row.total)
		completed = int(row.completed or 0)
		overdue = int(row.overdue or 0)
		item = counts[row.assignee]
		item["total"] += count
		task_type = row.type or "Unspecified"
		item["task_types"][task_type] = item["task_types"].get(task_type, 0) + count
		item["completed"] += completed
		item["overdue"] += overdue
		item["pending"] += count - completed - overdue
	return counts


def _merge_intervals(intervals):
	merged = []
	for start, end in sorted(intervals):
		if end <= start:
			continue
		if merged and start <= merged[-1][1]:
			merged[-1] = (merged[-1][0], max(merged[-1][1], end))
		else:
			merged.append((start, end))
	return merged


def _seconds(intervals):
	return sum((end - start).total_seconds() for start, end in intervals)


def _overlap_seconds(left, right):
	total = 0
	i = j = 0
	while i < len(left) and j < len(right):
		start = max(left[i][0], right[j][0])
		end = min(left[i][1], right[j][1])
		if end > start:
			total += (end - start).total_seconds()
		if left[i][1] < right[j][1]:
			i += 1
		else:
			j += 1
	return total


def _activity_times(team, start, end):
	employees = [row.name for row in team]
	placeholders = ", ".join(["%s"] * len(employees))
	start_at = datetime.combine(start, time.min)
	end_at = datetime.combine(end + timedelta(days=1), time.min)
	# A log starting just before midnight can overlap the selected first day.
	lookup_start = start - timedelta(days=1)
	queries = (
		("application", f"""
			SELECT employee, from_time AS start_time, to_time AS end_time
			FROM `tabApplication Usage log`
			WHERE employee IN ({placeholders}) AND `date` BETWEEN %s AND %s
		""", (*employees, lookup_start, end)),
		("call", f"""
			SELECT employee, call_datetime AS start_time,
				ADDTIME(call_datetime, SEC_TO_TIME(duration)) AS end_time
			FROM `tabEmployee Fincall`
			WHERE employee IN ({placeholders}) AND `date` BETWEEN %s AND %s
				AND calltype NOT IN ('Missed', 'Rejected')
		""", (*employees, lookup_start, end)),
		("meeting", f"""
			SELECT mcr.employee, m.meeting_from AS start_time, m.meeting_to AS end_time,
				m.internal_meeting AS internal
			FROM `tabMeeting` m
			JOIN `tabMeeting Company Representative` mcr ON mcr.parent = m.name
			WHERE mcr.employee IN ({placeholders}) AND m.docstatus = 1
				AND m.meeting_from < %s AND m.meeting_to > %s
		""", (*employees, end_at, start_at)),
		("idle", f"""
			SELECT employee, from_time AS start_time, to_time AS end_time
			FROM `tabEmployee Idle Time`
			WHERE employee IN ({placeholders}) AND `date` BETWEEN %s AND %s
		""", (*employees, lookup_start, end)),
	)
	# kind -> employee -> intervals; meetings split by the Meeting's Internal Meeting flag,
	# as in the Overall Performance chart.
	found = defaultdict(lambda: defaultdict(list))
	for kind, query, params in queries:
		for row in frappe.db.sql(query, params, as_dict=True):
			if not row.start_time or not row.end_time:
				continue
			interval = (max(get_datetime(row.start_time), start_at), min(get_datetime(row.end_time), end_at))
			if interval[1] <= interval[0]:
				continue
			bucket = kind
			if kind == "meeting":
				bucket = "internal_meeting" if row.internal else "external_meeting"
			found[bucket][row.employee].append(interval)
	result = {}
	for employee in employees:
		merged = {kind: _merge_intervals(found[kind][employee]) for kind in
			("application", "call", "internal_meeting", "external_meeting", "idle")}
		active_intervals = _merge_intervals(
			merged["application"] + merged["call"] + merged["internal_meeting"] + merged["external_meeting"]
		)
		meeting_intervals = _merge_intervals(merged["internal_meeting"] + merged["external_meeting"])
		# Calls and meetings are never idle.
		protected_intervals = _merge_intervals(meeting_intervals + merged["call"])
		total = _seconds(active_intervals)
		idle_seconds = max(0, _overlap_seconds(merged["idle"], active_intervals) - _overlap_seconds(merged["idle"], protected_intervals))
		idle_seconds = min(total, idle_seconds)
		# Each second is counted once: external meeting, then internal meeting, then call, then
		# application (less idle), so the parts add up to active + idle.
		external_seconds = _seconds(merged["external_meeting"])
		internal_seconds = _seconds(merged["internal_meeting"]) - _overlap_seconds(merged["internal_meeting"], merged["external_meeting"])
		call_seconds = _seconds(merged["call"]) - _overlap_seconds(merged["call"], meeting_intervals)
		application_seconds = max(0, total - _seconds(protected_intervals) - idle_seconds)
		result[employee] = {
			"active_seconds": round(total - idle_seconds),
			"idle_seconds": round(idle_seconds),
			"progress_percent": round(100 * (total - idle_seconds) / total, 1) if total else 0,
			"application_seconds": round(application_seconds),
			"call_seconds": round(call_seconds),
			"internal_meeting_seconds": round(internal_seconds),
			"external_meeting_seconds": round(external_seconds),
		}
	return result


def _expected_times(team, start, end):
	"""Working hours each member was expected to give, as in Project Time Analysis
	(hours per day less holidays and approved leave). Future days are not counted, and today
	counts only the time since OFFICE_START, up to that day's hours."""
	now = now_datetime()
	today = now.date()
	daily_hours = flt(frappe.db.get_single_value("Productify Configuration", "total_hours_per_day"))
	saturday_hours = flt(frappe.db.get_single_value("Productify Configuration", "total_hours_on_saturday"))
	elapsed_today = max(0, (now - datetime.combine(today, OFFICE_START)).total_seconds() / 3600)

	def hours(employee, from_day, to_day):
		if from_day > to_day:
			return 0
		return get_total_working_hours(employee, from_day.isoformat(), to_day.isoformat(), daily_hours, saturday_hours)

	result = {}
	for row in team:
		total = hours(row.name, start, min(end, today - timedelta(days=1)))
		if start <= today <= end:
			total += min(hours(row.name, today, today), elapsed_today)
		result[row.name] = {"expected_seconds": round(3600 * total)}
	return result


def _billing_times(team, start, end):
	"""Billable time and Billable % per member, as in Project Time Analysis (Deployment Rate)."""
	employees = [row.name for row in team]
	summary = get_billable_summary(employees, start.isoformat(), end.isoformat())
	empty = {"billing_seconds": 0, "internal_seconds": 0, "required_seconds": 0, "billable_percent": 0}
	return {employee: summary.get(employee, empty) for employee in employees}


def _response_cache_key(start, end):
	now = now_datetime()
	# Today's working hours grow through the day, so such ranges are cached per 15 minutes.
	slot = now.hour * 4 + now.minute // 15 if start <= now.date() <= end else None
	payload = json.dumps(
		{
			"manager": frappe.session.user,
			"today": nowdate(),
			"slot": slot,
			"from_date": start.isoformat(),
			"to_date": end.isoformat(),
		},
		separators=(",", ":"),
	)
	return f"{RESPONSE_CACHE_PREFIX}:{hashlib.sha256(payload.encode()).hexdigest()}"


def _build_rows(team, start, end):
	"""Build a productivity forest from the selected Employee hierarchy."""
	counts = _task_counts(team, start, end)
	activity = _activity_times(team, start, end)
	expected = _expected_times(team, start, end)
	billing = _billing_times(team, start, end)
	nodes = {
		row.name: {
			"employee": row.name,
			"employee_name": row.employee_name,
			"image": row.image,
			"reports_to": row.reports_to,
			**counts[row.user_id],
			**activity[row.name],
			**expected[row.name],
			**billing[row.name],
			"children": [],
		}
		for row in team
	}
	employees = {row.name: row for row in team}
	roots = []
	for row in team:
		parent = row.reports_to
		seen = {row.name}
		current = parent
		while current in employees and current not in seen:
			seen.add(current)
			current = employees[current].reports_to
		if not parent or parent not in nodes or current in seen:
			roots.append(nodes[row.name])
		else:
			nodes[parent]["children"].append(nodes[row.name])
	return roots


@frappe.whitelist(methods=["GET"])
def get_team_productivity(from_date: str, to_date: str, without_cache=0):
	"""Return hierarchical team productivity, optionally refreshing its cache.

	rows is a forest of employee nodes with recursive children. progress_percent
	is active / (active + idle), not task completion progress. application_seconds,
	call_seconds, internal_meeting_seconds and external_meeting_seconds split active time (each second
	counted once; meetings, then calls, then application). expected_seconds is
	the working time due in the period so far (Project Time Analysis rule; today from 9:30).
	billing_seconds, required_seconds and billable_percent are Project Time Analysis' Deployment
	Rate figures (billable hours, working hours of the whole period, % Billable).
	"""
	staff_only()
	start, end = _date_range(from_date, to_date)
	if frappe.session.user == "Guest":
		frappe.throw("Login required", frappe.PermissionError)
	cache = frappe.cache()
	key = _response_cache_key(start, end)
	refresh = str(without_cache).lower() in {"1", "true"}
	if not refresh:
		response = cache.get_value(key, expires=True)
		if response is not None:
			return response

	team = _manager_team()
	response = {
		"is_team": bool(team),
		"rows": _build_rows(team, start, end) if team else [],
	}
	cache.set_value(key, response, expires_in_sec=RESPONSE_CACHE_SECONDS)
	return response


NOW_CACHE_SECONDS = 60
NOW_CACHE_PREFIX = "productivity_next:team_productivity:now:v1"
# The desktop app sends a Work Intensity record (with the selected task) every 5 minutes.
NOW_ACTIVE_MINUTES = 15


def _current_work(team):
	"""What each member is doing now, from their latest Work Intensity record today."""
	employees = [row.name for row in team]
	now = now_datetime()
	today = now.date()
	placeholders = ", ".join(["%s"] * len(employees))
	latest = frappe.db.sql(
		f"""
		SELECT wi.employee, wi.time, wi.task,
			COALESCE(wi.key_strokes, 0) + COALESCE(wi.mouse_clicks, 0) + COALESCE(wi.mouse_scrolls, 0)
				+ COALESCE(wi.mouse_moves, 0) AS inputs
		FROM `tabWork Intensity` wi
		JOIN (
			SELECT employee, MAX(time) AS time
			FROM `tabWork Intensity`
			WHERE employee IN ({placeholders}) AND time >= %s
			GROUP BY employee
		) last ON last.employee = wi.employee AND last.time = wi.time
		""",
		(*employees, datetime.combine(today, time.min)),
		as_dict=True,
	)
	by_employee = {row.employee: row for row in latest}
	on_leave = set(
		frappe.get_all(
			"Leave Application",
			filters={
				"employee": ["in", employees],
				"status": "Approved",
				"docstatus": 1,
				"from_date": ["<=", today],
				"to_date": [">=", today],
			},
			pluck="employee",
		)
	)
	tasks = {
		row.name: row
		for row in frappe.get_all(
			"Task",
			filters={"name": ["in", list({row.task for row in latest if row.task}) or [""]]},
			fields=["name", "subject", "project"],
		)
	}
	projects = {
		row.name: row.project_name
		for row in frappe.get_all(
			"Project",
			filters={"name": ["in", list({row.project for row in tasks.values() if row.project}) or [""]]},
			fields=["name", "project_name"],
		)
	}

	result = {}
	for employee in employees:
		row = by_employee.get(employee)
		recent = bool(row) and get_datetime(row.time) >= now - timedelta(minutes=NOW_ACTIVE_MINUTES)
		task = tasks.get(row.task) if recent and row.task else None
		if recent:
			status = "working" if task else "no_task"
		elif employee in on_leave:
			status = "on_leave"
		else:
			status = "away" if row else "not_started"
		result[employee] = {
			"status": status,
			"idle": bool(recent and not row.inputs),
			"last_seen": get_datetime(row.time).strftime("%H:%M") if row else None,
			"task": task.name if task else None,
			"task_subject": task.subject if task else None,
			"project": task.project if task else None,
			"project_name": projects.get(task.project) if task and task.project else None,
		}
	return result


@frappe.whitelist(methods=["GET"])
def get_team_current_work():
	"""Return {"is_team", "members": {employee: {...}}} for the signed-in manager's team.

	status is no_task (tracking now without a task), working (tracking now on a task), away
	(tracked earlier today), not_started or on_leave. Cached for a minute.
	"""
	staff_only()
	if frappe.session.user == "Guest":
		frappe.throw("Login required", frappe.PermissionError)
	cache = frappe.cache()
	key = f"{NOW_CACHE_PREFIX}:{hashlib.sha256(frappe.session.user.encode()).hexdigest()}"
	response = cache.get_value(key, expires=True)
	if response is not None:
		return response
	team = _manager_team()
	response = {"is_team": bool(team), "members": _current_work(team) if team else {}}
	cache.set_value(key, response, expires_in_sec=NOW_CACHE_SECONDS)
	return response


@frappe.whitelist(methods=["POST"])
def start_team_task(task):
	"""Before a manager starts the timer on a team member's task, add the manager to the task's
	assignments (Assigned To). Pending On (Task.assignee) is not changed.

	Allowed for tasks pending on or assigned to anyone in the manager's Team Productivity list
	(their whole Reports-To tree on the Productify Subscription list).
	"""
	staff_only()
	user = frappe.session.user
	doc = frappe.get_doc("Task", task)
	assigned = set(json.loads(doc._assign or "[]"))
	if user == doc.assignee or user in assigned:
		return {"assigned": False}

	team_users = {row.user_id for row in _manager_team() if row.user_id and row.user_id != user}
	if not ({doc.assignee} | assigned) & team_users:
		frappe.throw(
			frappe._("You can start only your own tasks or tasks of your team members."),
			frappe.PermissionError,
		)

	from frappe.desk.form.assign_to import add

	add({"assign_to": [user], "doctype": "Task", "name": doc.name, "description": doc.subject})
	return {"assigned": True}
