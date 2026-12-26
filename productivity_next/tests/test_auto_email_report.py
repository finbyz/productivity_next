from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from productivity_next.schedule import setup_auto_email_report

REPORT = "Employee Productivity Matrix"


class TestAutoEmailReportRecipients(FrappeTestCase):
    def setUp(self):
        # the job commits; keep the test inside the rolled-back transaction
        commit = patch.object(frappe.db, "commit")
        commit.start()
        self.addCleanup(commit.stop)
        frappe.db.delete("List of User")
        frappe.db.delete("Auto Email Report", {"report": REPORT})

    def test_unticked_and_inactive_users_stay_off(self):
        self.add_user("on@example.com")
        self.add_user("off@example.com", send_productivity_report=0)
        self.add_user("inactive@example.com", status="Inactive")

        for _run in range(2):
            setup_auto_email_report("Daily")
            self.assertEqual(self.get_report().email_to, "on@example.com")

    def test_new_user_is_added(self):
        self.add_user("first@example.com")
        setup_auto_email_report("Daily")
        self.add_user("second@example.com")
        setup_auto_email_report("Daily")
        self.assertEqual(self.get_report().email_to.split(), ["first@example.com", "second@example.com"])

    def test_disabled_report_stays_disabled(self):
        self.add_user("on@example.com")
        setup_auto_email_report("Daily")
        frappe.db.set_value("Auto Email Report", self.get_report().name, "enabled", 0)
        setup_auto_email_report("Daily")
        self.assertEqual(self.get_report().enabled, 0)

    def test_no_recipients_switches_report_off(self):
        self.add_user("on@example.com")
        setup_auto_email_report("Daily")
        frappe.db.set_value("List of User", {"user_id": "on@example.com"}, "send_productivity_report", 0)
        setup_auto_email_report("Daily")
        self.assertEqual(self.get_report().enabled, 0)

    def add_user(self, user_id, **values):
        row = frappe.new_doc("List of User")
        row.update({"user_id": user_id, "idx": frappe.db.count("List of User") + 1, **values})
        row.parent = row.parenttype = "Productify Subscription"
        row.parentfield = "list_of_users"
        row.db_insert()

    def get_report(self):
        return frappe.get_doc("Auto Email Report", {"report": REPORT, "frequency": "Daily"})
