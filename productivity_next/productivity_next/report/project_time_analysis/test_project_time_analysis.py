import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from productivity_next.productivity_next.report.project_time_analysis import (
    project_time_analysis,
)


class TestProjectTimeAnalysisFilters(TestCase):
    def test_normalises_iso_date_range(self):
        filters = project_time_analysis._normalise_date_filters(
            {
                "from_date": "2026-08-03",
                "to_date": "2026-08-04",
            }
        )

        self.assertEqual(filters["from_date"], datetime.date(2026, 8, 3))
        self.assertEqual(filters["to_date"], datetime.date(2026, 8, 4))

    def test_rejects_sql_in_date_filter(self):
        with patch.object(
            project_time_analysis.frappe,
            "throw",
            side_effect=frappe.ValidationError,
        ), self.assertRaises(frappe.ValidationError):
            project_time_analysis._normalise_date_filters(
                {
                    "from_date": "2026-08-03' OR 1=1 --",
                    "to_date": "2026-08-04",
                }
            )

    def test_sql_in_list_escapes_names(self):
        escaped = Mock(side_effect=lambda value: "'" + value.replace("'", "''") + "'")
        fake_frappe = SimpleNamespace(db=SimpleNamespace(escape=escaped))

        with patch.object(project_time_analysis, "frappe", fake_frappe):
            self.assertEqual(
                project_time_analysis._sql_in_list(["O'Brien", "Plain"]),
                "('O''Brien', 'Plain')",
            )
            self.assertEqual(project_time_analysis._sql_in_list([]), "(NULL)")

        self.assertEqual(escaped.call_count, 2)


class TestReportScope(TestCase):
    def scope(self, filters, visible, roles=()):
        with patch.object(project_time_analysis, "visible_employees", return_value=visible), patch.object(
            project_time_analysis.frappe, "get_roles", return_value=["Employee", *roles]
        ), patch.object(project_time_analysis, "check_employee_access") as check:
            return project_time_analysis._report_scope(filters), check

    def test_staff_get_own_and_team(self):
        scope, _check = self.scope({}, {"EMP-2", "EMP-1"})
        self.assertEqual(scope, (["EMP-1", "EMP-2"], False))

    def test_asked_employee_is_checked(self):
        scope, check = self.scope({"show_employee": 1, "employee": ["EMP-9"]}, {"EMP-1"})
        check.assert_called_once_with("EMP-9", enforce=True)
        self.assertEqual(scope, (["EMP-9"], False))

    def test_managers_and_accounts_see_everyone(self):
        self.assertEqual(self.scope({}, None)[0], (None, True))
        for role in ("Accounts Manager", "Accounts User"):
            self.assertEqual(self.scope({}, {"EMP-1"}, [role])[0], (None, True))

    def test_nobody_visible_counts_nobody(self):
        self.assertEqual(project_time_analysis._employees_to_count({}, []), [""])
