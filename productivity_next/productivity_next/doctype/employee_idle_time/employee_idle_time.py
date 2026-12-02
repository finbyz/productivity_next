# Copyright (c) 2024, Finbyz Tech Pvt Ltd and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import getdate, time_diff_in_seconds


class EmployeeIdleTime(Document):
	def validate(self):
		# The day it started (older desktop builds sent the UTC date; see Application Usage log).
		if self.from_time:
			self.date = getdate(self.from_time)
		self.duration = time_diff_in_seconds(self.to_time, self.from_time)

def on_doctype_update():
	frappe.db.add_unique("Employee Idle Time", ["employee", "from_time", "to_time"])
	frappe.db.add_index("Employee Idle Time",["date","employee"])	