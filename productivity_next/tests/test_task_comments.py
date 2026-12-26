"""Rules of "Pending on ..." without a database."""

from datetime import date
from unittest import TestCase
from unittest.mock import patch

import frappe
from productivity_next.task_enhancement import task_comments


class TestTaskWaiting(TestCase):
    def waiting(self, follow_up=None, waiting_on="Client"):
        with patch.object(task_comments, "nowdate", return_value="2026-12-26"):
            return task_comments.is_waiting(frappe._dict(waiting_on=waiting_on, waiting_follow_up=follow_up))

    def test_not_chased_before_follow_up(self):
        self.assertTrue(self.waiting())
        self.assertTrue(self.waiting(date(2026, 12, 27)))

    def test_chased_from_follow_up_or_when_not_waiting(self):
        self.assertFalse(self.waiting(date(2026, 12, 26)))
        self.assertFalse(self.waiting(waiting_on=None))

    def test_finished_task_waits_on_nobody(self):
        class Doc(frappe._dict):
            def set(self, key, value):
                self[key] = value

        done = Doc(status="Completed", waiting_on="Client", waiting_reason="x")
        task_comments.clear_waiting_fields(done)
        self.assertIsNone(done["waiting_on"])
        self.assertIsNone(done["waiting_reason"])

        still_open = Doc(status="Working", waiting_on="Client")
        task_comments.clear_waiting_fields(still_open)
        self.assertEqual(still_open["waiting_on"], "Client")

    def test_text_is_required_and_limited(self):
        self.assertEqual(task_comments._text("  a ", "m"), "a")
        with patch.object(frappe, "throw", side_effect=ValueError):
            for bad in ("", "  ", "x" * (task_comments.MAX_LENGTH + 1)):
                self.assertRaises(ValueError, task_comments._text, bad, "m")
