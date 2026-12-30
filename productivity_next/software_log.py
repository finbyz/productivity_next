"""Programs opened and closed on the computer, sent by the desktop app (one record per opening)."""

import json
import re

import frappe
from frappe.utils import get_datetime

from productivity_next.access import check_employee_access, staff_only

MAX_SESSIONS = 200
SESSION_ID = re.compile(r"[0-9a-f-]{36}")
# Programs that click, type or keep the screen awake by themselves
AUTOMATION = (
	"autoclicker", "opautoclicker", "gsautoclicker", "fastautoclicker", "mousejiggler", "movemouse",
	"mousemover", "autohotkey", "tinytask", "jiggler", "autokeyboard", "murgee",
)


def simple_name(value):
	"""'One Drive', 'OneDrive.exe' -> 'onedrive'"""
	value = re.sub(r"\.(exe|app)$", "", (value or "").strip().lower())
	return re.sub(r"[^a-z0-9]", "", value)


def blocked_names(employee):
	rows = frappe.get_all("Blocked Software", fields=["software_name", "application_id", "employee"], limit_page_length=0)
	names = {simple_name(v) for r in rows if r.employee in (None, "", employee) for v in (r.software_name, r.application_id)}
	return names - {""}


def is_blocked(names, blocked):
	names = {simple_name(name) for name in names} - {""}
	return bool(names & blocked) or any(name.startswith(AUTOMATION) for name in names)


@frappe.whitelist(methods=["POST"])
def save_sessions(employee, sessions=None):
	"""Save programs opened or closed. Safe to repeat: the desktop app makes the record id.

	Returns the saved ids and the names the app must watch for even without a window."""
	staff_only()
	check_employee_access(employee or "?", enforce=True)
	sessions = json.loads(sessions) if isinstance(sessions, str) else sessions or []
	blocked = blocked_names(employee)
	saved = []
	for row in sessions[:MAX_SESSIONS]:
		name = str(row.get("id") or "")
		if not SESSION_ID.fullmatch(name) or not row.get("opened_at"):
			continue
		closed_at = get_datetime(row["closed_at"]) if row.get("closed_at") else None
		owner = frappe.db.get_value("Software Session", name, "employee")
		if owner:
			if owner != employee:
				continue
			if closed_at:
				frappe.db.set_value("Software Session", name, "closed_at", closed_at)
		else:
			doc = frappe.new_doc("Software Session")
			doc.update(
				{
					"employee": employee,
					"computer_name": str(row.get("computer_name") or "")[:140],
					"software_name": str(row.get("software_name") or row.get("process_name") or "?")[:140],
					"process_name": str(row.get("process_name") or "")[:140],
					"opened_at": get_datetime(row["opened_at"]),
					"closed_at": closed_at,
					"blocked": int(is_blocked((row.get("software_name"), row.get("process_name")), blocked)),
				}
			)
			doc.insert(ignore_permissions=True, set_name=name)
		saved.append(name)
	return {"saved": saved, "watch": sorted(blocked | set(AUTOMATION))}


def delete_old_sessions():
	"""Same number of days as the application logs (Productify Configuration)."""
	from frappe.utils import add_days, cint, now_datetime

	days = cint(frappe.db.get_single_value("Productify Configuration", "keep_application_logs_for_days")) or 60
	frappe.db.delete("Software Session", {"opened_at": ["<", add_days(now_datetime(), -days)]})
