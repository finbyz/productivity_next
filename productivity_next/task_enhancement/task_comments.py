"""Task comments and "Pending on ..." for the Productify desktop app.

A task can wait on something outside the team: the client, another task. That is kept apart from Task.status (ERPNext's daily overdue job rewrites the status of
late tasks) and from Task.on_hold (projects parked as a whole, hidden from the task lists).
The task stays in every list; the screens show "Pending on Client" and the reason.

Every change is also an ordinary Comment on the Task, so the app and the ERP form show one history.
"""

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import cint, escape_html, get_fullname, getdate, now_datetime, nowdate
from productivity_next.access import staff_only

# A colleague is not a choice: the task is transferred to them and shows in Pending On (assignee)
WAITING_ON = ("Client", "Another task", "Other")
WAITING_FIELDS = ("waiting_on", "waiting_reason", "waiting_since", "waiting_by", "waiting_follow_up")
FINISHED = ("Completed", "Cancelled", "Closed", "Template")
MAX_LENGTH = 2000
MAX_TASKS = 2500

CUSTOM_FIELDS = {
	"Task": [
		{
			"fieldname": "waiting_on",
			"label": "Work Pending On",
			"fieldtype": "Select",
			"options": "\n" + "\n".join(WAITING_ON),
			"insert_after": "status",
			"in_standard_filter": 1,
		},
		{"fieldname": "waiting_reason", "label": "Pending Reason", "fieldtype": "Small Text", "insert_after": "waiting_on"},
		{"fieldname": "waiting_since", "label": "Pending Since", "fieldtype": "Datetime", "insert_after": "waiting_reason"},
		{
			"fieldname": "waiting_by",
			"label": "Marked Pending By",
			"fieldtype": "Link",
			"options": "User",
			"insert_after": "waiting_since",
		},
		{"fieldname": "waiting_follow_up", "label": "Follow Up On", "fieldtype": "Date", "insert_after": "waiting_by"},
	]
}


def ensure_task_fields():
	"""Create the fields above. They are set from the app, so the ERP form shows them read-only."""
	fields = [
		{
			**field,
			"read_only": 1,
			"no_copy": 1,
			"module": "Task Enhancement",
			"depends_on": None if field["fieldname"] == "waiting_on" else "eval:doc.waiting_on",
		}
		for field in CUSTOM_FIELDS["Task"]
	]
	create_custom_fields({"Task": fields}, ignore_validate=True)


def has_waiting_fields():
	return frappe.get_meta("Task").has_field("waiting_on")


def clear_waiting_fields(doc):
	"""A finished task waits on nobody. Called from the Task's before_validate."""
	if doc.status in FINISHED and doc.get("waiting_on"):
		for field in WAITING_FIELDS:
			doc.set(field, None)


def is_waiting(task):
	"""True while a pending task should not be chased: until its follow-up date, if it has one."""
	if not task.get("waiting_on"):
		return False
	follow_up = task.get("waiting_follow_up")
	return not follow_up or getdate(follow_up) > getdate(nowdate())


@frappe.whitelist(methods=["POST"])
def set_waiting(task, waiting_on, reason, follow_up=None):
	"""Mark the task as pending on the client, another task or something else."""
	staff_only()
	doc = _task(task, "write")
	if waiting_on not in WAITING_ON:
		frappe.throw(_("Choose who or what the task is pending on."), frappe.ValidationError)
	reason = _text(reason, _("Please write the reason."))
	if doc.status in FINISHED:
		frappe.throw(_("This task is already {0}.").format(_(doc.status)), frappe.ValidationError)
	if not has_waiting_fields():
		frappe.throw(_("Pending on is not set up on this site yet."), frappe.ValidationError)
	if follow_up and getdate(follow_up) < getdate(nowdate()):
		frappe.throw(_("The follow-up date cannot be in the past."), frappe.ValidationError)

	values = {
		"waiting_on": waiting_on,
		"waiting_reason": reason,
		"waiting_since": now_datetime(),
		"waiting_by": frappe.session.user,
		"waiting_follow_up": getdate(follow_up) if follow_up else None,
	}
	# Only these fields change: a full save would stop on unrelated missing fields of old tasks
	doc.db_set(values)
	label = _("Pending on {0}").format(_(waiting_on))
	_add_comment(doc, reason, label)
	_notify(doc, label, reason)
	return _flags(doc)


@frappe.whitelist(methods=["POST"])
def clear_waiting(task, note=None):
	"""The task is no longer pending on anyone; work can go on."""
	staff_only()
	doc = _task(task, "write")
	if not has_waiting_fields() or not doc.get("waiting_on"):
		return _flags(doc)
	label = _("No longer pending on {0}").format(_(doc.waiting_on))
	doc.db_set({field: None for field in WAITING_FIELDS})
	note = (note or "").strip()[:MAX_LENGTH]
	_add_comment(doc, note, label)
	_notify(doc, label, note)
	return _flags(doc)


