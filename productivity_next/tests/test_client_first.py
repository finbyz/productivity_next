"""Client meetings keep their time (Mukesh, 28 Dec 2026). Pure functions, no database."""
import unittest
from datetime import datetime

import frappe

from productivity_next.activity_time import APPLICATION, CALL, CLIENT, MEETING, ON_SITE, allocate, client_level


def at(hour, minute=0):
    return datetime(2026, 12, 25, hour, minute)


def minutes(*intervals):
    out = {}
    for start, end, _rank, item in allocate(intervals):
        out[item["name"]] = out.get(item["name"], 0) + (end - start).total_seconds() / 60
    return out


def meeting(name, start, end, level, participants=1):
    return (start, end, MEETING, {"name": name, "client_level": level, "participants": participants, "is_internal": not level})


def call(name, start, end, internal):
    return (start, end, CALL, {"name": name, "is_internal": internal})


class TestClientFirst(unittest.TestCase):
    def test_on_site_keeps_the_whole_time(self):
        self.assertEqual(minutes(
            meeting("site", at(10), at(17), ON_SITE),
            meeting("internal", at(11), at(12), 0, 6),
            meeting("other client on Teams", at(12), at(13), CLIENT, 6),
            call("internal call", at(14), at(14, 10), 1),
            call("client call", at(15), at(15, 10), 0),
            (at(9), at(18), APPLICATION, {"name": "timer"}),
        ), {"timer": 120, "site": 420})

    def test_online_client_meeting_beats_internal_only(self):
        self.assertEqual(minutes(
            meeting("client", at(10), at(11), CLIENT),
            meeting("internal", at(10), at(11, 30), 0, 6),
            call("internal call", at(10, 10), at(10, 20), 1),
            call("client call", at(10, 30), at(10, 40), 0),
        ), {"client": 50, "client call": 10, "internal": 30})

    def test_old_meetings_keep_the_old_split(self):
        self.assertEqual(minutes(
            meeting("client", at(10), at(11), 0),
            meeting("internal", at(10), at(11), 0, 6),
            call("internal call", at(10, 10), at(10, 20), 1),
        ), {"internal": 50, "internal call": 10})

    def test_two_calls_without_a_client_meeting_split_as_before(self):
        self.assertEqual(minutes(
            call("client call", at(10), at(10, 30), 0),
            call("internal call", at(10, 10), at(10, 20), 1),
        ), {"client call": 20, "internal call": 10})

    def test_level(self):
        def level(**values):
            return client_level(frappe._dict({"meeting_from": "2026-12-25 10:00:00", "party_type": "Customer", **values}))

        self.assertEqual(level(custom_manual_reason="In person"), ON_SITE)
        self.assertEqual(level(custom_manual_reason="In person", custom_teams_meeting_log="T"), CLIENT)
        self.assertEqual(level(custom_manual_reason="Client's Zoom or Google Meet"), CLIENT)
        self.assertEqual(level(internal_meeting=1), 0)
        self.assertEqual(level(party_type="Job Applicant"), 0)
        self.assertEqual(level(meeting_from="2026-12-23 10:00:00"), 0)
