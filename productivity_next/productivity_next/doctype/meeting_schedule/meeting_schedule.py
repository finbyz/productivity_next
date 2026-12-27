# -*- coding: utf-8 -*-
# Copyright (c) 2017, FinByz Tech Pvt. Ltd. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals

import datetime
import json
import os
import re
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import COMMASPACE, formatdate

import frappe
from frappe import _, db, msgprint
from frappe.contacts.doctype.address.address import get_default_address, render_address
from frappe.contacts.doctype.contact.contact import get_contact_details, get_default_contact
from frappe.core.doctype.communication.email import make
from frappe.email.smtp import SMTPServer
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe.utils import get_datetime
from frappe.utils.user import get_user_fullname
from productivity_next.access import staff_only


class MeetingSchedule(Document):
	@frappe.whitelist()
	def send_invitation(self):	
		staff_only()
		self.check_permission("write")
		if not self.email_id:
			msgprint(_("Please enter email id"))
			return

		CRLF = "\r\n"
		default_sender_name, default_sender =frappe.db.get_value('Email Account',{'default_outgoing':1},['name','email_id'])
		if not default_sender:
			frappe.throw("Please Setup Default Outgoing Email Account.")
		organizer = "ORGANIZER;CN=" +default_sender+":mailto:"+default_sender
		dtstamp = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
		dtstart = get_datetime(self.scheduled_from).strftime("%Y%m%dT%H%M%S")
		dtend = get_datetime(self.scheduled_to).strftime("%Y%m%dT%H%M%S")
		attendees=[]
		if self.cc_to:
			cc = self.cc_to.replace(' ','')
			attendees = cc.split(',')
		attendees.append(self.email_id)
		subject = "Scheduled Meeting on %s " % get_datetime(self.scheduled_from).strftime("%A %d-%b-%Y")
		cleanr = re.compile('<.*?>')
		attendee = ""
		for att in attendees:
			attendee += "ATTENDEE;CUTYPE=INDIVIDUAL;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE"+CRLF+" ;CN="+att+";X-NUM-GUESTS=0:mailto:"+att+CRLF
		ical = "BEGIN:VCALENDAR"+CRLF+"""PRODID:-//Google Inc//Google Calendar 70.9054//EN"""+CRLF+"VERSION:2.0"+CRLF+"CALSCALE:GREGORIAN"+CRLF
		ical+="METHOD:REQUEST"+CRLF+"BEGIN:VEVENT"+CRLF+"DTSTART:"+dtstart+CRLF+"DTEND:"+dtend+CRLF+"DTSTAMP:"+dtstamp+CRLF+organizer+CRLF
		ical+= "UID:FIXMEUID"+dtstamp+CRLF
		ical+= attendee+"CREATED:"+dtstamp+CRLF
		# if self.invitation_message:
		# 	ical+= "DESCRIPTION:"+re.sub(cleanr, '', self.invitation_message) +CRLF
		ical+="LAST-MODIFIED:"+dtstamp+CRLF+"LOCATION:"+CRLF+"SEQUENCE:0"+CRLF+"STATUS:CONFIRMED"+CRLF
		ical+= "SUMMARY:"+subject+CRLF
		ical+="TRANSP:OPAQUE"+CRLF+"END:VEVENT"+CRLF+"END:VCALENDAR"+CRLF

		msg = MIMEMultipart('alternative')
		msg['Reply-To']=self.email_id
		msg['Date'] = formatdate(localtime=True)
		msg['Subject'] = subject
		msg['From'] = self.email_id
		msg['To'] = ",".join(attendees)
		msg.add_header('Content-class', 'urn:content-classes:calendarmessage')

		email_body = ""
		# part_email = MIMEText(ical,'calendar;method=REQUEST')
		if self.invitation_message:
			email_body = MIMEText(self.invitation_message, 'html')

		msg.attach(email_body)
		msgAlternative = MIMEMultipart('alternative')

		# ical_atch = MIMEBase('text/calendar',' ;name="%s"'%"invite.ics")
		ical_atch = MIMEBase('text', 'calendar', **{'method' : 'REQUEST', 'name' : 'invite.ics'})
		ical_atch.set_payload(ical)
		encoders.encode_base64(ical_atch)
		ical_atch.add_header('Content-class', 'urn:content-classes:calendarmessage')
		ical_atch.add_header('Content-Disposition', 'attachment; filename="%s"'%("invite.ics"))

		# msgAlternative.attach(part_email)
		msgAlternative.attach(ical_atch)
		msg.attach(msgAlternative)


		smtpserver = SMTPServer()
		smtpserver.setup_email_account(self.doctype, sender=self.email_id)
		smtpserver.sess.sendmail(default_sender, attendees, msg.as_string())
		# frappe.sendmail(recipients=self.email_id, subject=subject, cc=self.cc_to,
		# message=msg,reference_doctype=self.doctype,reference_name=self.name,now=True)
		# r = make(recipients=self.email_id,
		# 	subject=subject, 
		# 	cc = self.cc_to,
		# 	content=msg.as_string(),
		# 	sender=frappe.session.user,
		# 	doctype=self.doctype, 
		# 	name=self.name,
		# 	send_email=True)
		
		msgprint(_("Mail sent successfully"))

		doc = frappe.new_doc("Communication")
		doc.subject = subject
		doc.communication_medium = "Email"
		doc.sender = default_sender
		doc.recipients = self.email_id
		doc.cc = self.cc_to
		doc.content = self.invitation_message
		doc.communication_type = "Communication"
		doc.status="Linked"
		doc.sent_or_received = "Sent"
		doc.sender_full_name = get_user_fullname(frappe.session.user)
		doc.reference_doctype = self.doctype
		doc.reference_name = self.name
		doc.reference_owner = frappe.session.user
		doc.user = frappe.session.user
		doc.email_account = default_sender_name
		doc.save(ignore_permissions=True)

