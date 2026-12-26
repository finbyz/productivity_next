"""Which employee a phone number belongs to, without a database."""

from datetime import date
from unittest import TestCase

import frappe
from productivity_next.employee_numbers import (
    employee_for_number,
    is_current_employee_number,
    last_digits,
)


def row(name, status="Active", joined=date(2025, 1, 1), left=None):
    return frappe._dict(name=name, status=status, date_of_joining=joined, relieving_date=left)


HOLDERS = {
    "1234567890": [
        row("OLD", "Left", date(2024, 1, 1), date(2025, 3, 31)),
        row("NEW", joined=date(2025, 4, 1)),
    ],
    "1234567891": [row("GONE", "Left", date(2024, 1, 1), date(2025, 3, 31))],
}


class TestEmployeeNumbers(TestCase):
    def test_any_format(self):
        for number in ("+911234567890", "01234567890", "1234567890", "+91 12345 67890"):
            self.assertEqual(last_digits(number), "1234567890")

    def test_short_and_filler_numbers_match_nobody(self):
        for number in (None, "", "12345", "0000000000", "+910000000000"):
            self.assertIsNone(last_digits(number))
            self.assertIsNone(employee_for_number(number, "2025-05-01", HOLDERS))
            self.assertFalse(is_current_employee_number(number, HOLDERS))

    def test_who_had_the_number_that_day(self):
        self.assertEqual(employee_for_number("+911234567890", "2025-05-01", HOLDERS), "NEW")
        self.assertEqual(employee_for_number("+911234567890", "2025-02-01", HOLDERS), "OLD")
        self.assertIsNone(employee_for_number("+911234567891", "2025-05-01", HOLDERS))
        self.assertIsNone(employee_for_number("+911234567899", "2025-05-01", HOLDERS))

    def test_current_staff(self):
        self.assertTrue(is_current_employee_number("1234567890", HOLDERS))
        self.assertFalse(is_current_employee_number("1234567891", HOLDERS))
