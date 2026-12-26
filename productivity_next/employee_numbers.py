"""Which employee a phone number belongs to.

Matched on the Employee record itself (personal and company mobile, last 10 digits), so it
works without a Contact and wins over a Lead or Customer holding the same number."""

import re

import frappe
from frappe.utils import getdate

PHONE_FIELDS = ("cell_number", "custom_company_mobile")

# Calls linked to these are calls between colleagues ("Company" is the older way).
INTERNAL_LINKS = ("Company", "Employee")


def last_digits(number):
    """Last 10 digits, or None when the number is too short or a filler like 0000000000."""
    digits = re.sub(r"\D", "", str(number or ""))[-10:]
    return digits if len(digits) == 10 and len(set(digits)) > 1 else None


def number_holders():
    """{last 10 digits: [employee rows]} for every employee, past ones included."""
    meta = frappe.get_meta("Employee")
    phone_fields = [field for field in PHONE_FIELDS if meta.has_field(field)]
    holders = {}
    for row in frappe.get_all(
        "Employee",
        fields=["name", "status", "date_of_joining", "relieving_date", *phone_fields],
        order_by="date_of_joining desc",
    ):
        for digits in {last_digits(row.get(field)) for field in phone_fields} - {None}:
            holders.setdefault(digits, []).append(row)
    return holders


def employee_for_number(number, on_date, holders=None):
    """The employee who had this number on that date: a number can belong to a candidate or a
    customer before someone joins, and pass to somebody else after they leave."""
    digits = last_digits(number)
    if not digits:
        return None
    on_date = getdate(on_date)
    rows = (number_holders() if holders is None else holders).get(digits, [])
    for row in sorted(rows, key=lambda row: row.status == "Left"):
        if row.date_of_joining and on_date < getdate(row.date_of_joining):
            continue
        if row.status == "Left" and (not row.relieving_date or on_date > getdate(row.relieving_date)):
            continue
        return row.name
    return None


def is_current_employee_number(number, holders=None):
    rows = (number_holders() if holders is None else holders).get(last_digits(number), [])
    return any(row.status != "Left" for row in rows)
