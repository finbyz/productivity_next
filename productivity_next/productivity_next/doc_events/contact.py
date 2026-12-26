import frappe
import re

from productivity_next.employee_numbers import employee_for_number, number_holders

def validate(self, method):

    if normalize_and_check_duplicates(self):
        return

    frappe.enqueue(
        update_contacts,
        contacts=self.name,
        phone_nos=self.phone_nos,
        links=self.links,
        queue="long",
        job_name="Update Contacts"
    )

def normalize_and_check_duplicates(doc):
    client_no = []
    for row in doc.phone_nos:
        if row.phone:

            # Check if phone contains any character other than digits, +, or spaces
            if re.search(r"[^\d+ ]", row.phone):
                  frappe.throw(f"Phone number '{row.phone}' contains invalid special characters. Only digits, spaces, and '+' are allowed.")

            phone = row.phone.replace(" ", "") 
            if phone[0] != "+" and phone[0] != "0":
                phone = "+91" + phone
            elif phone[0] == "0":
                phone = "+91" + phone[1:]
            
            row.phone = phone  
            client_no.append(phone)

    if not client_no:
        return True

    client_no_tuple = tuple(client_no)

    duplicates = []
    for phone in client_no:
        last_10_digits = phone[-10:]  
        duplicate_contacts = frappe.db.sql("""
            SELECT name FROM `tabContact`
            WHERE phone LIKE %(phone_last_10)s AND name != %(contact_name)s
        """, {
            "phone_last_10": "%" + last_10_digits,
            "contact_name": doc.name
        }, as_dict=True)
        if duplicate_contacts:
            duplicates.append({
                "phone": phone,
                "duplicates": [contact['name'] for contact in duplicate_contacts]
            })

    if duplicates:
        error_message = "Duplicate phone numbers found:\n"
        for dup in duplicates:
            error_message += f"Phone: {dup['phone']} - Duplicate Contacts: {', '.join(dup['duplicates'])}\n"
        return False

def update_contacts(contacts, phone_nos, links):
    # Collect and normalize the phone numbers
    client_no = []
    for row in phone_nos:
        if row.phone:
            phone = row.phone
            if phone[0] != "+" and phone[0] != "0":
                phone = "+91" + phone
            elif phone[0] == "0":
                phone = "+91" + phone[1:]
            client_no.append(phone)

    if not client_no:
        return

    client_no_tuple = tuple(client_no)

    # Determine the highest priority link_doctype
    link_doctype = None
    link_name = None
    for link in links:
        if link.link_doctype == "Customer":
            link_doctype = "Customer"
            link_name = link.link_name
            break
    if not link_doctype:
        for link in links:
            if link.link_doctype == "Lead":
                link_doctype = "Lead"
                link_name = link.link_name
                break
    if not link_doctype and links:
        link_doctype = links[0].link_doctype
        link_name = links[0].link_name
    
    if not links:
        return

    # SQL query to update the Fincall Log
    frappe.db.sql("""
        UPDATE `tabFincall Log`
        SET contact_created = 1
        WHERE customer_no IN %(client_no)s
    """, {"client_no": client_no_tuple})

    # Calls with a colleague stay with the employee, whoever else has the same number
    holders = number_holders()
    colleague_calls = tuple(
        call.name
        for call in frappe.db.sql("""
            SELECT name, customer_no, date FROM `tabEmployee Fincall`
            WHERE customer_no IN %(client_no)s
        """, {"client_no": client_no_tuple}, as_dict=True)
        if employee_for_number(call.customer_no, call.date, holders)
    ) or ("",)

    # SQL query to update the Employee Fincall
    frappe.db.sql("""
        UPDATE `tabEmployee Fincall`
        SET contact = %(contact_name)s,
            link_to = %(link_to)s,
            link_name = %(link_name)s
        WHERE customer_no IN %(client_no)s AND name NOT IN %(colleague_calls)s
    """, {
        "colleague_calls": colleague_calls,
        "contact_name": contacts,
        "link_to": link_doctype,
        "link_name": link_name,
        "client_no": client_no_tuple
    })

    # Calls that still have no project get the project for who was called
    from productivity_next.meeting_sync.autofill import project_for_call
    call_project = project_for_call(link_doctype, link_name)
    if call_project:
        frappe.db.sql("""
            UPDATE `tabEmployee Fincall`
            SET project = %(project)s
            WHERE customer_no IN %(client_no)s AND IFNULL(project, '') = ''
                AND name NOT IN %(colleague_calls)s
        """, {"project": call_project, "client_no": client_no_tuple, "colleague_calls": colleague_calls})

    # Clear the cache
    frappe.clear_cache()

    # Provide a message indicating completion
    frappe.msgprint("Contacts and links have been updated successfully.")
