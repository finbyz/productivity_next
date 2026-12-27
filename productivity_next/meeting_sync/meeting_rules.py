# Copyright (c) 2026, FinByz Tech Pvt Ltd and contributors
# For license information, please see license.txt
"""One client per Meeting: party, project and task belong together (Mukesh, 27 Dec 2026).

1. A Lead that already has a Customer: the Meeting is saved against the Customer.
2. The project is not another client's project.
3. The task is a task of the Meeting's project.

A person gets a message and corrects it. A meeting saved by the Teams or Google sync, or by
auto-submit, has nobody to read a message, so the wrong value is replaced instead: these rules
never stop an automatic meeting. They read data only, no permission is checked here.
"""

import frappe
from frappe import _

from productivity_next.meeting_sync.autofill import (
	_open_project,
	company_projects,
	customer_call_project,
	is_customer_project,
	project_for_party,
	settings,
)


def align_party_project_task(doc):
	moved = use_customer_of_lead(doc)
	moved = check_project(doc) or moved
	check_task(doc, moved)


def saved_by_person(doc):
	return bool(
		getattr(frappe.local, "request", None)
		and frappe.session.user not in ("Administrator", "Guest")
		and not (doc.flags.ignore_validate or doc.flags.from_teams_sync or doc.flags.from_meeting_sync)
	)


def customer_of_lead(lead, project=None):
	"""The Customer made from this Lead: linked on the Customer (From Lead), else the Customer with
	the Lead's company name, because that link is sometimes filled only weeks later."""
	rows = frappe.get_all(
		"Customer", filters={"lead_name": lead}, fields=["name", "customer_name"], order_by="creation"
	)
	company = (frappe.db.get_value("Lead", lead, "company_name") or "").strip().lower()
	if not rows and company:
		rows = frappe.db.sql(
			"""select name, customer_name from `tabCustomer`
			where lower(trim(customer_name)) = %s and disabled = 0 order by creation""",
			company, as_dict=True,
		)
	rows = [row for row in rows if row.name != settings().get("own_customer")]
	if len(rows) > 1:
		# one Lead, several billing companies
		owner = project and frappe.db.get_value("Project", project, "customer")
		rows.sort(key=lambda row: (row.name != owner, (row.customer_name or "").strip().lower() != company))
	return rows[0].name if rows else None


def use_customer_of_lead(doc):
	"""Returns True when the project changed with it."""
	if doc.get("party_type") != "Lead" or not doc.get("party"):
		return False
	lead, customer = doc.party, customer_of_lead(doc.party, doc.get("project"))
	if not customer:
		return False
	doc.party_type, doc.party, doc.customer = "Customer", customer, customer
	if saved_by_person(doc):
		frappe.msgprint(
			_("Lead {0} is already the customer {1}, so this meeting is saved against the customer.").format(
				lead, frappe.bold(frappe.utils.escape_html(customer))
			),
			alert=True,
		)
	if doc.get("project") and doc.project not in company_projects():
		return False
	project = _open_project(customer_call_project(customer, doc.get("meeting_from")))
	if not project or project == doc.get("project"):
		return False
	doc.project = project
	return True


def check_project(doc):
	"""Returns True when the project was replaced."""
	party_type, party, project = doc.get("party_type"), doc.get("party"), doc.get("project")
	if party_type not in ("Customer", "Lead") or not party or not is_customer_project(project):
		return False
	owner = frappe.db.get_value("Project", project, "customer")
	if party_type == "Customer":
		if party == owner or frappe.db.get_value("Customer", party, "default_calls_project") == project:
			return False
		right = _open_project(customer_call_project(party, doc.get("meeting_from")))
		if not right:
			# a client without a project of its own, billed under another company
			return False
	else:
		right = project_for_party("Lead", party)
	if not saved_by_person(doc):
		if not right or right == project:
			return False
		doc.project = right
		return True
	frappe.throw(
		_("Project {0} belongs to {1}, but this meeting is with {2}. Please choose a project of {2}, or change the party.").format(
			*(frappe.bold(frappe.utils.escape_html(value)) for value in (project, owner, party))
		),
		title=_("Meeting and project do not match"),
	)


def check_task(doc, project_moved=False):
	if not doc.get("task") or not doc.get("project"):
		return
	task = frappe.db.get_value("Task", doc.task, ["project", "subject"], as_dict=True)
	if not task or not task.project or task.project == doc.project:
		return
	if project_moved or not saved_by_person(doc):
		doc.task = None  # a task of the right project is made on submit
		return
	frappe.throw(
		_("Task {0} ({1}) belongs to project {2}, but this meeting is on {3}. Please choose a task of {3}, or leave the task empty.").format(
			doc.task, *(frappe.bold(frappe.utils.escape_html(value or "")) for value in (task.subject, task.project, doc.project))
		),
		title=_("Meeting and task do not match"),
	)
