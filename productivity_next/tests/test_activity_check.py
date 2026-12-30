from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

import frappe

from productivity_next import nudges
from productivity_next.activity_check import find_patterns
from productivity_next.software_log import is_blocked, simple_name

START = datetime(2026, 12, 29, 10, 0)


def day(*counts, gap_at=None):
	slots = []
	for i, (keys, clicks, moves) in enumerate(counts):
		shift = timedelta(minutes=30) if gap_at is not None and i >= gap_at else timedelta()
		slots.append(frappe._dict(time=START + timedelta(minutes=5 * i) + shift, keys_=keys, clicks=clicks, moves=moves))
	return slots


class TestPatterns(TestCase):
	def test_normal_work_is_not_flagged(self):
		self.assertEqual(find_patterns(day((300, 40, 900), (120, 90, 2000), (0, 15, 400), (800, 5, 100), (60, 30, 700), (410, 22, 90), (0, 0, 0))), {})
		self.assertEqual(find_patterns([]), {})

	def test_held_key_needs_two_slots(self):
		self.assertEqual(find_patterns(day((9000, 0, 100), (200, 5, 100))), {})
		self.assertIn("fast_keys", find_patterns(day((9000, 0, 100), (200, 5, 100), (8800, 0, 90))))

	def test_clicks_only_must_be_unbroken(self):
		clicks = [(0, n, 500) for n in (30, 90, 50, 200, 25, 140)]
		self.assertIn("clicks_only", find_patterns(day(*clicks)))
		self.assertNotIn("clicks_only", find_patterns(day(*clicks, gap_at=3)))
		self.assertNotIn("clicks_only", find_patterns(day(*clicks[:3], (5, 30, 500), *clicks[3:])))

	def test_keys_only_and_same_count(self):
		self.assertIn("keys_only", find_patterns(day((60, 0, 0), (300, 0, 10), (90, 0, 0))))
		self.assertIn("same_count", find_patterns(day(*[(100 + i % 2, 5, 900) for i in range(6)])))


class TestBlocked(TestCase):
	def test_names(self):
		self.assertEqual(simple_name("One Drive"), simple_name("OneDrive.exe"))
		self.assertTrue(is_blocked(("OP Auto Clicker 3.0", "x.exe"), set()))
		self.assertTrue(is_blocked(("OneDrive", None), {"onedrive"}))
		self.assertFalse(is_blocked(("Google Chrome", "chrome.exe"), {"onedrive"}))


class TestNudges(TestCase):
	def run_nudges(self, state, busy=(), **config):
		config = frappe._dict({"enabled": 1, "only_for": None, "minutes": 30, "no_task": nudges.NO_TASK, **config})
		people = [frappe._dict(name="EMP-1", employee_name="Asha Rao", user_id="a@example.com")]
		store = {}
		class Cache:
			def get_value(self, key, **kw): return store.get(key)
			def set_value(self, key, value, **kw): store[key] = value
		with patch.object(frappe, "cache", return_value=Cache()), patch.object(frappe, "publish_realtime") as send, \
				patch.object(nudges, "_in_meeting", return_value=set(busy)):
			first = nudges.send_nudges(people, {"EMP-1": state}, config)
			second = nudges.send_nudges(people, {"EMP-1": state}, config)
		self.assertEqual(second, {})  # not twice in one interval
		self.assertEqual(send.call_count, len(first))
		return first

	def test_who_gets_one(self):
		no_task = {"status": "no_task", "idle": False}
		self.assertIn("Asha", self.run_nudges(no_task)["a@example.com"])
		self.assertEqual(self.run_nudges({"status": "working", "idle": False}), {})
		self.assertEqual(self.run_nudges({"status": "away", "idle": True}), {})
		self.assertEqual(self.run_nudges(no_task, busy=["EMP-1"]), {})
		self.assertEqual(self.run_nudges(no_task, enabled=0), {})
		self.assertEqual(self.run_nudges(no_task, only_for="b@example.com"), {})

	def test_idle_and_wording(self):
		text = self.run_nudges({"status": "working", "idle": True, "task_subject": "50% {x} done"})["a@example.com"]
		self.assertNotIn("{name}", text)
		for messages in (nudges.NO_TASK, nudges.IDLE):
			for last in messages:
				self.assertNotEqual(nudges.write(messages, last, name="A", task="T")[0], last)
