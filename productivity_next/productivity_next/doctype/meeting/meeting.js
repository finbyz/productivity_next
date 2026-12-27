// Copyright (c) 2017, FinByz Tech Pvt. Ltd. and contributors
// For license information, please see license.txt

var calculate_total_expense = function(frm) {
    var total_expense = flt(frm.doc.local_travel_expense) + flt(frm.doc.train_tickets) + flt(frm.doc.flight_ticket) + flt(frm.doc.food_expense)+flt(frm.doc.lodging_cost);
    frm.set_value("total_expense", total_expense);
};
frappe.ui.form.on("Meeting", "local_travel_expense", function(frm) {
    calculate_total_expense(frm);
});
frappe.ui.form.on("Meeting", "train_tickets", function(frm) {
    calculate_total_expense(frm);
});
frappe.ui.form.on("Meeting", "flight_ticket", function(frm) {
    calculate_total_expense(frm);
});
frappe.ui.form.on("Meeting", "food_expense", function(frm) {
    calculate_total_expense(frm);
});
frappe.ui.form.on("Meeting", "lodging_cost", function(frm) {
    calculate_total_expense(frm);
});

frappe.ui.form.on('Meeting', {
	setup: function(frm) {
		// Contact fields are filled by get_party_contact_details (below): the standard
		// fetch needs read on the Contact, which Projects Users do not have.
		['*', 'Meeting'].forEach(k => { if (frm.fetch_dict[k]) delete frm.fetch_dict[k].contact_person; });
		['*', 'Meeting Party Representative'].forEach(k => { if (frm.fetch_dict[k]) delete frm.fetch_dict[k].contact; });
		// only tasks of the meeting's project
		frm.set_query('task', () => frm.doc.project ? { filters: { project: frm.doc.project } } : {});
	},
	refresh: function(frm) {
		frm.fields_dict.contact_person.get_query = function(doc) {
			return {
				query: 'productivity_next.productivity_next.doctype.meeting.meeting.party_contact_query',
				filters: {
					link_doctype: frm.doc.party_type,
					link_name: frm.doc.party
				}
			}
		};
		frm.fields_dict.meeting_party_representative.grid.get_field("contact").get_query = function(doc,cdt,cdn) {
			return {
				query: 'productivity_next.productivity_next.doctype.meeting.meeting.party_contact_query',
				filters: {
					link_doctype: frm.doc.party_type,
					link_name: frm.doc.party
				}
			}
		}
		frm.fields_dict.address.get_query = function(doc) {
			return {
				query: 'frappe.contacts.doctype.address.address.address_query',
				filters: {
					link_doctype: frm.doc.party_type,
					link_name: frm.doc.party
				}
			}
		};
		frm.trigger('filter_purpose');
	},
	internal_meeting: function(frm) {
		frm.trigger('filter_purpose');
	},
    filter_purpose: function(frm) {
		frm.set_query('purpose', function() {
			return {
				filters: {
					internal_meeting: cur_frm.doc.internal_meeting
				}
			};
		});
    },
	meeting_from(frm) {
		if (frm.doc.meeting_from && !frm.doc.meeting_to){
		    // frm.set_value('scheduled_to',frm.doc.scheduled_from)
			frm.set_value('meeting_to',frappe.datetime.get_datetime_as_string(frappe.datetime.str_to_obj(frm.doc.meeting_from).setHours(frappe.datetime.str_to_obj(frm.doc.meeting_from).getHours() + 1)))
		}
	},
	before_submit: function(frm) {
		if (!frm.doc.subject) {
			frappe.msgprint(__('Please enter Subject before submitting.'));
			frappe.validated = false;
		}
	},
	validate: function(frm){
		if (frm.doc.party && frm.doc.party_type){
			frm.trigger('party')
		}
		frm.trigger('set_link_documents');
		// frm.trigger('calculate_km_wise_expense');
	},
	party: function(frm){
		if (frm.doc.party_type == "Job Applicant") {
			// interview: details come from the applicant (filled again on save)
			if (!frm.doc.party) return;
			frappe.db.get_value("Job Applicant", frm.doc.party, ["applicant_name", "email_id", "phone_number"]).then(r => {
				const a = r.message || {};
				frm.set_value("contact_person", null);
				frm.set_value("contact", a.applicant_name);
				frm.set_value("email_id", a.email_id);
				if (a.phone_number) frm.set_value("mobile_no", a.phone_number);
				frm.set_value("organization", a.applicant_name);
			});
			return;
		}
		// if(frm.doc.party_type == "Customer" && frm.doc.party)
		frappe.call({
			method:"productivity_next.productivity_next.doctype.meeting_schedule.meeting_schedule.get_party_details",
			args:{
				party: frm.doc.party,
				party_type: frm.doc.party_type
			},
			callback: function(r){
				if(r.message){
					console.log(r.message)
					frm.set_value('contact_person', r.message.contact_person)
					frm.set_value('email_id', r.message.contact_email)
					frm.set_value('mobile_no', r.message.contact_mobile)
					frm.set_value('contact', r.message.contact_dispaly)
					frm.set_value('address', r.message.customer_address)
					frm.set_value('address_display', r.message.address_display)
					frm.set_value('organization', r.message.organisation);
				}
			}
		})
	},
	set_link_documents: function(frm){
		if(frm.doc.party){
			if(frm.doc.party_type=="Lead"){
				frm.set_value("lead",frm.doc.party)
			}
			else if(frm.doc.party_type=="Customer"){
				frm.set_value("customer",frm.doc.party)
			}
			else if(frm.doc.party_type=="Opportunity"){
				frm.set_value("opportunity",frm.doc.party)
			}
		}		
	},
	total_kms:function(frm){
		if ((frappe.meta.get_docfield("Meeting", "total_kms")) && (frappe.meta.get_docfield("Meeting", "rate_per_km"))){
			frm.set_value('local_travel_expense',flt(frm.doc.total_kms) * flt(frm.doc.rate_per_km))
		}		
	},
	rate_per_km: function(frm){
		if ((frappe.meta.get_docfield("Meeting", "total_kms")) && (frappe.meta.get_docfield("Meeting", "rate_per_km"))){
			frm.set_value('local_travel_expense',flt(frm.doc.total_kms) * flt(frm.doc.rate_per_km))
		}			
	},
    meeting_arranged_by: function(frm) {
        if (frm.doc.__islocal) {
            frappe.db.get_value("Employee", {"user_id": frm.doc.meeting_arranged_by}, ["name"], function(value) {
                if (value && value.name) {
                    // Check if a row with the specified condition already exists
                    let row_exists = false;
                    $.each(frm.doc.meeting_company_representative || [], function(i, row) {
                        if (row.employee === value.name) {
                            row_exists = true;
                            return false; // Exit the loop
                        }
                    });

                    // If the row doesn't exist, add a new row
                    if (!row_exists) {
                        let row = frm.add_child("meeting_company_representative");
                        frappe.model.set_value(row.doctype, row.name, 'employee', value.name);
                        frm.refresh_field('meeting_company_representative');
                    }
                }
            });
        }
    },
    contact_person: function(frm) {
        productify_fill_contact(frm, frm.doc.contact_person, (d) => {
            frm.set_value('email_id', d.email_id || '');
            frm.set_value('mobile_no', d.mobile_no || '');
            if (d.full_name) frm.set_value('contact', d.full_name);
        });
        if (frm.doc.__islocal) {
            let row_exists = false;
            $.each(frm.doc.meeting_party_representative || [], function(i, row) {
                if (row.contact === frm.doc.contact_person) {
                    row_exists = true;
                    return false; // Exit the loop
                }
            });
            if (!row_exists) {
                let row = frm.add_child("meeting_party_representative");
                frappe.model.set_value(row.doctype, row.name, 'contact', frm.doc.contact_person);
                frm.refresh_field('meeting_party_representative');
            }
        }
    },

	project: function(frm) {
        // the task of the earlier project does not stay behind
        const task = frm.doc.task, project = frm.doc.project;
        if (!task || !project) return;
        frappe.db.get_value('Task', task, 'project').then(r => {
            const task_project = r.message && r.message.project;
            if (task_project && task_project !== project && frm.doc.task === task && frm.doc.project === project) {
                frm.set_value('task', null);
                frappe.show_alert({ message: __('Task {0} belongs to another project, so it was removed.', [task]), indicator: 'orange' });
            }
        });
    },
	party: function(frm) {
        set_project_filter(frm);
    },
});

