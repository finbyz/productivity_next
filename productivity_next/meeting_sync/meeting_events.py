# Copyright (c) 2026, FinByz Tech Pvt Ltd and contributors
# For license information, please see license.txt
"""Meeting doc events for meetings created by the sync (ported from finbyz doc_events)."""

import frappe
from frappe import _

from productivity_next.meeting_sync.common import GOOGLE_MEET, TEAMS
from productivity_next.meeting_sync.meeting_rules import align_party_project_task

# Set from the provider's call record; users may not change them on a synced meeting.
SYNCED_LOCKED_FIELDS = ("meeting_from", "meeting_to")

def queue_missing_meeting(doc, method=None):
	"""Queue Meeting creation when a call log has both times and no linked Meeting."""
	if not (doc.get("actual_start") and doc.get("actual_end")):
		return
	if frappe.db.exists("Meeting", {"meeting_call_log": doc.name}):
		return

	provider = doc.get("provider")
	if provider == GOOGLE_MEET:
		job = "productivity_next.meeting_sync.google_meet.sync.create_meeting_from_log"
		prefix = "gmeet-meeting"
	elif provider == TEAMS:
		job = "productivity_next.meeting_sync.teams.reprocess.reprocess_meeting_from_log"
		prefix = "ms-teams-reprocess"
	else:
		return
	frappe.enqueue(
		job,
		log_name=doc.name,
		queue="long",
		job_id=f"{prefix}::{doc.name}",
		deduplicate=True,
		enqueue_after_commit=True,
	)

def before_validate(doc, method=None):
	set_meeting_source(doc)
	prevent_synced_time_change(doc)
	set_synced_arranged_by(doc)
	align_party_project_task(doc)

def set_synced_arranged_by(doc):
	"""A synced (Teams / Google Meet) meeting organised by someone outside the company (or by
	a user without an ERP account) has no meeting_arranged_by; productivity_next assigns the Task it creates
	on submit to that user, and Task.assignee is mandatory. Use the first internal
	participant."""
	if not doc.get("meeting_call_log") or doc.get("meeting_arranged_by"):
		return
	for rep in doc.get("meeting_company_representative") or []:
		user = rep.get("emp_user_id") or (rep.employee and frappe.db.get_value("Employee", rep.employee, "user_id"))
		if user and frappe.db.exists("User", user):
			doc.meeting_arranged_by = user
			return

def set_meeting_source(doc):
	# meeting_call_log is always populated by the sync, never by the user. A Meeting linked
	# to a Meeting Call Log takes its provider as meeting_source.
	#
	# Note: this runs in `before_validate` (not `validate`) because the sync saves the
	# Meeting with `flags.ignore_validate = True`, which skips `validate`/`before_save`
	# but not `before_validate`.
	if doc.get("meeting_call_log") and not doc.get("meeting_source"):
		doc.meeting_source = frappe.db.get_value("Meeting Call Log", doc.meeting_call_log, "provider")

def prevent_synced_time_change(doc):
	# The form makes these fields read-only; this also covers API, import and scripts.
	# Runs in before_validate because the sync saves with flags.ignore_validate;
	# the sync itself sets flags.from_meeting_sync.
	if doc.is_new() or doc.flags.from_meeting_sync or not doc.get("meeting_call_log"):
		return
	for fieldname in SYNCED_LOCKED_FIELDS:
		if doc.has_value_changed(fieldname):
			frappe.throw(
				_("{0} of a {1} meeting is taken from the call and cannot be changed.").format(
					_(doc.meta.get_label(fieldname)), doc.get("meeting_source") or _("synced")
				),
				title=_("Synced Meeting"),
			)