@frappe.whitelist(methods=["POST"])
def transfer_task(task, assignee, note):
	"""Change Pending On (Task.assignee) and keep the note on what is done and what is next."""
	staff_only()
	doc = _task(task, "write")
	note = _text(note, _("Please write what is done and what is next."))
	if doc.status in FINISHED:
		frappe.throw(_("This task is already {0}.").format(_(doc.status)), frappe.ValidationError)
	if not frappe.db.get_value("User", {"name": assignee, "enabled": 1, "user_type": "System User"}):
		frappe.throw(_("Select a user."), frappe.ValidationError)
	if assignee == doc.assignee:
		frappe.throw(_("The task is already pending on {0}.").format(get_fullname(assignee)), frappe.ValidationError)

	doc.assignee = assignee
	doc.save()
	label = _("Transferred to {0}").format(get_fullname(assignee))
	_add_comment(doc, note, label)
	_notify(doc, label, note, users=[assignee])
	return _flags(doc)


@frappe.whitelist(methods=["GET"])
def get_comments(task):
	staff_only()
	doc = _task(task, "read")
	return {
		"comments": frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Task", "reference_name": doc.name, "comment_type": "Comment"},
			fields=["name", "content", "comment_by", "comment_email", "creation"],
			order_by="creation asc",
			limit_page_length=0,
		),
		"task": _flags(doc),
	}


@frappe.whitelist(methods=["POST"])
def add_comment(task, content):
	"""Anyone who can open the task can comment on it, as on the ERP form."""
	staff_only()
	doc = _task(task, "read")
	content = _text(content, _("Please write a comment."))
	name = _add_comment(doc, content)
	_notify(doc, _("New comment"), content)
	return name


@frappe.whitelist(methods=["POST"])  # read-only; POST because the task list can be long
def get_task_flags(tasks):
	"""{task: {waiting_on, ..., comments}} for the listed tasks the user can read. All task
	screens of the app use this one call, whatever report or method their list comes from."""
	staff_only()
	tasks = frappe.parse_json(tasks)
	if not isinstance(tasks, list) or any(not isinstance(task, str) or not task for task in tasks):
		frappe.throw(_("Tasks must be a list of Task IDs."), frappe.ValidationError)
	tasks = list(dict.fromkeys(tasks))[:MAX_TASKS]
	if not tasks:
		return {}
	fields = ["name", *(WAITING_FIELDS if has_waiting_fields() else ())]
	rows = frappe.get_list("Task", filters={"name": ["in", tasks]}, fields=fields, limit_page_length=0)
	if not rows:
		return {}
	Comment = frappe.qb.DocType("Comment")
	from frappe.query_builder.functions import Count

	counts = dict(
		frappe.qb.from_(Comment)
		.select(Comment.reference_name, Count(Comment.name))
		.where(Comment.reference_doctype == "Task")
		.where(Comment.comment_type == "Comment")
		.where(Comment.reference_name.isin([row.name for row in rows]))
		.groupby(Comment.reference_name)
		.run()
	)
	return {row.name: {**row, "comments": cint(counts.get(row.name))} for row in rows}


def _task(name, ptype):
	doc = frappe.get_doc("Task", name)
	doc.check_permission(ptype)
	return doc


def _text(value, message):
	value = (value or "").strip()
	if not value:
		frappe.throw(message, frappe.ValidationError)
	if len(value) > MAX_LENGTH:
		frappe.throw(_("Please keep it under {0} characters.").format(MAX_LENGTH), frappe.ValidationError)
	return value


def _flags(doc):
	return {"name": doc.name, **{field: doc.get(field) for field in WAITING_FIELDS}}


def _html(text):
	return escape_html(text).replace("\r\n", "\n").replace("\n", "<br>")


def _add_comment(doc, text, label=None):
	parts = [f"<b>{escape_html(label)}</b>"] if label else []
	if text:
		parts.append(_html(text))
	return doc.add_comment("Comment", "<br>".join(parts), comment_by=get_fullname(frappe.session.user)).name


def _notify(doc, label, text, users=None):
	"""Bell entry and pop-up for Pending On and the creator, never for the person who wrote it."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	users = set(users or [doc.assignee, doc.owner]) - {frappe.session.user, "Administrator", "Guest", None, ""}
	if not users:
		return
	short = " ".join(text.split())
	short = short[:137] + "..." if len(short) > 140 else short
	subject = f"<b>{escape_html(get_fullname(frappe.session.user))}</b>: {escape_html(label)}, {escape_html(doc.subject or doc.name)}"
	enqueue_create_notification(
		sorted(users),
		{
			# "Alert" never sends an email
			"type": "Alert",
			"document_type": "Task",
			"document_name": doc.name,
			"subject": f"{subject}. {escape_html(short)}" if short else subject,
			"from_user": frappe.session.user,
		},
	)
