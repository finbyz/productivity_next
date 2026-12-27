import ast
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from productivity_next import access

APP = Path(access.__file__).parent
# Whitelisted methods that do not start with staff_only(), and why
PUBLIC = {
	("api.py", "login"),  # sign-in step, refuses client logins after the password check
	("api.py", "login_with_challenge"),  # same
	("api.py", "get_allowed_modules"),  # mobile app start-up, no sign-in yet; three on/off flags only
	("meeting_sync/teams/webhook.py", "callrecords"),  # Microsoft Graph, checks its own secret
	("meeting_sync/teams/webhook.py", "transcripts"),
	("meeting_sync/teams/webhook.py", "lifecycle"),
}
# Client portal (finbyz.tech/user-activity): own project only, never open to guests
PORTAL = {("api.py", "get_projects"), ("api.py", "get_time_utilization_daily"), ("api.py", "get_task_list")}


class FakeDB:
	def __init__(self, user_type=None):
		self.user_type = user_type

	def exists(self, doctype, name):
		return name if (doctype, name) in {("Employee", "EMP-1"), ("Employee", "EMP-2"), ("Project", "P-1")} else None

	def get_value(self, doctype, name, field, **kwargs):
		return self.user_type if doctype == "User" else None


def session(user, user_type, request=True, visible=None):
	fake = MagicMock(wraps=None)
	fake.session = SimpleNamespace(user=user)
	fake.db = FakeDB(user_type)
	fake.request = SimpleNamespace(path="/api/method/x.y") if request else None
	fake.conf = {}
	fake.PermissionError, fake.ValidationError = frappe.PermissionError, frappe.ValidationError

	def throw(message, exc=frappe.ValidationError, **kwargs):
		raise exc(message)

	fake.throw = throw
	return patch.multiple(access, frappe=fake, _=lambda text: text, visible_employees=lambda user=None: visible)


class TestStaffOnly(TestCase):
	def test_guest_and_client_are_refused(self):
		for user, kind in (("Guest", "Website User"), ("client@example.com", "Website User"), ("gone@example.com", None)):
			with session(user, kind), self.assertRaises(frappe.PermissionError):
				access.staff_only()

	def test_staff_and_background_jobs_pass(self):
		with session("staff@example.com", "System User"):
			access.staff_only()
		with session("Administrator", None):
			access.staff_only()
		with session("Guest", "Website User", request=False):
			access.staff_only()


class TestEmployeeAccess(TestCase):
	def test_client_is_refused_even_without_enforce(self):
		with session("client@example.com", "Website User", visible=set()), self.assertRaises(frappe.PermissionError):
			access.check_employee_access("EMP-1")

	def test_guest_only_where_allowed(self):
		with session("Guest", "Website User", visible=set()):
			self.assertFalse(access.check_employee_access("EMP-1", guest_ok=True))
			with self.assertRaises(frappe.PermissionError):
				access.check_employee_access("EMP-1")

	def test_staff_stay_in_observe_mode(self):
		with session("staff@example.com", "System User", visible={"EMP-1"}):
			self.assertTrue(access.check_employee_access("EMP-1"))
			self.assertFalse(access.check_employee_access("EMP-2"))  # logged, not refused
			with self.assertRaises(frappe.PermissionError):
				access.check_employee_access("EMP-2", enforce=True)


