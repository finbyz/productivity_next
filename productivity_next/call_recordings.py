"""Call recordings sent by FinCall: who is recorded, and how long the files are kept.

FinCall attaches the file to the Employee Fincall as call-<date>-<time>.<ext> and puts its address in the field
Call Recording. Recordings sent before that field existed are attachments only, so they are found by name."""

from datetime import timedelta

import frappe
from frappe.utils import cint, now_datetime

DEFAULT_DAYS = 30
MAX_SECONDS = 20 * 60  # the long queue stops a job after 25 minutes


def recording_flags(allowed):
	"""For the app. FinCall 1.5.0 reads only fincall_recording_optional: 1 = may sign in without a recording."""
	allowed = cint(allowed)
	return {"call_recording": allowed, "fincall_recording_optional": 1 - allowed}


def delete_call_recordings():
	"""Daily 01:00: run the clean-up as a long job."""
	frappe.enqueue(
		"productivity_next.call_recordings.delete_old_recordings",
		queue="long",
		job_id="delete_old_call_recordings",
		deduplicate=True,
	)


def old_recordings(days):
	return frappe.db.sql(
		"""select name, file_url, attached_to_name from tabFile
		where attached_to_doctype = 'Employee Fincall' and creation < %s
			and (attached_to_field = 'call_recording' or file_name like 'call-20%%')
		order by creation""",
		now_datetime() - timedelta(days=days),
		as_dict=True,
	)


def delete_old_recordings(max_seconds=MAX_SECONDS):
	"""Delete recordings older than the configured days, the call itself stays. Each file is committed on its own."""
	import time

	days = cint(frappe.db.get_single_value("Productify Configuration", "keep_call_recordings_for_days"))
	deadline = time.monotonic() + max_seconds
	deleted, failed = 0, []
	for row in old_recordings(days if days > 0 else DEFAULT_DAYS):
		if time.monotonic() > deadline:
			break
		try:
			frappe.delete_doc("File", row.name, ignore_permissions=True, delete_permanently=True)
			if frappe.db.get_value("Employee Fincall", row.attached_to_name, "call_recording") == row.file_url:
				frappe.db.set_value(
					"Employee Fincall", row.attached_to_name, "call_recording", None, update_modified=False
				)
			frappe.db.commit()
			deleted += 1
		except Exception:
			frappe.db.rollback()
			failed.append(row.name)
	if failed:
		frappe.log_error(
			title=f"Call recording clean-up: {len(failed)} files skipped, {deleted} deleted",
			message="These files could not be deleted this run and will be retried:\n" + "\n".join(failed[:200]),
		)
	return deleted
