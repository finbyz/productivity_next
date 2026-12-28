# Copyright (c) 2026, FinByz Tech Pvt Ltd and contributors
# For license information, please see license.txt
"""Which overlapping meetings are the same meeting entered twice. No database rows are written."""

import unittest
from unittest.mock import patch

from productivity_next.productivity_next.doctype.meeting import meeting


class TestMeetingOverlap(unittest.TestCase):
	def same(self, *times):
		return meeting.is_same_time(*(f"2026-12-28 {t}:00" for t in times))

	def test_same_meeting_entered_twice(self):
		self.assertTrue(self.same("10:00", "10:30", "10:00", "10:30"))
		self.assertTrue(self.same("10:00", "10:30", "10:02", "10:31"))

	def test_overlaps_that_are_two_meetings(self):
		self.assertFalse(self.same("10:00", "10:30", "10:25", "11:00"))
		self.assertFalse(self.same("10:00", "18:00", "12:00", "12:15"))

	def test_off_unless_an_app_turns_it_on(self):
		for hooks, allowed in (([], False), ([0], False), ([1], True)):
			with patch.object(meeting.frappe, "get_hooks", return_value=hooks):
				self.assertEqual(meeting.overlap_allowed(), allowed)
