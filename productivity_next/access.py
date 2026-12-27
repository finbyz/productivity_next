"""Who may read whose Productify data.

Rule (agreed 1 Nov 2026, widened 2 Nov 2026):
  - an employee sees their own data and that of everyone who reports to them,
    directly or indirectly (Employee "Reports To" chain);
  - a user also sees every employee whose Employee record ERPNext lets them read
    (role permissions and User Permissions), e.g. HR or accounts managers;
  - Productify Manager and System Manager see everyone's;
  - portal (Website) users see no employee data.

Since 27 Dec 2026 client logins (Website Users) and guests are always refused: every whitelisted
method of this app starts with staff_only(), except the few listed in tests/test_access.py.
The observe mode below is for staff only.

Endpoints called by the desktop / mobile apps start in observe mode: a call that the
rule would refuse is only written to logs/productify_access.log. Endpoints listed in
site_config "productify_access_enforce" (or all, with "*") refuse such calls instead.

guest_ok=True is only for get_allowed_modules, which the mobile app calls without its sign-in.
"""

import frappe
from frappe import _

MANAGER_ROLES = {"Productify Manager", "System Manager"}
CACHE_SECONDS = 600


def employee_of(value):
	"""Employee for an Employee ID or a User ID; None when it is neither."""
	if not value or not isinstance(value, str):
		return None
	if frappe.db.exists("Employee", value):
		return value
	return frappe.db.get_value("Employee", {"user_id": value}, "name")


def visible_employees(user=None):
	"""Employees the user may see; None means everyone."""
	user = user or frappe.session.user
	if user == "Administrator" or MANAGER_ROLES & set(frappe.get_roles(user)):
		return None
	key = f"productify_visible_employees:{user}"
	cached = frappe.cache.get_value(key)
	if cached is not None:
		return set(cached)
	me = frappe.db.get_value("Employee", {"user_id": user}, "name")
	visible = set()
	if me:
		visible, frontier = {me}, [me]
		while frontier:
			reports = frappe.get_all("Employee", filters={"reports_to": ["in", frontier]}, pluck="name")
			frontier = [e for e in reports if e not in visible]
			visible.update(frontier)
	visible.update(_readable_employees(user))
	frappe.cache.set_value(key, sorted(visible), expires_in_sec=CACHE_SECONDS)
	return visible


def _readable_employees(user):
	"""Employees whose record ERPNext lets the user read (roles and User Permissions)."""
	if frappe.db.get_value("User", user, "user_type") != "System User":
		return []
	try:
		return frappe.get_list("Employee", pluck="name", user=user, limit_page_length=0, order_by="")
	except frappe.PermissionError:
		return []


def is_staff(user=None):
	user = user or frappe.session.user
	return user == "Administrator" or frappe.db.get_value("User", user, "user_type") == "System User"


def staff_only():
	"""Refuse guests and client logins (Website Users). First line of every whitelisted method.

	Web calls only: background jobs and scripts have no request.
	"""
	if getattr(frappe, "request", None) and not is_staff():
		note_refusal("not a staff login", enforce=True)


def _endpoint():
	path = frappe.request.path if getattr(frappe, "request", None) else ""
	return path.rsplit("/", 1)[-1] or "?"


# Activity records of one employee each, hooked in hooks.py: the standard list, form, REST and AI
# tools follow the same rule as this app's own methods. User Permissions alone are not enough: a
# site can switch them off for one field ("Ignore User Permissions" on Employee Idle Time).
EMPLOYEE_LOGS = (
	"Application Usage log", "Screen Screenshot Log", "URL Access Log", "Employee Idle Time",
	"Work Intensity", "Application Checkin Checkout", "Location History", "Employee Fincall",
	"Productify Work Summary", "Working Hours Exception", "Productify Error Log", "Productify API Log",
)


# Whoever may open a Lead reads what was done on it, by whoever (Mukesh, 27 Dec 2026): its
# meetings, their transcripts and its calls. Reading only: changing stays with the people of the record.
READ_TYPES = {"read", "select", "print", "report", "export"}


def readable_leads_sql(user):
	"""Subquery with the names of the Leads the user may read; "" when there are none."""
	if not is_staff(user) or not frappe.has_permission("Lead", "read", user=user):
		return ""
	from frappe.desk.reportview import build_match_conditions

	match = (build_match_conditions("Lead", user=user) or "").replace("%%", "%")
	return "select `tabLead`.name from `tabLead`" + (f" where {match}" if match else "")


def can_read_lead(lead, user):
	return bool(
		lead and is_staff(user) and frappe.db.exists("Lead", lead)
		and frappe.has_permission("Lead", "read", doc=lead, user=user)
	)


def log_query_conditions(user=None, doctype=None):
	"""Lists of EMPLOYEE_LOGS show the employees the user may see. Client logins are left to
	their role permissions (the Customer role may read screenshots of its own project)."""
	user = user or frappe.session.user
	if doctype not in EMPLOYEE_LOGS or not is_staff(user):
		return ""
	visible = visible_employees(user)
	if visible is None:
		return ""
	names = ", ".join(frappe.db.escape(name) for name in sorted(visible)) or "''"
	condition = f"`tab{doctype}`.`employee` in ({names})"
	if doctype == "Employee Fincall" and (leads := readable_leads_sql(user)):
		condition = (
			f"({condition} or (`tabEmployee Fincall`.link_to = 'Lead'"
			f" and `tabEmployee Fincall`.link_name in ({leads})))"
		)
	return condition


