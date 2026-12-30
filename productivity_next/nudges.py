"""Friendly pop-ups to the person, like a co-worker helping to focus. Never sent to a manager.

Off unless "Friendly Nudges" is ticked in Productify Configuration. "Nudges Only For" limits them to
one user, to try the wording first. One message per line in "Nudge Messages" replaces NO_TASK.
"""

import random

import frappe
from frappe.utils import cint, now_datetime

NO_TASK = (
	"Hi {name}, your timer is looking for a task to hang out with. Pick one and make its day?",
	"{name}, great work deserves credit. Start a task so this time counts for you.",
	"Psst {name}, no task is running. Your future self, filling the timesheet, says thank you in advance.",
	"{name}, your tasks are playing hide and seek. Found one yet?",
	"Quick one {name}: which task are we on? One click and I will stop asking, promise.",
	"{name}, chai done? Your next task is warmed up and ready too.",
)
IDLE = (
	"{name}, \"{task}\" is still running and misses you. Back to it, or shall we pause the timer?",
	"All quiet here, {name}. If you are on a break, enjoy it and pause the task.",
	"{name}, stuck on \"{task}\"? A quick word with a colleague often does the trick.",
	"Your keyboard is taking a nap, {name}. Wake it up when you are ready, \"{task}\" will wait.",
)
SENT_KEY = "productivity_next:friendly_nudge"


def settings():
	doc = frappe.get_cached_doc("Productify Configuration")
	own = tuple(line.strip() for line in (doc.get("nudge_messages") or "").splitlines() if line.strip())
	return frappe._dict(
		enabled=cint(doc.get("friendly_nudges")),
		only_for=doc.get("nudges_only_for"),
		minutes=max(cint(doc.get("nudge_every_minutes")) or 30, 10),
		no_task=own or NO_TASK,
	)


def covers(config, user):
	return bool(config.enabled and (not config.only_for or config.only_for == user))


def write(messages, last, **values):
	"""A message other than the last one. Plain replace: a % or {x} in own wording is no error."""
	template = random.choice([m for m in messages if m != last] or list(messages))
	text = template
	for key, value in values.items():
		text = text.replace("{" + key + "}", str(value or ""))
	return template, text


def _in_meeting(employees):
	now = now_datetime()
	return set(
		frappe.db.sql_list(
			"""
			SELECT mcr.employee FROM `tabMeeting` m
			JOIN `tabMeeting Company Representative` mcr ON mcr.parent = m.name
			WHERE m.meeting_from <= %s AND m.meeting_to >= %s AND m.docstatus < 2 AND mcr.employee IN %s
			""",
			(now, now, tuple(employees)),
		)
	)


def send_nudges(employees, current, config=None):
	"""Nudge people tracking without a task, or idle on a running one. Returns {user: message}."""
	config = config or settings()
	due = {}
	for row in employees:
		now = current.get(row.name) or {}
		if not covers(config, row.user_id):
			continue
		if now.get("status") == "no_task" and not now.get("idle"):
			due[row.name] = (row, config.no_task, None)
		elif now.get("status") == "working" and now.get("idle"):
			due[row.name] = (row, IDLE, now.get("task_subject"))
	if not due:
		return {}
	busy, cache, sent = _in_meeting(due), frappe.cache(), {}
	for employee, (row, messages, task) in due.items():
		wait, last = f"{SENT_KEY}:wait:{row.user_id}", f"{SENT_KEY}:last:{row.user_id}"
		if employee in busy or cache.get_value(wait, expires=True):
			continue
		first_name = (row.employee_name or "there").split()[0]
		template, text = write(messages, cache.get_value(last, expires=True), name=first_name, task=task)
		frappe.publish_realtime("order_notification", {"message": text}, user=row.user_id)
		cache.set_value(wait, 1, expires_in_sec=config.minutes * 60 - 60)
		cache.set_value(last, template, expires_in_sec=7 * 86400)
		sent[row.user_id] = text
	return sent
