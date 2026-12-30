"""Daily look for activity that does not look natural (held keys, auto-clickers, blocked software).

Off unless "Check for Unusual Activity" is ticked in Productify Configuration. Results are Activity
Check records that only the reviewer named there can open. Nobody else is told: a pattern is a
question, not a proof (voice typing and AI tools also type very fast).
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from statistics import mean, pstdev

import frappe
from frappe.utils import add_days, getdate, nowdate

SLOT = timedelta(minutes=5)  # the desktop app sends one Work Intensity record every 5 minutes
FAST_KEYS = 3000  # in 5 minutes; a fast typist reaches about 2,500
FAST_KEYS_SLOTS = 2
CLICKS_ONLY = 20
CLICKS_ONLY_SLOTS = 6
KEYS_ONLY = 50
KEYS_ONLY_SLOTS = 3
SAME_COUNT_SLOTS = 6
SAME_COUNT_SPREAD = 0.05

REASONS = {
	"fast_keys": "Keys too fast for typing by hand",
	"clicks_only": "Only mouse clicks, no typing, for 30 minutes or more",
	"keys_only": "Only keys, mouse not touched, for 15 minutes or more",
	"same_count": "Almost the same count every 5 minutes",
	"blocked_software": "Blocked or automation software was open",
}


def runs(slots, matches, length):
	"""Unbroken runs of at least `length` slots that all match."""
	found, current = [], []
	for slot in slots:
		if not matches(slot):
			if len(current) >= length:
				found.append(current)
			current = []
			continue
		if current and slot.time - current[-1].time != SLOT:
			if len(current) >= length:
				found.append(current)
			current = []
		current.append(slot)
	if len(current) >= length:
		found.append(current)
	return found


def find_patterns(slots):
	"""{reason: [slots]} for one person's day. Slots are in time order with keys, clicks, moves."""
	found = {}
	fast = [slot for slot in slots if slot.keys_ > FAST_KEYS]
	if len(fast) >= FAST_KEYS_SLOTS:
		found["fast_keys"] = fast
	for reason, matches, length in (
		("clicks_only", lambda s: s.clicks >= CLICKS_ONLY and not s.keys_, CLICKS_ONLY_SLOTS),
		("keys_only", lambda s: s.keys_ >= KEYS_ONLY and not s.clicks and s.moves < 50, KEYS_ONLY_SLOTS),
	):
		if hits := runs(slots, matches, length):
			found[reason] = [slot for run in hits for slot in run]
	for i in range(len(slots) - SAME_COUNT_SLOTS + 1):
		window = slots[i : i + SAME_COUNT_SLOTS]
		if window[-1].time - window[0].time != SLOT * (SAME_COUNT_SLOTS - 1):
			continue
		for key in ("keys_", "clicks"):
			counts = [slot[key] for slot in window]
			if mean(counts) >= 20 and pstdev(counts) / mean(counts) < SAME_COUNT_SPREAD:
				found.setdefault("same_count", window)
	return found


def _slots(day):
	start = datetime.combine(day, time.min)
	rows = frappe.db.sql(
		"""
		SELECT employee, time, COALESCE(key_strokes, 0) AS keys_, COALESCE(mouse_clicks, 0) AS clicks,
			COALESCE(mouse_scrolls, 0) + COALESCE(mouse_moves, 0) AS moves
		FROM `tabWork Intensity`
		WHERE time >= %s AND time < %s
		ORDER BY employee, time
		""",
		(start, start + timedelta(days=1)),
		as_dict=True,
	)
	people = defaultdict(list)
	for row in rows:
		people[row.employee].append(row)
	return people


def _windows(employee, day, slots):
	"""How many windows were used in these slots, and the program most in front."""
	start, end = slots[0].time, slots[-1].time + SLOT
	usage = frappe.db.sql(
		"""
		SELECT application_name, from_time, to_time FROM `tabApplication Usage log`
		WHERE date = %s AND employee = %s AND from_time < %s AND to_time > %s
		""",
		(day, employee, end, start),
		as_dict=True,
	)
	seconds, count = defaultdict(float), 0
	for row in usage:
		inside = [s for s in slots if row.from_time < s.time + SLOT and row.to_time > s.time]
		if not inside:
			continue
		count += 1
		for slot in inside:
			overlap = min(row.to_time, slot.time + SLOT) - max(row.from_time, slot.time)
			seconds[row.application_name or "?"] += overlap.total_seconds()
	return count, max(seconds, key=seconds.get) if seconds else None


def _describe(reason, slots, windows, program):
	line = f"{REASONS[reason]}: {len(slots) * 5} minutes between {slots[0].time:%H:%M} and {slots[-1].time + SLOT:%H:%M}"
	line += f", most in 5 minutes: {max(s.keys_ for s in slots)} keys, {max(s.clicks for s in slots)} clicks"
	return line + f", {windows} windows used" + (f", mostly {program}" if program else "") + "."


def check_day(day):
	"""{employee: {"reasons": [...], "details": [...]}} for one day. Only reads."""
	day = getdate(day)
	result = defaultdict(lambda: {"reasons": [], "details": []})
	for employee, slots in _slots(day).items():
		for reason, hits in find_patterns(slots).items():
			result[employee]["reasons"].append(REASONS[reason])
			result[employee]["details"].append(_describe(reason, hits, *_windows(employee, day, hits)))
	start = datetime.combine(day, time.min)
	for row in frappe.get_all(
		"Software Session",
		filters={"blocked": 1, "opened_at": ["between", [start, start + timedelta(days=1) - timedelta(seconds=1)]]},
		fields=["employee", "software_name", "opened_at", "closed_at"],
		order_by="opened_at",
		limit_page_length=0,
	):
		found = result[row.employee]
		if REASONS["blocked_software"] not in found["reasons"]:
			found["reasons"].append(REASONS["blocked_software"])
		until = f" to {row.closed_at:%H:%M}" if row.closed_at else ""
		found["details"].append(f"{row.software_name} was open from {row.opened_at:%H:%M}{until}.")
	return dict(result)


def reviewer():
	"""The one user who gets the results; None while the check is off."""
	settings = frappe.get_cached_doc("Productify Configuration")
	return settings.get("activity_check_reviewer") if settings.get("enable_activity_check") else None


def run_daily(day=None):
	"""Registered at 06:30 in hooks.py, for the day before."""
	user = reviewer()
	if not user:
		return 0
	day = getdate(day or add_days(nowdate(), -1))
	created = 0
	for employee, found in check_day(day).items():
		if frappe.db.exists("Activity Check", {"employee": employee, "date": day}):
			continue
		frappe.get_doc(
			{
				"doctype": "Activity Check",
				"employee": employee,
				"date": day,
				"reasons": "\n".join(found["reasons"]),
				"details": "\n".join(found["details"]),
			}
		).insert(ignore_permissions=True)
		created += 1
	if created:
		people = "1 person" if created == 1 else f"{created} people"
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"subject": f"Unusual activity on {day:%d %b} for {people}. Only you can see this.",
				"document_type": "Activity Check",
			}
		).insert(ignore_permissions=True)
	return created


def query_conditions(user=None, doctype=None):
	user = user or frappe.session.user
	return "" if user in ("Administrator", reviewer()) else "1=0"


def has_permission(doc, ptype=None, user=None, debug=False):
	return (user or frappe.session.user) in ("Administrator", reviewer())