@frappe.whitelist()
def make_meeting(source_name, target_doc=None):	
	staff_only()
	frappe.has_permission("Meeting Schedule", "read", source_name, throw=True)
	frappe.has_permission("Meeting", "create", throw=True)
	doclist = get_mapped_doc("Meeting Schedule", source_name, {
			"Meeting Schedule":{
				"doctype": "Meeting",
				"field_map": {
					"name": "schedule_ref",
					"scheduled_from": "meeting_from",
					"scheduled_to": "meeting_to",
				},
				"field_no_map": [
					"naming_series",
					"lead",
					"customer",
					"opportunity"
				]
			}
	}, target_doc)	
	return doclist
	
@frappe.whitelist()
def get_events(start, end, filters=None):
	"""Returns events for Gantt / Calendar view rendering.
	:param start: Start date-time.
	:param end: End date-time.
	:param filters: Filters (JSON).
	"""
	staff_only()
	filters = json.loads(filters)
	from frappe.desk.calendar import get_event_conditions
	conditions = get_event_conditions("Meeting Schedule", filters)

	data = frappe.db.sql("""
			select 
				name, scheduled_from, scheduled_to, organisation
			from 
				`tabMeeting Schedule`
			where
				(scheduled_from <= %(end)s and scheduled_to >= %(start)s) {conditions}
			""".format(conditions=conditions),
				{
					"start": start,
					"end": end
				}, as_dict=True, update={"allDay": 0})

	if not data:
		return []
		
	data = [x.name for x in data]

	return frappe.db.get_list("Meeting Schedule",
		{ "name": ("in", data), "docstatus":1},
		["name", "scheduled_from", "scheduled_to", "organization"]
	)			

