# Copyright (c) 2027, Finbyz tech Pvt Ltd and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from productivity_next.productivity_next.doctype.meeting.meeting import makes_task


class TestMeetingTaskHook(IntegrationTestCase):
	def check(self, *answers):
		methods = {f"app.method_{i}": (lambda meeting, answer=answer: answer) for i, answer in enumerate(answers)}
		with (
			patch.object(frappe, "get_hooks", return_value=list(methods)),
			patch.object(frappe, "get_attr", side_effect=methods.get),
		):
			return makes_task(frappe._dict())

	def test_without_a_hook_a_meeting_makes_its_task(self):
		self.assertTrue(self.check())

	def test_one_app_can_switch_it_off(self):
		self.assertTrue(self.check(True))
		self.assertFalse(self.check(True, False))
