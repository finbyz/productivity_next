"""Which party a call is linked to when the caller's Contact has both a Customer and a Lead.

Set in Productify Subscription > Link Calls First To. Empty means Customer, the order used before the setting.
Employee always comes first (a call with a colleague), and any other party comes after Customer and Lead.
"""

import frappe

PARTIES = ("Customer", "Lead")


def get_party_priority() -> list[str]:
	"""Customer and Lead in the order set in Productify Subscription."""
	first = frappe.db.get_single_value("Productify Subscription", "link_calls_first_to") or "Customer"
	if first not in PARTIES:
		first = "Customer"
	return [first] + [party for party in PARTIES if party != first]


def party_order_sql(column: str = "dl.link_doctype") -> str:
	"""ORDER BY expression that sorts a Contact's links: Employee, the two parties as set, then the rest."""
	first, second = (frappe.db.escape(party) for party in get_party_priority())
	return f"""CASE {column}
		WHEN 'Employee' THEN 1
		WHEN {first} THEN 2
		WHEN {second} THEN 3
		ELSE 4
	END"""


def pick_party_link(links):
	"""The link a Contact's calls go to: the first party in the set order, else the Contact's first link."""
	for party in get_party_priority():
		for link in links:
			if link.link_doctype == party:
				return link.link_doctype, link.link_name
	if links:
		return links[0].link_doctype, links[0].link_name
	return None, None