def log_has_permission(doc, ptype=None, user=None, debug=False):
	"""Same rule for one record: the employee on it now and, when it is being changed, the saved one."""
	user = user or frappe.session.user
	if not is_staff(user):
		return True
	visible = visible_employees(user)
	if visible is None:
		return True
	employees = {doc.get("employee")}
	if doc.get("name") and not doc.is_new():
		employees.add(frappe.db.get_value(doc.doctype, doc.name, "employee"))
	if all(employee in visible for employee in employees if employee):
		return True
	return bool(
		doc.doctype == "Employee Fincall" and ptype in READ_TYPES
		and doc.get("link_to") == "Lead" and can_read_lead(doc.get("link_name"), user)
	)


def note_refusal(reason, *targets, enforce=False):
	"""Write a refused call to logs/productify_access.log and, when enforced, refuse it."""
	# Frappe sets these loggers to ERROR level, so write at that level
	frappe.logger("productify_access", allow_site=True, max_size=5_000_000, file_count=5).error(
		f"{'DENIED' if enforce else 'WOULD-DENY'} {_endpoint()} caller={frappe.session.user} targets={list(targets)} reason={reason}"
	)
	if enforce:
		frappe.throw(_("You are not permitted to view this employee's data."), frappe.PermissionError)


def _enforced(endpoint):
	setting = frappe.conf.get("productify_access_enforce") or []
	return setting == "*" or endpoint in setting


def check_employee_access(*targets, enforce=False, guest_ok=False):
	"""Check the caller may see every target (Employee or User ID; empty = caller's own data).

	Returns True when allowed. Otherwise logs the call, and raises PermissionError when the
	endpoint is enforced (by argument or by site_config) or the caller is not signed in
	(unless guest_ok).
	"""
	user = frappe.session.user
	reason = None
	if user == "Guest":
		reason = "not logged in"
	else:
		visible = visible_employees(user)
		if visible is not None:
			for target in targets:
				if not target:
					continue
				employee = employee_of(target)
				if employee not in visible:
					reason = f"{employee or target} is outside the caller's team"
					break
	if not reason:
		return True

	enforce = enforce or _enforced(_endpoint())
	# web calls only: background jobs and scripts have no request
	if getattr(frappe, "request", None) and not (guest_ok if user == "Guest" else is_staff(user)):
		enforce = True
	note_refusal(reason, *targets, enforce=enforce)
	return False


def employee_condition(column, employee, values):
	"""SQL condition for a report: the asked employee (refused outside the team), else everyone
	the caller may see. Adds its values to `values`; "" when there is nothing to limit."""
	if employee:
		check_employee_access(employee, enforce=True)
		values["employee"] = employee
		return f"{column} = %(employee)s"
	visible = visible_employees()
	if visible is None:
		return ""
	values["visible_employees"] = tuple(sorted(visible)) or ("",)
	return f"{column} in %(visible_employees)s"


import re as _re

_DATE_ARGS = {"start_date", "end_date", "date", "from_date", "to_date"}
_PERSON_ARGS = {"user", "employee"}
_PHONE_ARGS = {"client_no", "customer_no", "employee_mobile"}
_PHONE = _re.compile(r"^[0-9+\-() ]{1,25}$")
_URLISH = _re.compile(r"^[\w.\-:/%?=&#~+@ ]{1,500}$")


_ISO_DATE = _re.compile(r"^\d{4}-\d{2}-\d{2}([T ][\d:.+Z-]*)?$")


def sql_values(person, start_date, end_date):
	"""Query values for one person and period (the person under both names the queries use)."""
	return {
		"user": person, "employee": person,
		"start_date": str(start_date), "end_date": str(end_date),
		"start_dt": f"{start_date} 00:00:00", "end_dt": f"{end_date} 23:59:59",
	}


def validate_sql_args(**values):
	"""Reject argument values that are not of their expected kind.

	Several Productify queries put these values into SQL text, so anything that is not a
	real date, an existing Employee/User/Project/DocType, an hour or a phone number is
	refused before the query runs. Only plain values are taken: text, a date for the date
	arguments, a whole number for hours and phone numbers. Lists and objects are refused.
	"""
	from datetime import date as date_type

	from frappe.utils import get_datetime, getdate

	for name, value in values.items():
		if value in (None, ""):
			continue
		allowed = (str, int)
		if name in _DATE_ARGS or name == "call_datetime":
			allowed = (str, date_type)  # a datetime is a date too
		elif name in _PERSON_ARGS or name in ("project", "url_data"):
			allowed = str
		try:
			if not isinstance(value, allowed):
				ok = False
			elif name in _DATE_ARGS:
				getdate(value)
				ok = bool(_ISO_DATE.match(str(value)))
			elif name == "call_datetime":
				get_datetime(value)
				ok = "'" not in str(value) and "\\" not in str(value)
			elif name in _PERSON_ARGS:
				ok = value == "Administrator" or bool(employee_of(value)) or bool(frappe.db.exists("User", value))
			elif name == "project":
				ok = bool(frappe.db.exists("Project", value))
			elif name == "hour":
				ok = 0 <= int(value) <= 23
			elif name in _PHONE_ARGS:
				ok = bool(_PHONE.match(str(value)))
			elif name == "url_data":
				ok = bool(_URLISH.match(str(value)))
			else:
				ok = "'" not in str(value) and "\\" not in str(value)
		except Exception:
			ok = False
		if not ok:
			frappe.throw(_("Invalid value for {0}").format(name), frappe.ValidationError)
