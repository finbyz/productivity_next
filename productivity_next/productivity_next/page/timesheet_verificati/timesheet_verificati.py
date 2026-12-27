import frappe
from frappe.utils import time_diff_in_seconds, flt
from datetime import datetime
from datetime import timedelta
from frappe.utils import today
from productivity_next.access import check_employee_access, validate_sql_args
from productivity_next.access import staff_only

def get_employee_and_date():
    employee = frappe.form_dict.get('employee')
    date = frappe.form_dict.get('date')
    if not date:
        date = frappe.utils.today()
    # every timesheet-verification endpoint reads its employee through here
    check_employee_access(employee, enforce=True)
    validate_sql_args(employee=employee, date=date)
    return employee, date

def secs_to_hhmm(secs):
    if not secs or secs <= 0:
        return "00:00"
    mins = int(secs // 60)
    hours = mins // 60
    mins = mins % 60
    return f"{hours:02d}:{mins:02d}"

@frappe.whitelist()
def get_summary_data():
    staff_only()
    employee, date = get_employee_and_date()
    values = {"employee": employee, "date": str(date)}
    # Calls
    calls = frappe.db.get_all(
        'Employee Fincall',
        filters={
            'employee': employee,
            'date': date,
            'calltype': ["not in", ["Missed", "Rejected"]]
        },
        fields=['calltype', 'duration']
    )
    incoming = [c for c in calls if c['calltype'] == 'Incoming']
    outgoing = [c for c in calls if c['calltype'] == 'Outgoing']
    def sum_duration(lst):
        return sum([flt(c['duration'] or 0) for c in lst])
    incoming_dur = sum_duration(incoming)
    outgoing_dur = sum_duration(outgoing)
    total_dur = sum_duration(calls)
    # Meetings (use same SQL as details, include project)
    meetings = frappe.db.sql('''
        SELECT m.project, m.internal_meeting, m.meeting_from, m.meeting_to,
               TIMESTAMPDIFF(SECOND, m.meeting_from, m.meeting_to) as duration
        FROM `tabMeeting` m
        JOIN `tabMeeting Company Representative` mcr ON m.name = mcr.parent
        WHERE mcr.employee = %s AND m.docstatus = 1
          AND m.meeting_from >= %s AND m.meeting_to <= %s
    ''', (employee, f"{date} 00:00:00", f"{date} 23:59:59"), as_dict=True)
    internal = [m for m in meetings if m['internal_meeting']]
    external = [m for m in meetings if not m['internal_meeting']]
    def meeting_secs(lst):
        return sum([
            m['duration'] or 0
            for m in lst if m['meeting_from'] and m['meeting_to']
        ])
    internal_dur = meeting_secs(internal)
    external_dur = meeting_secs(external)
    total_meet = meeting_secs(meetings)
    # System Usage (segregate App/Web by url is null or not)
    total_web_data = frappe.db.sql('''
        SELECT sum(duration) as total_web_duration, count(*) as total_web_count
        FROM `tabApplication Usage log`
        WHERE date = %(date)s and employee = %(employee)s and url is not null
    ''', values, as_dict=True)[0]
    total_app_data = frappe.db.sql('''
        SELECT sum(duration) as total_app_duration, count(*) as total_app_count
        FROM `tabApplication Usage log`
        WHERE date = %(date)s and employee = %(employee)s and url is null
    ''', values, as_dict=True)[0]
    app_dur = flt(total_app_data["total_app_duration"] or 0)
    app_count = total_app_data["total_app_count"]
    web_dur = flt(total_web_data["total_web_duration"] or 0)
    web_count = total_web_data["total_web_count"]
    total_sys = app_dur + web_dur
    # Durations count every second once, as in the timesheet built from them (activity_time:
    # a call wins over a meeting, a meeting over the desktop timer); counts stay raw
    from productivity_next.activity_time import activity_breakdown

    breakdown = activity_breakdown(employee, date, date)
    incoming_dur = breakdown.get("call_incoming", 0) + breakdown.get("call_internal_incoming", 0)
    outgoing_dur = breakdown.get("call_outgoing", 0) + breakdown.get("call_internal_outgoing", 0)
    total_dur = breakdown.get("call", 0)
    internal_dur = breakdown.get("meeting_internal", 0)
    external_dur = breakdown.get("meeting_external", 0)
    total_meet = breakdown.get("meeting", 0)
    app_dur = breakdown.get("application_app", 0)
    web_dur = breakdown.get("application_web", 0)
    total_sys = breakdown.get("application", 0)
    return {
        "calls": {
            "incoming": {"duration": secs_to_hhmm(incoming_dur), "count": len(incoming)},
            "outgoing": {"duration": secs_to_hhmm(outgoing_dur), "count": len(outgoing)},
            "total": secs_to_hhmm(total_dur)
        },
        "meetings": {
            "internal": {"duration": secs_to_hhmm(internal_dur), "count": len(internal)},
            "external": {"duration": secs_to_hhmm(external_dur), "count": len(external)},
            "total": secs_to_hhmm(total_meet)
        },
        "system": {
            "app": {"duration": secs_to_hhmm(app_dur), "count": app_count},
            "web": {"duration": secs_to_hhmm(web_dur), "count": web_count},
            "total": secs_to_hhmm(total_sys)
        }
    }

@frappe.whitelist()
def get_calls_details():
    staff_only()
    employee, date = get_employee_and_date()
    calls = frappe.db.get_all(
        'Employee Fincall',
        filters={
            'employee': employee,
            'date': date,
            'calltype': ["not in", ["Missed", "Rejected"]]
        },
        fields=['name', 'client', 'duration', 'project', 'call_datetime', 'contact', 'link_name', 'calltype', 'customer_no']
    )
    details = [
        {
            'name': c['name'],
            'client': c['client'],
            'customer_no': c['customer_no'],
            'duration': secs_to_hhmm(flt(c['duration'])),
            'project': c['project'],
            'call_datetime': c['call_datetime'],
            'contact': c['contact'],
            'link_name': c['link_name'],
            'calltype': c['calltype']
        } for c in calls
    ]
    # Project-wise summary
    project_map = {}
    for c in calls:
        p = c['project'] or 'No Project'
        secs = flt(c['duration'])
        project_map.setdefault(p, 0)
        project_map[p] += secs
    project_summary = [
        {'project': p, 'total_time': secs_to_hhmm(secs)}
        for p, secs in project_map.items()
    ]
    return {
        'details': details,
        'project_summary': project_summary
    }

@frappe.whitelist()
def bulk_set_call_projects(call_projects):
    """
    call_projects: list of dicts {name: call_id, project: project_name}
    """
    staff_only()
    frappe.has_permission("Employee Fincall", "write", throw=True)
    import json
    call_projects = json.loads(call_projects) if isinstance(call_projects, str) else call_projects
    for row in call_projects:
        if row.get('project'):
            call_employee = frappe.db.get_value("Employee Fincall", {"name": str(row['name'])}, "employee")
            check_employee_access(call_employee or "?", enforce=True)
            validate_sql_args(project=row['project'])
            frappe.db.set_value("Employee Fincall", str(row['name']), "project", row['project'])
    frappe.db.commit()
    return True

@frappe.whitelist()
def get_meetings_details():
    staff_only()
    employee, date = get_employee_and_date()
    # Return project, discussion, arranged_by, company_representative, party_representative, duration
    meetings = frappe.db.sql('''
        SELECT m.project, m.discussion, m.meeting_arranged_by as arranged_by, 
               m.name as meeting_name, m.meeting_from, m.meeting_to, m.internal_meeting,
               TIMESTAMPDIFF(SECOND, m.meeting_from, m.meeting_to) as duration
        FROM `tabMeeting` m
        JOIN `tabMeeting Company Representative` mcr ON m.name = mcr.parent
        WHERE mcr.employee = %s AND m.docstatus = 1
          AND m.meeting_from >= %s AND m.meeting_to <= %s
    ''', (employee, f"{date} 00:00:00", f"{date} 23:59:59"), as_dict=True)
    for m in meetings:
        # Company reps (all employee_name from child table)
        company_reps = frappe.db.get_all(
            "Meeting Company Representative",
            filters={"parent": m["meeting_name"]},
            fields=["employee_name"]
        )
        m["company_representative"] = ", ".join([cr["employee_name"] for cr in company_reps if cr["employee_name"]])
        # Party reps (all contact from child table)
        party_reps = frappe.db.get_all(
            "Meeting Party Representative",
            filters={"parent": m["meeting_name"]},
            fields=["contact"]
        )
        m["party_representative"] = ", ".join([pr["contact"] for pr in party_reps if pr["contact"]])
        m['duration'] = secs_to_hhmm(m['duration']) if m['duration'] else "00:00"
    # Group by project for table summary
    project_map = {}
    for m in meetings:
        p = m['project'] or 'No Project'
        secs = m['duration']
        if isinstance(secs, str):
            # convert back to seconds for sum
            h, mi = [int(x) for x in secs.split(":")] if ":" in secs else (0, 0)
            secs = h * 3600 + mi * 60
        project_map.setdefault(p, 0)
        project_map[p] += secs
    project_summary = [
        {'project': p, 'total_time': secs_to_hhmm(secs)}
        for p, secs in project_map.items()
    ]
    return {
        'details': meetings,
        'project_summary': project_summary
    }
@frappe.whitelist()
def get_system_details():
    staff_only()
    employee, date = get_employee_and_date()
    logs = frappe.db.get_all(
        'Application Usage log',
        filters={
            'date': date,
            'employee': employee
        },
        fields=['project', 'from_time', 'to_time']
    )
    project_map = {}
    for l in logs:
        if not l['project']:
            continue
        secs = time_diff_in_seconds(l['to_time'], l['from_time']) if l['from_time'] and l['to_time'] else 0
        project_map.setdefault(l['project'], 0)
        project_map[l['project']] += secs
    return [
        {'project': p, 'total_time': secs_to_hhmm(secs)}
        for p, secs in project_map.items()
    ]

@frappe.whitelist()
def preview_timesheet():
    staff_only()
    employee, date = get_employee_and_date()
    # Find the draft or submitted timesheet created by productify for this employee and date
    timesheets = frappe.get_list(
        "Timesheet",
        filters={
            "employee": employee,
            "is_created_by_productify": 1,
            "start_date": date,
            "docstatus": ["in",[0,1]]
        },
        fields=["name", "docstatus"],
        limit=1
    )
    if not timesheets:
        return {"logs": [], "total_hours": 0, "project_summary": [], "docstatus": None, "timesheet_name": None}
    ts = frappe.get_doc("Timesheet", timesheets[0]["name"])
    logs = []
    total_hours = 0
    project_map = {}
    for row in ts.time_logs:
        logs.append({
            "activity_type": row.activity_type,
            "task": row.task,
            "project": row.project,
            "issue": row.issue,
            "hours": row.hours,
            "from_time": row.from_time,
            "to_time": row.to_time,
            "description": row.description
        })
        total_hours += row.hours or 0
        p = row.project or "No Project"
        project_map.setdefault(p, 0)
        project_map[p] += row.hours or 0
    project_summary = [
        {"project": p, "total_hours": round(h, 2)}
        for p, h in project_map.items()
    ]
    return {
        "logs": logs,
        "total_hours": round(total_hours, 2),
        "project_summary": project_summary,
        "docstatus": ts.docstatus,
        "timesheet_name": ts.name
    }

def get_employee_meetings(employee, date):
    values = {"employee": employee, "start_dt": f"{date} 00:00:00", "end_dt": f"{date} 23:59:59"}
    data = frappe.db.sql("""
        SELECT m.name as meeting, m.meeting_from as from_time, m.meeting_to as to_time, 
           m.internal_meeting, m.project, m.task, m.meeting_arranged_by,
           mcr.employee as company_rep_employee, mcr.employee_name as company_rep_name,
            mpr.contact as party_rep_contact
        FROM `tabMeeting` as m
        LEFT JOIN `tabMeeting Company Representative` as mcr ON m.name = mcr.parent
        LEFT JOIN `tabMeeting Party Representative` as mpr ON m.name = mpr.parent
        WHERE mcr.employee = %(employee)s and m.docstatus = 1 and m.meeting_from >= %(start_dt)s and m.meeting_to <= %(end_dt)s
        """, values, as_dict=True)
    return data

@frappe.whitelist()
def create_timesheet_for_employee_date():
    staff_only()
    employee, date = get_employee_and_date()
    # Get application logs for this employee and date
    applications = frappe.get_all(
        "Application Usage log",
        fields=["employee","from_time","to_time","task","issue","project"],
        filters={
            "employee": employee,
            "date": ["between", [date, date]],
        }
    )
    # Get call logs for this employee and date
    calls = frappe.db.sql(
        """SELECT name AS call_id, employee, call_datetime AS from_time,
                  ADDTIME(call_datetime, SEC_TO_TIME(duration)) AS to_time,
                  issue, task, project
           FROM `tabEmployee Fincall`
           WHERE employee = %(employee)s AND DATE(call_datetime) = %(date)s""",
        {"employee": employee, "date": date}, as_dict=True,
    )
    # Same steps as the nightly timesheet (schedule.create_timesheet_logs), so a timesheet
    # made here matches the nightly one: every minute counts once, a call wins over a
    # meeting, a meeting over the desktop timer (FinByz rule, see activity_time.py).
    from productivity_next.schedule import (
        get_employee_meetings as get_day_meetings,
        merge_logs as merge_timer_logs,
        normalize_non_overlapping_logs,
        split_logs as cut_in_logs,
        use_task_project,
    )

    task_projects = {}
    applications = use_task_project(applications, task_projects)
    calls = use_task_project(calls, task_projects)
    meetings = use_task_project(get_day_meetings(employee, date), task_projects)
    employee_merged_logs = merge_timer_logs(applications) if applications else []
    employee_merged_logs = cut_in_logs(employee_merged_logs, meetings)
    employee_merged_logs = cut_in_logs(employee_merged_logs, calls)
    employee_merged_logs = normalize_non_overlapping_logs(employee_merged_logs)
    
    # Create or update timesheet for this employee and date
    existing_timesheets = frappe.get_list(
        "Timesheet",
        filters={
            "employee": employee,
            "status": "Draft",
            "is_created_by_productify": 1,
            "start_date": date,
        },
        fields=["name"],
        limit=1
    )
    if existing_timesheets:
        timesheet = frappe.get_doc("Timesheet", existing_timesheets[0]["name"])
        timesheet.time_logs = []
    else:
        timesheet = frappe.new_doc("Timesheet")
        timesheet.employee = employee
    timesheet.is_created_by_productify = True
    timesheet.start_date = date
    if not employee_merged_logs:
        return {"success": False, "message": "No logs found for this employee and date."}
    for log in employee_merged_logs:
        seconds = (log["to_time"] - log["from_time"]).total_seconds()
        hours = seconds / 3600
        if seconds <= 0:
            continue
        # Same activity types as the nightly timesheet
        if log.get("meeting"):
            activity_type = "Meeting"
        elif log.get("call_id"):
            activity_type = "Call"
        elif log.get("issue"):
            activity_type = "Issue"
        elif log.get("task"):
            activity_type = "Task"
        elif log.get("project"):
            activity_type = "Project"
        else:
            activity_type = "No Task"
        description = get_activity_description(log)
        timesheet.append("time_logs", {
            "activity_type": activity_type,
            "task": log.get("task"),
            "project": log.get("project"),
            "issue": log.get("issue"),
            "hours": hours,
            "from_time": log["from_time"],
            "to_time": log["to_time"],
            "description": description
        })
    # log_dicts = [{
    #     'from_time': row['from_time'] if isinstance(row, dict) else row.from_time,
    #     'to_time': row['to_time'] if isinstance(row, dict) else row.to_time
    # } for row in timesheet.time_logs]
    # overlap, idx = has_overlap(log_dicts)
    # if overlap:
    #     # Fix overlaps by subtracting one second and rearranging times
    #     fixed_logs = fix_overlaps(log_dicts)
        
    #     # Update the timesheet time_logs with fixed times
    #     for i, row in enumerate(timesheet.time_logs):
    #         if i < len(fixed_logs):
    #             row.from_time = fixed_logs[i]['from_time']
    #             row.to_time = fixed_logs[i]['to_time']
    #             # Recalculate hours
    #             seconds = (row.to_time - row.from_time).total_seconds()
    #             row.hours = seconds / 3600
    try:
        if timesheet.time_logs:
            # Final validation before saving
            log_dicts = [{
                'from_time': row.from_time,
                'to_time': row.to_time
            } for row in timesheet.time_logs]
            
            overlap, idx = has_overlap(log_dicts)
            if overlap:
                frappe.log_error(f"Final overlap check failed for employee {employee} at index {idx}")
                return {"success": False, "message": f"Overlapping time entries detected at position {idx+1}"}
            
            timesheet.save()
            return {"success": True, "timesheet": timesheet.name}
        else:
            return {"success": False, "message": "No logs found for this employee and date."}
    except Exception as e:
        frappe.log_error(f"Failed to create timesheet for {employee}", str(e))
        return {"success": False, "message": str(e)}


def group_logs_by_employee(logs):
    employee_logs = {}
    for log in logs:
        employee = log.get("employee")
        if employee not in employee_logs:
            employee_logs[employee] = []
        employee_logs[employee].append(log)
    return employee_logs


def merge_logs(logs):
    logs.sort(key=lambda x: x["from_time"])
    
    merged_logs = []
    
    for log in logs:
        if not merged_logs:
            merged_logs.append(log)
            continue
        
        last_log = merged_logs[-1]
        time_gap = (log["from_time"] - last_log["to_time"]).total_seconds()
        
        priority_keys = ["task", "issue", "project"]
        
        key_changed = any(
            log.get(key) and log[key] != last_log.get(key)
            for key in priority_keys
        )
        
        both_none = all(log.get(key) is None and last_log.get(key) is None for key in priority_keys)
        
        if time_gap <= 1 and not key_changed and (both_none or any(log.get(key) == last_log.get(key) for key in priority_keys)):
            last_log["to_time"] = max(last_log["to_time"], log["to_time"])
        
        elif log["from_time"] <= last_log["to_time"]:
            if log["to_time"] <= last_log["to_time"]:
                continue
            if log["from_time"] < last_log["to_time"]:
                last_log["to_time"] = log["from_time"]
            
            merged_logs.append(log)        
        else:
            log["from_time"] = max(log["from_time"], last_log["to_time"] + timedelta(seconds=1))
            merged_logs.append(log)
    
    return merged_logs

def ensure_no_overlaps(logs):
    """
    Ensure logs have no overlaps by adjusting times if necessary.
    Returns a list of non-overlapping logs.
    """
    if not logs:
        return logs
    
    # Sort by from_time
    sorted_logs = sorted(logs, key=lambda x: x["from_time"])
    fixed_logs = []
    
    for i, log in enumerate(sorted_logs):
        if i == 0:
            fixed_logs.append(log.copy())
            continue
        
        prev_log = fixed_logs[-1]
        current_log = log.copy()
        
        # If current log starts before previous log ends, adjust the start time
        if current_log["from_time"] < prev_log["to_time"]:
            current_log["from_time"] = prev_log["to_time"]
        
        # Only add if the log has a positive duration
        if current_log["from_time"] < current_log["to_time"]:
            fixed_logs.append(current_log)
    
    return fixed_logs

def split_logs(merged_logs, new_logs):
    """
    Split existing logs when new logs (like meetings) are inserted.
    Returns a list of non-overlapping logs with new_logs taking priority.
    """
    if not merged_logs:
        return new_logs
    if not new_logs:
        return merged_logs
    
    # Create copies to avoid modifying input
    merged_logs = [log.copy() for log in merged_logs]
    new_logs = [log.copy() for log in new_logs]
    
    # Sort both lists by from_time
    merged_logs.sort(key=lambda x: x["from_time"])
    new_logs.sort(key=lambda x: x["from_time"])
    
    updated_logs = []
    i, j = 0, 0
    
    while i < len(merged_logs) and j < len(new_logs):
        old_log = merged_logs[i]
        new_log = new_logs[j]
        
        # No overlap cases
        if old_log["to_time"] <= new_log["from_time"]:
            # Old log ends before new log starts
            updated_logs.append(old_log)
            i += 1
        elif new_log["to_time"] <= old_log["from_time"]:
            # New log ends before old log starts
            updated_logs.append(new_log)
            j += 1
        else:
            # Overlap exists - new_log takes priority
            # Add part of old_log before new_log (if any)
            if old_log["from_time"] < new_log["from_time"]:
                before_log = old_log.copy()
                before_log["to_time"] = new_log["from_time"]
                updated_logs.append(before_log)
            
            # Add the new_log
            updated_logs.append(new_log)
            
            # Handle remaining part of old_log after new_log (if any)
            if old_log["to_time"] > new_log["to_time"]:
                after_log = old_log.copy()
                after_log["from_time"] = new_log["to_time"]
                # Insert this remaining part back into merged_logs for next iteration
                merged_logs.insert(i + 1, after_log)
            
            # Move to next new_log, old_log will be handled in next iteration
            j += 1
            i += 1
    
    # Add remaining old logs
    while i < len(merged_logs):
        updated_logs.append(merged_logs[i])
        i += 1
    
    # Add remaining new logs
    while j < len(new_logs):
        updated_logs.append(new_logs[j])
        j += 1
    
    # Final sort and remove any zero-duration logs
    updated_logs = sorted(updated_logs, key=lambda x: x["from_time"])
    updated_logs = [log for log in updated_logs if log["from_time"] < log["to_time"]]
    
    # Ensure no overlaps exist in the final result
    updated_logs = ensure_no_overlaps(updated_logs)
    
    return updated_logs

def get_activity_description(activity):
    """Generate description using Task and Issue subject lines."""
    description_parts = []

    if activity.get('task'):
        task_subject = frappe.db.get_value("Task", activity['task'], "subject") or ""
        if task_subject:
            description_parts.append(f"Task - {task_subject}")

    if activity.get('issue'):
        issue_subject = frappe.db.get_value("Issue", activity['issue'], "subject") or ""
        if issue_subject:
            description_parts.append(f"Issue - {issue_subject}")

    return "\n".join(description_parts)

@frappe.whitelist()
def submit_timesheet(name):
    staff_only()
    doc = frappe.get_doc("Timesheet", name)
    doc.submit()
    return {"success": True}

def has_overlap(logs):
    # Accepts a list of dicts or objects with from_time and to_time as datetime
    # Ensure all times are datetime objects
    from dateutil.parser import parse as parse_dt
    def get_time(val):
        if hasattr(val, 'isoformat'):
            return val
        try:
            return parse_dt(str(val))
        except Exception:
            return None
    logs = sorted(logs, key=lambda x: get_time(x['from_time']) if isinstance(x, dict) else get_time(x.from_time))
    for i in range(1, len(logs)):
        prev_to = get_time(logs[i-1]['to_time'] if isinstance(logs[i-1], dict) else logs[i-1].to_time)
        curr_from = get_time(logs[i]['from_time'] if isinstance(logs[i], dict) else logs[i].from_time)
        if prev_to and curr_from and curr_from < prev_to:
            return True, i
    return False, None

def fix_overlaps(logs):
    """
    Fix overlaps by subtracting one second from to_time and rearranging times.
    Returns the fixed logs list.
    """
    from dateutil.parser import parse as parse_dt
    from datetime import timedelta
    
    def get_time(val):
        if hasattr(val, 'isoformat'):
            return val
        try:
            return parse_dt(str(val))
        except Exception:
            return None
    
    # Convert to list of dicts for easier manipulation
    fixed_logs = []
    for log in logs:
        if isinstance(log, dict):
            fixed_logs.append(log.copy())
        else:
            fixed_logs.append({
                'from_time': log.from_time,
                'to_time': log.to_time
            })
    
    # Sort by from_time
    fixed_logs.sort(key=lambda x: get_time(x['from_time']))
    
    # Fix overlaps by adjusting to_time and from_time
    for i in range(1, len(fixed_logs)):
        prev_to = get_time(fixed_logs[i-1]['to_time'])
        curr_from = get_time(fixed_logs[i]['from_time'])
        
        if prev_to and curr_from and curr_from < prev_to:
            # Subtract one second from previous to_time
            fixed_logs[i-1]['to_time'] = prev_to - timedelta(seconds=1)
            
            # Ensure current from_time starts after previous to_time
            if get_time(fixed_logs[i]['from_time']) <= get_time(fixed_logs[i-1]['to_time']):
                fixed_logs[i]['from_time'] = get_time(fixed_logs[i-1]['to_time']) + timedelta(seconds=1)
    
    return fixed_logs