# Copyright (c) 2026, FinByz Tech Pvt Ltd and contributors
# For license information, please see license.txt
"""Party, project and task of a Meeting belong together. No database rows are written."""

import unittest
from unittest.mock import patch

import frappe

from productivity_next.meeting_sync import meeting_rules as rules

PROJECTS = {"P-A": "Client A", "P-B": "Client B", "Sales and Marketing": "Own"}
TASKS = {"T-A": "P-A", "T-B": "P-B", "T-S": "Sales and Marketing", "T-NONE": None}
DEFAULT_PROJECT = {"Client A": "P-A", "Client B": "P-B", "Client C": None, "Client D": "P-B"}


def get_value(doctype, name, field, as_dict=False):
	if doctype == "Project":
		return PROJECTS.get(name)
	if doctype == "Customer":
		return "P-B" if name == "Client D" else None
	if doctype == "Task":
		return frappe._dict(project=TASKS[name], subject=name) if name in TASKS else None


class TestMeetingRules(unittest.TestCase):
	def setUp(self):
		for target, value in {
			"customer_of_lead": lambda lead, project=None: "Client A" if lead == "LEAD-A" else None,
			"is_customer_project": lambda project: PROJECTS.get(project) not in (None, "Own"),
			"company_projects": lambda: {"Sales and Marketing"},
			"customer_call_project": lambda customer, on_date=None: DEFAULT_PROJECT.get(customer),
			"project_for_party": lambda party_type, party: "Sales and Marketing",
			"_open_project": lambda name: name,
		}.items():
			self.patch(patch.object(rules, target, value))
		self.patch(patch.object(rules.frappe.db, "get_value", get_value))
		self.patch(patch.object(rules.frappe, "msgprint"))

	def patch(self, patcher):
		patcher.start()
		self.addCleanup(patcher.stop)

	def run_rules(self, person=False, **values):
		doc = frappe._dict(values)
		with patch.object(rules, "saved_by_person", lambda doc: person):
			rules.align_party_project_task(doc)
		return doc

	def test_lead_with_customer_moves_to_customer(self):
		for person in (True, False):
			doc = self.run_rules(person, party_type="Lead", party="LEAD-A", project="Sales and Marketing", task="T-S")
			self.assertEqual((doc.party_type, doc.party, doc.customer), ("Customer", "Client A", "Client A"))
			self.assertEqual((doc.project, doc.task), ("P-A", None))

	def test_lead_without_customer_stays(self):
		doc = self.run_rules(True, party_type="Lead", party="LEAD-X", project="Sales and Marketing", task="T-S")
		self.assertEqual((doc.party_type, doc.party, doc.task), ("Lead", "LEAD-X", "T-S"))

	def test_person_is_stopped_on_another_clients_project_or_task(self):
		for values in (
			{"party_type": "Customer", "party": "Client A", "project": "P-B"},
			{"party_type": "Lead", "party": "LEAD-X", "project": "P-B"},
			{"party_type": "Customer", "party": "Client A", "project": "P-A", "task": "T-B"},
			{"internal_meeting": 1, "project": "P-A", "task": "T-S"},
		):
			with self.assertRaises(frappe.ValidationError):
				self.run_rules(True, **values)

	def test_automatic_meeting_is_corrected(self):
		doc = self.run_rules(party_type="Customer", party="Client A", project="P-B", task="T-B")
		self.assertEqual((doc.project, doc.task), ("P-A", None))
		self.assertIsNone(self.run_rules(internal_meeting=1, project="P-A", task="T-S").task)

	def test_right_or_unknown_values_are_left_alone(self):
		for values in (
			{"party_type": "Customer", "party": "Client A", "project": "P-A", "task": "T-A"},
			{"party_type": "Customer", "party": "Client C", "project": "P-B", "task": "T-B"},  # no project of its own
			{"party_type": "Customer", "party": "Client D", "project": "P-B", "task": "T-B"},  # its Default Calls Project
			{"party_type": "Customer", "party": "Client A", "project": "Sales and Marketing", "task": "T-S"},
			{"party_type": "Job Applicant", "party": "HR-1", "project": "P-A"},
			{"internal_meeting": 1, "project": "P-A", "task": "T-NONE"},
			{"internal_meeting": 1},
		):
			for person in (True, False):
				doc = self.run_rules(person, **values)
				self.assertEqual({k: doc.get(k) for k in values}, values)