function set_project_filter(frm) {
    if (frm.doc.party_type === "Customer" && frm.doc.party) {
        // Apply filter on Project field
        frm.set_query('project', function() {
            return {
                filters: {
                    "customer": frm.doc.party
                }
            };
        });

        // Check how many projects exist for this Customer
        frappe.call({
            method: 'frappe.client.get_list',
            args: {
                doctype: 'Project',
                filters: {
                    "customer": frm.doc.party
                },
                fields: ['name']
            },
            callback: function(r) {
                if (r.message && r.message.length === 1) {
                    frm.set_value('project', r.message[0].name);
                }
            }
        });
    }
}

function productify_fill_contact(frm, contact, apply) {
    if (!contact) { apply({}); return; }
    frappe.call({
        method: 'productivity_next.productivity_next.doctype.meeting.meeting.get_party_contact_details',
        args: { contact: contact, party_type: frm.doc.party_type, party: frm.doc.party },
        callback: function(r) { apply(r.message || {}); }
    });
}

frappe.ui.form.on('Meeting Party Representative', {
    contact: function(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        productify_fill_contact(frm, row.contact, (d) => {
            frappe.model.set_value(cdt, cdn, 'email_id', d.email_id || '');
            frappe.model.set_value(cdt, cdn, 'mobile_no', d.mobile_no || '');
            frappe.model.set_value(cdt, cdn, 'designation', d.designation || '');
        });
    }
});