class TestEmployeeLogs(TestCase):
	def test_list_condition(self):
		with session("staff@example.com", "System User", visible={"EMP-1"}):
			access.frappe.db.escape = lambda value: f"'{value}'"
			self.assertEqual(
				access.log_query_conditions(doctype="Employee Idle Time"),
				"`tabEmployee Idle Time`.`employee` in ('EMP-1')",
			)
			self.assertEqual(access.log_query_conditions(doctype="Task"), "")
		with session("boss@example.com", "System User", visible=None):
			self.assertEqual(access.log_query_conditions(doctype="Employee Idle Time"), "")
		with session("client@example.com", "Website User", visible=set()):
			self.assertEqual(access.log_query_conditions(doctype="Screen Screenshot Log"), "")

	def test_record(self):
		new = MagicMock(is_new=lambda: True)
		with session("staff@example.com", "System User", visible={"EMP-1"}):
			new.get = {"employee": "EMP-1"}.get
			self.assertTrue(access.log_has_permission(new))
			new.get = {"employee": "EMP-2"}.get
			self.assertFalse(access.log_has_permission(new))

	def test_calls_follow_the_lead_for_reading_only(self):
		from unittest.mock import patch

		new = MagicMock(is_new=lambda: True, doctype="Employee Fincall")
		new.get = {"employee": "EMP-2", "link_to": "Lead", "link_name": "LEAD-1"}.get
		with session("staff@example.com", "System User", visible={"EMP-1"}):
			with patch.object(access, "can_read_lead", return_value=True):
				self.assertTrue(access.log_has_permission(new, "read"))
				self.assertFalse(access.log_has_permission(new, "write"))
				new.doctype = "Employee Idle Time"
				self.assertFalse(access.log_has_permission(new, "read"))
			new.doctype = "Employee Fincall"
			with patch.object(access, "can_read_lead", return_value=False):
				self.assertFalse(access.log_has_permission(new, "read"))

	def test_every_log_is_hooked(self):
		from productivity_next import hooks

		for doctype in access.EMPLOYEE_LOGS:
			self.assertEqual(hooks.permission_query_conditions[doctype], "productivity_next.access.log_query_conditions")
			self.assertEqual(hooks.has_permission[doctype], "productivity_next.access.log_has_permission")

	def test_report_condition(self):
		with session("staff@example.com", "System User", visible={"EMP-1"}):
			values = {}
			self.assertEqual(access.employee_condition("employee", None, values), "employee in %(visible_employees)s")
			self.assertEqual(values, {"visible_employees": ("EMP-1",)})
			with self.assertRaises(frappe.PermissionError):
				access.employee_condition("employee", "EMP-2", {})


class TestSqlArgs(TestCase):
	def check(self, **values):
		with session("staff@example.com", "System User"):
			access.validate_sql_args(**values)

	def test_plain_values_pass(self):
		self.check(employee="EMP-1", user=None, project="P-1", start_date="2026-12-01", end_date=date(2026, 12, 2))
		self.check(start_date="2026-12-01 10:00:00", end_date="2026-12-01T10:00:00.000Z", date=datetime(2026, 12, 1))
		self.check(hour="9", customer_no="+91 12345 67890", employee_mobile=9112345678, url_data="example.com")

	def test_lists_objects_and_sql_text_are_refused(self):
		for name in ("employee", "user", "project", "start_date", "call_datetime", "hour", "customer_no", "url_data", "other"):
			for value in (["like", "%"], {"name": "EMP-1"}, "x' y", ("a",)):
				with self.subTest(name=name, value=value), self.assertRaises(frappe.ValidationError):
					self.check(**{name: value})
		for value in ("2026-12-01\\", "2026-12-01 x", "yesterday"):
			with self.subTest(value=value), self.assertRaises(frappe.ValidationError):
				self.check(start_date=value)


class TestEveryMethodIsGuarded(TestCase):
	def test_whitelisted_methods_start_with_staff_only(self):
		open_methods, guest_methods = set(), set()
		for path in APP.rglob("*.py"):
			source = path.read_text()
			if "frappe.whitelist" not in source:
				continue
			for node in ast.walk(ast.parse(source)):
				if not isinstance(node, ast.FunctionDef):
					continue
				decorators = [ast.unparse(d) for d in node.decorator_list if "frappe.whitelist" in ast.unparse(d)]
				if not decorators:
					continue
				key = (path.relative_to(APP).as_posix(), node.name)
				if "allow_guest=True" in decorators[0]:
					guest_methods.add(key)
				if not any(ast.unparse(line) == "staff_only()" for line in node.body[:3]):
					open_methods.add(key)
		self.assertEqual(open_methods, PUBLIC | PORTAL)
		self.assertEqual(guest_methods, PUBLIC)
