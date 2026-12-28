"""Customer or Lead first when a call is linked (Productify Subscription > Link Calls First To). No database."""
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from productivity_next import api, schedule
from productivity_next.call_link import get_party_priority, pick_party_link

CALL_TIME = datetime(2026, 12, 28, 10, 0)


def links(*doctypes):
    return [SimpleNamespace(link_doctype=doctype, link_name=f"{doctype}-{i}") for i, doctype in enumerate(doctypes)]


def fake_db(setting):
    db = MagicMock()
    db.get_single_value.return_value = setting
    db.escape.side_effect = lambda value: f"'{value}'"
    db.get_value.return_value = frappe._dict(name="EMP-1", employee_name="Test")
    db.sql.return_value = []
    return db


def contact_query(db):
    return next(call.args[0] for call in db.sql.call_args_list if "`tabContact Phone`" in call.args[0])


class TestCallLink(unittest.TestCase):
    def pick(self, setting, *doctypes):
        with patch("frappe.db", fake_db(setting)):
            return pick_party_link(links(*doctypes))[0]

    def test_customer_first_unless_lead_is_set(self):
        for setting in ("Customer", "", None, "Supplier"):
            with patch("frappe.db", fake_db(setting)):
                self.assertEqual(get_party_priority(), ["Customer", "Lead"])
            self.assertEqual(self.pick(setting, "Lead", "Customer"), "Customer")
        self.assertEqual(self.pick("Lead", "Customer", "Lead"), "Lead")

    def test_falls_back_when_the_first_party_is_missing(self):
        self.assertEqual(self.pick("Lead", "Supplier", "Customer"), "Customer")
        self.assertEqual(self.pick("Customer", "Supplier", "Lead"), "Lead")
        self.assertEqual(self.pick("Lead", "Supplier", "Employee"), "Supplier")
        self.assertIsNone(self.pick("Lead"))

    def assert_order(self, query, first, second):
        self.assertNotIn("{", query)  # the order was really put in the query
        ranks = ["'Employee' THEN 1", f"'{first}' THEN 2", f"'{second}' THEN 3", "ELSE 4"]
        positions = [query.index(rank) for rank in ranks]
        self.assertEqual(positions, sorted(positions))

    def test_fincall_log_sync_uses_the_setting(self):
        for setting, order in (("Customer", ("Customer", "Lead")), ("Lead", ("Lead", "Customer"))):
            log = MagicMock(employee="EMP-1", customer_no="+919999999999", call_datetime=CALL_TIME)
            with patch("frappe.db", fake_db(setting)) as db, patch("frappe.new_doc"):
                schedule.create_employee_log(log)
                self.assert_order(contact_query(db), *order)

    def test_create_fincall_uses_the_setting(self):
        for setting, order in (("Customer", ("Customer", "Lead")), ("Lead", ("Lead", "Customer"))):
            with patch("frappe.db", fake_db(setting)) as db, patch("frappe.new_doc"), \
                    patch.object(api, "staff_only"), patch.object(api, "check_employee_access"):
                api.create_fincall("EMP-1", "+918888888888", "+919999999999", str(CALL_TIME), "Incoming", 60)
                self.assert_order(contact_query(db), *order)
