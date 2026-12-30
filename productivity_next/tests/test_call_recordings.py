"""Call recordings: app flags, clean-up, one alert per call, applicants by both numbers. No database."""
import unittest
from unittest.mock import MagicMock, patch

import frappe

from productivity_next import call_link, call_recordings
from productivity_next.productivity_next.doctype.employee_fincall import employee_fincall


class TestFlags(unittest.TestCase):
	def test_only_a_ticked_user_must_record(self):
		self.assertEqual(call_recordings.recording_flags(1), {"call_recording": 1, "fincall_recording_optional": 0})
		for off in (0, None):
			self.assertEqual(
				call_recordings.recording_flags(off), {"call_recording": 0, "fincall_recording_optional": 1}
			)


class TestCleanUp(unittest.TestCase):
	def run_with(self, setting, delete=None):
		db = MagicMock()
		db.get_single_value.return_value = setting
		db.get_value.return_value = "/private/files/call-2026-01-01.mp3"
		rows = [
			frappe._dict(name="F1", file_url="/private/files/call-2026-01-01.mp3", attached_to_name="EC-1"),
			frappe._dict(name="F2", file_url="/private/files/call-2026-01-02.mp3", attached_to_name="EC-2"),
		]
		with (
			patch.object(frappe.local, "db", db, create=True),
			patch.object(call_recordings, "old_recordings", return_value=rows) as old,
			patch.object(frappe, "delete_doc", side_effect=delete),
			patch.object(frappe, "log_error") as log,
		):
			return call_recordings.delete_old_recordings(), old.call_args.args[0], db, log

	def test_days(self):
		for setting, days in (("45", 45), (None, 30), ("", 30), ("0", 30), ("-5", 30)):
			self.assertEqual(self.run_with(setting)[1], days)

	def test_field_is_emptied_only_when_it_holds_the_deleted_file(self):
		deleted, _, db, _ = self.run_with("30")
		self.assertEqual(deleted, 2)
		self.assertEqual([c.args[1] for c in db.set_value.call_args_list], ["EC-1"])

	def test_one_failure_does_not_stop_the_rest(self):
		deleted, _, db, log = self.run_with("30", delete=[Exception("locked"), None])
		self.assertEqual(deleted, 1)
		db.rollback.assert_called_once()
		log.assert_called_once()


class TestAlert(unittest.TestCase):
	def alerts(self, is_new):
		doc = MagicMock(contact=None, link_to=None, customer_no="+911234567890")
		doc.is_new.return_value = is_new
		with (
			patch.object(employee_fincall, "number_holders", return_value={}),
			patch.object(employee_fincall, "is_current_employee_number", return_value=False),
		):
			employee_fincall.EmployeeFincall.validate(doc)
		return doc.create_notification_log.call_count

	def test_alert_only_when_the_call_is_created(self):
		self.assertEqual((self.alerts(True), self.alerts(False)), (1, 0))


class TestApplicant(unittest.TestCase):
	def find(self, number, columns=("mobile_number", "phone_number")):
		db = MagicMock()
		db.has_column.side_effect = lambda doctype, field: field in columns
		db.sql.return_value = [("HR-APP-1",)]
		with patch.object(frappe.local, "db", db, create=True):
			return call_link.job_applicant_for_number(number), db

	def test_both_numbers_on_the_last_ten_digits(self):
		name, db = self.find("+91 12345-67890")
		self.assertEqual(name, "HR-APP-1")
		query, values = db.sql.call_args.args
		self.assertIn("mobile_number", query)
		self.assertIn("phone_number", query)
		self.assertEqual(values, {"digits": "1234567890"})

	def test_short_numbers_and_missing_columns_are_not_searched(self):
		for args in (("121",), ("+911234567890", ())):
			name, db = self.find(*args)
			self.assertIsNone(name)
			db.sql.assert_not_called()