@frappe.whitelist()
def get_party_details(party=None, party_type="Customer", ignore_permissions=True):

	# Anyone who may pick this party in a form (select) may fetch its contact details
	staff_only()
	if party and frappe.db.exists(party_type, party) and not (
		frappe.has_permission(party_type, "select", party) or frappe.has_permission(party_type, "read", party)
	):
		frappe.throw(_("Not permitted for {0}").format(party), frappe.PermissionError)
	if not party:
		return {}

	if not frappe.db.exists(party_type, party):
		frappe.throw(_("{0}: {1} does not exists").format(party_type, party))

	return _get_party_details(party, party_type, ignore_permissions)

def _get_party_details(party=None, party_type="Customer", ignore_permissions=False):

	out = frappe._dict({
		party_type.lower(): party
	})

	if not ignore_permissions and not frappe.has_permission(party_type, "read", party):
		frappe.throw(_("Not permitted for {0}").format(party), frappe.PermissionError)

	set_organisation_details(out, party, party_type)
	
	party = frappe.get_doc(party_type, party)
	
	set_address_details(out, party, party_type)
	set_contact_details(out, party, party_type, ignore_permissions)
	set_other_values(out, party, party_type)

	return out

def set_organisation_details(out, party, party_type):
	
	organisation = None
	
	if party_type == 'Lead':
		organisation = frappe.db.get_value("Lead", {"name": party}, "company_name")
	elif party_type == 'Customer':
		organisation = frappe.db.get_value("Customer", {"name": party}, "customer_name")
	elif party_type == 'Opportunity':
		organisation = frappe.db.get_value("Opportunity", {"name": party}, "customer_name")
	elif party_type == 'Supplier':
		organisation = frappe.db.get_value("Supplier", {"name": party}, "supplier_name")
	elif party_type == 'Sales Partner':
		organisation = frappe.db.get_value("Sales Partner", {"name": party})
		
	out.update({'organisation': organisation})
	
def set_address_details(out, party, party_type):
	billing_address_field = "customer_address" if party_type == "Lead" \
		else party_type.lower() + "_address"
	out[billing_address_field] = get_default_address(party_type, party.name)
	
	# address display
	out.address_display = get_address_display(out[billing_address_field])

def set_contact_details(out, party, party_type, ignore_permissions=False):

	# organization_lead removed in V14
	# if party_type == "Lead":
	# 	if not party.organization_lead:
	# 		out.update({
	# 			"contact_person": None,
	# 			"contact_display": party.lead_name,
	# 			"contact_email": party.email_id,
	# 			"contact_mobile": party.mobile_no,
	# 			"contact_phone": party.phone,
	# 		})
	# 		return
	if party_type == "Opportunity":
		out.update({
				"contact_display": party.party_name,
				"contact_person": party.contact_person,
				"contact_email": party.contact_email,
				"contact_mobile": party.contact_mobile,
		})
			
	out.contact_person = get_default_contact(party_type, party.name)
	
	if out.contact_person:
		if ignore_permissions:
			# Frappe's get_contact_details always checks read on the Contact, and a Contact
			# linked to a Customer (e.g. "Main Customer for Segments") then needs read on
			# that Customer too. Users who may only select the party must still be able
			# to save the meeting, so read the few fields directly.
			contact = frappe.db.get_value(
				"Contact", out.contact_person, ["full_name", "email_id", "mobile_no", "phone"], as_dict=True
			) or {}
			out.update({
				"contact_display": contact.get("full_name"),
				"contact_email": contact.get("email_id"),
				"contact_mobile": contact.get("mobile_no"),
				"contact_phone": contact.get("phone"),
			})
		else:
			out.update(get_contact_details(out.contact_person))

def set_other_values(out, party, party_type):
	# copy
	if party_type=="Customer":
		to_copy = ["customer_name", "customer_group", "territory", "language"]
	else:
		to_copy = ["supplier_name", "supplier_type", "language"]
	for f in to_copy:
		out[f] = party.get(f)
	

@frappe.whitelist()
def get_address_display(address_dict: dict | str | None) -> str | None:
	staff_only()
	return render_address(address_dict, False)


