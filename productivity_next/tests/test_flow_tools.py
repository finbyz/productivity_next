"""The Productify Flow tools: their schemas, and real reads on the site's data. No model is called."""

from unittest.mock import patch

import frappe
from frappe.flow.lib.agent import sync_tools
from frappe.flow.lib.tool import Tool, ToolContext
from frappe.tests import IntegrationTestCase

from productivity_next.flow_tools import _scope, people

CTX = ToolContext(session_id="test", agent="Test Agent", user="Administrator")
NAMES = {"whoami", "team_activity", "work_time", "task_status", "project_status"}
NO_ROLES_USER = "productify-tools-test@example.com"


def tools() -> dict[str, Tool]:
    return {frappe.get_attr(path).name: frappe.get_attr(path) for path in frappe.get_hooks("flow_tools", app_name="productivity_next")}


def call(name: str, **kwargs):
    return tools()[name](ctx=CTX, **kwargs)


class TestFlowTools(IntegrationTestCase):
    def tearDown(self):
        frappe.set_user("Administrator")

    def test_the_five_tools_are_hooked_with_a_clean_schema(self):
        found = tools()
        self.assertEqual(set(found), NAMES)
        for tool in found.values():
            self.assertNotIn("ctx", tool.parameters["properties"])
            self.assertTrue(tool.description)
        self.assertEqual(
            found["work_time"].parameters["properties"]["group_by"]["enum"],
            ["employee", "date", "project", "task", "application"],
        )
        self.assertEqual(found["whoami"].parameters["properties"], {})

    def test_flow_writes_them_as_flow_tools(self):
        sync_tools()
        for name in NAMES:
            path = frappe.db.get_value("Flow Tool", f"productivity_next/{name}", "import_path")
            self.assertTrue(path and path.startswith("productivity_next.flow_tools."), name)

    def test_each_tool_reads_the_site_for_everyone(self):
        cases = {
            "team_activity": {"employee": "", "period": "last 30 days"},
            "work_time": {"employee": "", "group_by": "project", "period": "last 30 days"},
            "task_status": {"view": "all", "assigned_to": "", "limit": 5},
            "project_status": {"limit": 3},
        }
        for name, kwargs in cases.items():
            result = call(name, **kwargs)
            self.assertNotIn("error", result, name)
        self.assertLessEqual(call("task_status", view="all", assigned_to="", limit=5)["count"], 5)

    def test_work_time_on_a_real_employee_matches_a_direct_sum(self):
        row = frappe.db.sql(
            "select employee, min(date) start, max(date) end, sum(duration) seconds from `tabApplication Usage log` "
            "where employee is not null group by employee order by count(*) desc limit 1",
            as_dict=True,
        )
        if not row:
            self.skipTest("no Application Usage log on this site")
        row = row[0]
        result = call("work_time", employee=row.employee, group_by="employee", from_date=str(row.start), to_date=str(row.end))
        self.assertEqual(result["tracked_hours"], _scope.hours(row.seconds))

    def test_me_without_an_employee_says_so(self):
        with patch.object(_scope, "my_employee", return_value=None), patch.object(people, "my_employee", return_value=None):
            self.assertIsNone(call("whoami")["employee"])
            self.assertIn("no active Employee", call("work_time")["error"])
            self.assertIn("no active Employee", call("team_activity")["error"])

    def test_whoami_for_a_real_employee(self):
        employee = frappe.db.get_value("Application Usage log", {"employee": ["is", "set"]}, "employee")
        if not employee:
            self.skipTest("no Application Usage log on this site")
        with patch.object(people, "my_employee", return_value=employee):
            result = call("whoami")
        self.assertNotIn("error", result)
        self.assertEqual(result["employee"]["name"], employee)
        self.assertTrue(result["recent_projects"] is not None)

    def test_bad_period_and_missing_permission_come_back_as_errors(self):
        self.assertIn("period must be one of", call("work_time", employee="", period="forever")["error"])
        if not frappe.db.exists("User", NO_ROLES_USER):
            frappe.get_doc({"doctype": "User", "email": NO_ROLES_USER, "first_name": "Tools", "send_welcome_email": 0}).insert()
        frappe.set_user(NO_ROLES_USER)
        result = call("task_status", assigned_to="")
        self.assertTrue(result.get("permission_denied"), result)

    def test_date_range(self):
        self.assertEqual(_scope.date_range(None, "2026-12-10", "2026-12-01"), ("2026-12-01", "2026-12-10"))
        self.assertEqual(_scope.date_range(None, "2026-12-05", None), ("2026-12-05", "2026-12-05"))
        start, end = _scope.date_range("last 7 days", None, None)
        self.assertEqual(frappe.utils.date_diff(end, start), 6)
        self.assertEqual(_scope.hours(5400), 1.5)
