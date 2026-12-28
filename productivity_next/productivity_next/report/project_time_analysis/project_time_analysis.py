import sys

import frappe
from frappe import _
from datetime import datetime, timedelta
from frappe.utils import getdate, get_first_day, get_last_day, add_days
from collections import defaultdict
from frappe.utils import flt
from productivity_next.access import check_employee_access, visible_employees
from productivity_next.activity_time import client_level_sql
from productivity_next.access import staff_only


# Other apps (for example finbyz) can add Issue hours to this report. Each hook
# method takes (from_date, to_date, users=None) and returns rows of
# {"user", "project", "hours"}. Without a provider, issue hours are 0.
ISSUE_HOURS_HOOK = "productivity_next_issue_hours"


def get_issue_hours(from_date, to_date, users=None):
    """Return {(user, project): hours} from all registered issue hours providers."""
    issue_hours = defaultdict(float)
    for method in frappe.get_hooks(ISSUE_HOURS_HOOK):
        for row in frappe.get_attr(method)(from_date, to_date, users) or []:
            issue_hours[(row["user"], row["project"])] += flt(row["hours"])
    return issue_hours


def _add_default_call_projects(customer_projects_map, project_names):
    """Customers with a 'Default Calls Project' (one client, several billing companies) get
    that project in the map when it is one of the report's projects, even if the customer
    has no project of its own. Customers with it empty keep their own projects."""
    rows = frappe.db.sql(
        "SELECT name, default_calls_project FROM `tabCustomer` WHERE IFNULL(default_calls_project, '') != ''",
        as_dict=True,
    )
    names = set(project_names)
    for r in rows:
        if r.default_calls_project in names:
            lst = customer_projects_map.setdefault(r.name, [])
            if r.default_calls_project not in lst:
                lst.insert(0, r.default_calls_project)


def _ranked_call_project(customer, projects, on_date=None):
    """Project for a call that has none: the customer's call project (Default Calls Project,
    else best own project by the shared rule), limited to this report's projects; else the
    first one."""
    try:
        from productivity_next.meeting_sync.autofill import customer_call_project
        best = customer_call_project(customer, on_date)
        if best in projects:
            return best
    except Exception:
        pass
    return projects[0]


# May open the report for everyone, besides access.MANAGER_ROLES (Mukesh, 27 Dec 2026)
ALL_HOURS_ROLES = {"Accounts Manager", "Accounts User"}


def _report_scope(filters):
    """(only, see_all) for the report as a person opens it: own and team hours only, except for
    managers and Accounts. `only` is the list of employees to count, None for no limit."""
    visible = visible_employees()
    if visible is None or ALL_HOURS_ROLES & set(frappe.get_roles()):
        return None, True
    asked = filters.get("employee") if filters.get("show_employee") else None
    if asked:
        asked = asked if isinstance(asked, list) else [asked]
        check_employee_access(*asked, enforce=True)
    return asked or sorted(visible), False


def _employees_to_count(filters, only=None):
    """Employees the queries are limited to; None for everyone."""
    if only is not None:
        return only or [""]
    employee = filters.get("employee")
    if employee and filters.get("show_employee"):
        return employee if isinstance(employee, list) else [employee]
    return None


def execute(filters=None):
    filters = _normalise_date_filters(filters)
    only, see_all = None, False
    # Frappe's report engine calls this for a person. Other apps import it for whole project
    # totals (client mails, project tracker) and check the right to the project themselves.
    if sys._getframe(1).f_globals.get("__name__", "").startswith("frappe."):
        only, see_all = _report_scope(filters)
    start_time = frappe.utils.now_datetime()
    columns = get_columns(filters)
    data = get_data(filters, only, see_all)
    end_time = frappe.utils.now_datetime()
    duration = (end_time - start_time).total_seconds()
    
    frappe.logger("project_time_analysis").debug(
        f"time in full execution {start_time} {end_time} {duration}"
    )
    return columns, data


def _normalise_date_filters(filters):
    if not isinstance(filters, dict):
        frappe.throw(_("Report filters must be an object."), frappe.ValidationError)

    filters = dict(filters)
    dates = {}
    for fieldname in ("from_date", "to_date"):
        value = filters.get(fieldname)
        if not isinstance(value, (str, datetime)) and not hasattr(value, "isoformat"):
            frappe.throw(_("{0} must be a valid date.").format(fieldname), frappe.ValidationError)
        try:
            dates[fieldname] = (
                datetime.strptime(value, "%Y-%m-%d").date()
                if isinstance(value, str)
                else getdate(value)
            )
        except (TypeError, ValueError):
            frappe.throw(_("{0} must be a valid date.").format(fieldname), frappe.ValidationError)
        filters[fieldname] = dates[fieldname]

    if dates["from_date"] > dates["to_date"]:
        frappe.throw(_("From Date cannot be after To Date."), frappe.ValidationError)

    return filters


def _sql_in_list(values):
    return "(" + ", ".join(frappe.db.escape(value) for value in values) + ")" if values else "(NULL)"


def get_columns(filters):
    columns = []
    
    # If show_deployment_rate, resource_based_project, and show_employee_details are all checked,
    # show employee_name, deployed_hours, available_hours and deployment_rate columns
    if filters.get("show_deployment_rate"):
        columns = [
            {
                "fieldname": "employee_name",
                "label": _("Resource"),
                "fieldtype": "Data",
                "width": 150
            },
            {
                "fieldname": "days_available",
                "label": _("Days Available"),
                "fieldtype": "Int",
                "width": 100
            },
            {
                "fieldname": "hours_per_day",
                "label": _("Hours Per Day"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "leaves",
                "label": _("Leaves in this period"),
                "fieldtype": "Float",
                "width": 150
            },
            {
                "fieldname": "weekly_hours",
                "label": _("Total Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "dedicated_hours",
                "label": _("Dedicated Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "milestone_hours",
                "label": _("Milestone Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "support_hours",
                "label": _("Support Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "total_billable",
                "label": _("Total Billable"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "percentage_billable",
                "label": _("% Billable"),
                "fieldtype": "Percent",
                "width": 100
            },
            {
                "fieldname": "internal_hours",
                "label": _("Internal Task Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "non_hourly_issue_hours",
                "label": _("Non-Hourly Issue Hours"),
                "fieldtype": "Float",
                "width": 150
            },
            {
                "fieldname": "total_utilized_hours",
                "label": _("Total Utilised Hours"),
                "fieldtype": "Float",
                "width": 150
            }
        ]
        return columns
    
    # Date column if showing daily data
    if filters.get("show_daily_data"):
        columns.append({
            "fieldname": "date",
            "label": _("Date"),
            "fieldtype": "Date",
            "width": 100
        })
    
    # Employee column if showing employee data
    if filters.get("show_employee"):
        columns.append({
            "fieldname": "employee_name",
            "label": _("Employee"),
            "fieldtype": "Data",
            "width": 150
        })
    
    columns.extend([
        {
            "fieldname": "project",
            "label": _("Project"),
            "fieldtype": "Link",
            "options": "Project",
            "width": 150
        },
        {
            "fieldname": "project_type",
            "label": _("Project Type"),
            "fieldtype": "Data",
            "width": 100
        },
        {
            "fieldname": "total_hours",
            "label": _("Total Hours"),
            "fieldtype": "Float",
            "width": 100
        }
    ])
    
    # Add additional columns for detailed breakdown if needed
    if filters.get("show_details"):
        columns.extend([
            {
                "fieldname": "application_hours",
                "label": _("Application Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "meeting_hours",
                "label": _("Meeting Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "call_hours",
                "label": _("Call Hours"),
                "fieldtype": "Float",
                "width": 100
            },
            {
                "fieldname": "issue_hours",
                "label": _("Issue Hours"),
                "fieldtype": "Float",
                "width": 100
            }
        ])
    
    return columns


def get_data(filters, only=None, see_all=False, split=None):
    # split: another way to divide a person's overlapping time than activity_time.allocate,
    # for an app that needs it (same input and output). Never taken from the filters.
    # If deployment rate report is requested
    if filters.get("show_deployment_rate"):
        return get_deployment_rate_data(filters, only, see_all)
    
    # Build date conditions
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")
    project = filters.get("project")
    emp_list = _employees_to_count(filters, only)
    
    # Prepare internal project condition
    is_internal = 1 if filters.get("is_internal_project") else 0
    
    # Optimization: Fetch all projects and their customers in one query to avoid multiple lookups
    project_customer_map = {}
    customer_projects_map = {}
    
    projects_data = frappe.db.sql("""
        SELECT p.name as project, p.customer, c.is_internal_customer,p.based_on_hourly_package,
        p.resource_based_project,
        p.milestone_based_project
        FROM `tabProject` p
        JOIN `tabCustomer` c ON c.name = p.customer
        WHERE c.is_internal_customer = %s
    """, (is_internal,), as_dict=True)
    
    for p in projects_data:
        project_customer_map[p.project] = p.customer
        if p.customer not in customer_projects_map:
            customer_projects_map[p.customer] = []
        customer_projects_map[p.customer].append(p.project)
    _add_default_call_projects(customer_projects_map, project_customer_map.keys())
    
    # Build the project filter based on the above data if a project is specified
    project_filter = ""
    params = {"project": project} if project else {}
    
    if project:
        project_filter = "AND name = %(project)s"

    # Handle resource_based and hourly_based filters
    if filters.get("resource_based_project") and filters.get("hourly_based_project"):
        project_filter += " AND (resource_based_project = 1 OR based_on_hourly_package = 1)"
    elif filters.get("resource_based_project"):
        project_filter += " AND resource_based_project = 1"
    elif filters.get("hourly_based_project"):
        project_filter += " AND based_on_hourly_package = 1"
    
    # Filter to only get relevant projects
    query = f"""
        SELECT name,
        based_on_hourly_package,
        resource_based_project,
        milestone_based_project
        FROM `tabProject` 
        WHERE customer IN (
            SELECT name FROM `tabCustomer` WHERE is_internal_customer = {is_internal}
        ) {project_filter}
    """
    
    valid_projects = frappe.db.sql(query, params, as_dict=True)
    # valid_project_names = [p.name for p in valid_projects]
    valid_project_names = []
    project_type_map = {}
    for p in valid_projects:
        valid_project_names.append(p.name)

        if p.based_on_hourly_package:
            project_type_map[p.name] = "Hourly"
        elif p.resource_based_project:
            project_type_map[p.name] = "Dedicated"
        elif p.milestone_based_project:
            project_type_map[p.name] = "Milestone"
        else:
            project_type_map[p.name] = "Other" 
    
    # If no valid projects, return empty result
    if not valid_project_names:
        return []
    
    # Format the list for IN clause
    project_list = _sql_in_list(valid_project_names)
    
    # Application intervals query
    if emp_list:
        employee_filter = f"AND a.employee IN ({', '.join(frappe.db.escape(e) for e in emp_list)})"
    else:
        employee_filter = ""
    start_time = frappe.utils.now_datetime()
    application_intervals = frappe.db.sql(f"""
        SELECT 
            a.employee_name, 
            a.employee AS employee_id,
            a.project,
            a.from_time as start_time,
            a.to_time as end_time,
            DATE(a.from_time) as date,
            'application' as activity_type
        FROM `tabApplication Usage log` as a
        WHERE a.date BETWEEN '{from_date}' AND '{to_date}'
        {employee_filter}
        AND a.project IN {project_list}
    """, as_dict=True)
    end_time = frappe.utils.now_datetime()
    duration = (end_time - start_time).total_seconds()
    frappe.logger("project_time_analysis").debug(
        f"time in application_intervals {start_time} {end_time} {duration}"
    )
    # Meeting intervals query
    if emp_list:
        employee_filter = f"AND mcr.employee IN ({', '.join(frappe.db.escape(e) for e in emp_list)})"
    else:
        employee_filter = ""
    meeting_intervals = frappe.db.sql(f"""
        SELECT 
            mcr.employee AS employee_id,
            m.name AS meeting_id,
            (SELECT COUNT(*) FROM `tabMeeting Company Representative` p WHERE p.parent = m.name) AS participants, m.internal_meeting AS is_internal, {client_level_sql("m")} AS client_level,
            e.employee_name,
            m.project,
            m.meeting_from as start_time,
            m.meeting_to as end_time,
            DATE(m.meeting_from) as date,
            'meeting' as activity_type
        FROM `tabMeeting` AS m
        JOIN `tabMeeting Company Representative` AS mcr ON mcr.parent = m.name
        LEFT JOIN `tabEmployee` e ON e.name = mcr.employee
        WHERE m.meeting_from >= '{from_date} 00:00:00' 
        AND m.meeting_to <= '{to_date} 23:59:59' 
        AND m.docstatus = 1
        AND m.project IN {project_list}
        {employee_filter}
    """, as_dict=True)
    
    # Get all valid customers for the call query
    valid_customers = list(customer_projects_map.keys()) if customer_projects_map else []
    
    # If specific project is requested, narrow down to just that customer
    if project and project in project_customer_map:
        valid_customers = [c for c, ps in customer_projects_map.items() if project in ps]
    
    # Format customer list for IN clause
    customer_list = _sql_in_list(valid_customers)
    
    # Calls intervals query
    if emp_list:
        employee_filter = f"AND employee IN ({', '.join(frappe.db.escape(e) for e in emp_list)})"
    else:
        employee_filter = ""
    calls_intervals = frappe.db.sql(f"""
        SELECT 
            name AS call_id,
            employee AS employee_id,
            employee_name,
            project,
            call_datetime as start_time,
            ADDTIME(call_datetime, SEC_TO_TIME(duration)) as end_time,
            date,
            'call' as activity_type,
            link_name as customer
        FROM `tabEmployee Fincall` 
        WHERE date BETWEEN '{from_date}' AND '{to_date}'
        AND calltype NOT IN ('Missed', 'Rejected')
        AND link_to = 'Customer'
        AND link_name IN {customer_list}
        {employee_filter}
    """, as_dict=True)
    
    # Optimization: Map projects to calls once, using the pre-loaded customer-projects mapping
    for call in calls_intervals:
        customer = call.get('customer')
        if customer and customer in customer_projects_map:
            # Keep the call's explicit project when it belongs to this report.
            # Fall back to the customer mapping only for legacy unlinked calls.
            if call.get('project') not in valid_project_names and customer_projects_map[customer]:
                call['project'] = _ranked_call_project(customer, customer_projects_map[customer], call.get('start_time'))
    
    # Remove calls without project assignment
    calls_intervals = [call for call in calls_intervals if call.get('project')]
    
    # Convert all datetime strings to actual datetime objects once to avoid repeated conversions
    for intervals in [application_intervals, meeting_intervals, calls_intervals]:
        for interval in intervals:
            if 'start_time' in interval and isinstance(interval['start_time'], str):
                interval['start_time'] = frappe.utils.get_datetime(interval['start_time'])
            if 'end_time' in interval and isinstance(interval['end_time'], str):
                interval['end_time'] = frappe.utils.get_datetime(interval['end_time'])
    
    # Every minute counts once: call > meeting > desktop timer, also against the
    # employee's activity outside this report's projects (activity_time.allocate)
    application_intervals, meeting_intervals, calls_intervals = apply_overlap_rule(
        application_intervals, meeting_intervals, calls_intervals,
        valid_project_names, from_date, to_date, split,
    )

    # Determine grouping keys based on filter settings
    group_keys = []
    if filters.get("show_daily_data"):
        group_keys.append("date")
    
    # IMPORTANT FIX: First calculate with employee_id to properly handle overlaps
    # Always include employee_id in initial grouping to correctly calculate non-overlapping time per employee
    calculate_keys = group_keys.copy()
    calculate_keys.append("employee_id")
    calculate_keys.append("project")  # Always group by project
    
    # Process data using optimized aggregation but keeping employee separations
    detailed_result = calculate_time_aggregates(
        application_intervals, 
        meeting_intervals, 
        calls_intervals,
        calculate_keys,
        filters,
        only,
    )
    
    # If we don't need to show employee data, aggregate across employees for each project
    if not filters.get("show_employee"):
        # Define display grouping keys (without employee_id)
        display_keys = group_keys.copy()
        display_keys.append("project")
        
        # Group data by project (and date if needed) across employees
        aggregated_result = {}
        for row in detailed_result:
            # Create a key without employee_id
            key_parts = []
            for k in display_keys:
                key_parts.append(str(row.get(k, '')))
            key = tuple(key_parts)
            
            if key not in aggregated_result:
                # Initialize a new entry
                new_row = {k: row.get(k) for k in display_keys}
                new_row.update({
                    'total_hours': 0,
                    'application_hours': 0,
                    'meeting_hours': 0,
                    'call_hours': 0,
                    'issue_hours': 0
                })
                aggregated_result[key] = new_row
            
            # Add hours
            aggregated_result[key]['total_hours'] += row.get('total_hours', 0)
            aggregated_result[key]['application_hours'] += row.get('application_hours', 0)
            aggregated_result[key]['meeting_hours'] += row.get('meeting_hours', 0)
            aggregated_result[key]['call_hours'] += row.get('call_hours', 0)
            aggregated_result[key]['issue_hours'] += row.get('issue_hours', 0)
        
        # Convert back to list
        result_data = list(aggregated_result.values())
    else:
        # If showing employee data, use the detailed result
        result_data = detailed_result
    
    # Round values for all rows
    for row in result_data:
        row['project_type'] = project_type_map.get(row.get('project'), '')
        row['total_hours'] = round(row.get('total_hours', 0), 2)
        row['application_hours'] = round(row.get('application_hours', 0), 2)
        row['meeting_hours'] = round(row.get('meeting_hours', 0), 2)
        row['call_hours'] = round(row.get('call_hours', 0), 2)
        row['issue_hours'] = round(row.get('issue_hours', 0), 2)
        
        if row['project_type'] == 'Hourly':
            row['total_hours'] = row['issue_hours']
    
    # Sort results appropriately based on filters
    # if filters.get("show_daily_data"):
    #     result_data.sort(key=lambda x: (x['date'], -x['total_hours']))
    # else:
    #     result_data.sort(key=lambda x: -x['total_hours'])
    if filters.get("show_employee"):
        result_data.sort(key=lambda x: x.get('employee_name', ''))
    elif filters.get("show_daily_data"):
        result_data.sort(key=lambda x: (x.get('date'), -x.get('total_hours', 0)))
    else:
        result_data.sort(key=lambda x: -x.get('total_hours', 0))

    
    return result_data

def get_deployment_rate_data(filters, only=None, see_all=False):
    """
    Generate deployment rate report data with additional columns for internal tasks, 
    non-hourly issues, and total utilized hours
    """
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")
    employee_condition = ""
    if emp_list := _employees_to_count(filters, only):
        employee_condition = f"AND employee IN ({', '.join(frappe.db.escape(e) for e in emp_list)})"

    employees = frappe.db.sql(f"""
        SELECT employee as name, employee_name, user_id
        FROM `tabList of User`
        WHERE 1=1 {employee_condition}
    """, as_dict=True)
    
    # Get working hours settings
    daily_working_hours = frappe.db.get_single_value('Productify Configuration', 'total_hours_per_day')
    saturday_working_hours = frappe.db.get_single_value('Productify Configuration', 'total_hours_on_saturday')
    
    # Initialize result data
    result_data = []
    
    # Get project types
    project_types = frappe.db.sql("""
        SELECT p.name, p.resource_based_project, p.based_on_hourly_package,p.milestone_based_project, p.customer, c.is_internal_customer
        FROM `tabProject` p
        JOIN `tabCustomer` c ON c.name = p.customer
    """, as_dict=True)
    
    

    # Create project type lookup dictionaries
    resource_projects = {p.name for p in project_types if p.resource_based_project}
    internal_projects = {p.name for p in project_types if p.is_internal_customer}
    milestone_based_project = {p.name for p in project_types if p.milestone_based_project}
    
    
    
    issue_hours = get_issue_hours(
        from_date, to_date, users=[emp.user_id for emp in employees if emp.user_id]
    )
    issue_projects = get_issue_project_flags(issue_hours)

    # Accounts see everyone in the report; every other caller is checked per employee
    working_hours = get_total_working_hours if see_all else calculate_total_working_hours

    # For each employee, calculate their hours
    for emp in employees:
        employee_id = emp.name
        escaped_employee_id = frappe.db.escape(employee_id)
        
        # Calculate available working hours
        available_hours = working_hours(
            employee_id, 
            from_date, 
            to_date, 
            flt(daily_working_hours), 
            flt(saturday_working_hours)
        )
        # frappe.throw(str(available_hours))
        # Get days in the date range
        from_date_obj = datetime.strptime(str(from_date), '%Y-%m-%d')
        to_date_obj = datetime.strptime(str(to_date), '%Y-%m-%d')
        days_count = (to_date_obj - from_date_obj).days + 1
        
        # Get leave data for this employee
        leaves = frappe.db.sql("""
            SELECT COALESCE(SUM(total_leave_days), 0) as total_leaves
            FROM `tabLeave Application`
            WHERE employee = %s
            AND status = 'Approved'
            AND ((from_date BETWEEN %s AND %s) OR (to_date BETWEEN %s AND %s) OR (from_date <= %s AND to_date >= %s))
        """, (employee_id, from_date, to_date, from_date, to_date, from_date, to_date), as_dict=True)
        
        leave_days = leaves[0].total_leaves if leaves else 0
        combined_projects = resource_projects.union(internal_projects)
        combined = combined_projects.union(milestone_based_project)
        project_list = _sql_in_list(combined)
        
        
        # Application intervals query
        application_intervals = frappe.db.sql(f"""
            SELECT 
                a.employee_name, 
                a.employee AS employee_id,
                a.project,
                a.from_time as start_time,
                a.to_time as end_time,
                DATE(a.from_time) as date,
                'application' as activity_type
            FROM `tabApplication Usage log` as a
            WHERE a.date BETWEEN '{from_date}' AND '{to_date}'
            AND a.employee = {escaped_employee_id}
            AND a.project IN {project_list}
        """, as_dict=True)
        
        # Meeting intervals queryzz
        meeting_intervals = frappe.db.sql(f"""
            SELECT 
                mcr.employee AS employee_id,
                m.name AS meeting_id,
                (SELECT COUNT(*) FROM `tabMeeting Company Representative` p WHERE p.parent = m.name) AS participants, m.internal_meeting AS is_internal, {client_level_sql("m")} AS client_level,
                e.employee_name,
                m.project,
                m.meeting_from as start_time,
                m.meeting_to as end_time,
                DATE(m.meeting_from) as date,
                'meeting' as activity_type
            FROM `tabMeeting` AS m
            JOIN `tabMeeting Company Representative` AS mcr ON mcr.parent = m.name
            LEFT JOIN `tabEmployee` e ON e.name = mcr.employee
            WHERE m.meeting_from >= '{from_date} 00:00:00' 
            AND m.meeting_to <= '{to_date} 23:59:59' 
            AND m.docstatus = 1
            AND m.project IN {project_list}
            AND mcr.employee = {escaped_employee_id}
        """, as_dict=True)
        
        # Get customer-project mapping
        project_customer_map = {}
        customer_projects_map = {}
        
        projects_data = frappe.db.sql("""
            SELECT name, customer
            FROM `tabProject`
        """, as_dict=True)
        
        for p in projects_data:
            if p.customer:
                project_customer_map[p.name] = p.customer
                if p.customer not in customer_projects_map:
                    customer_projects_map[p.customer] = []
                customer_projects_map[p.customer].append(p.name)
        _add_default_call_projects(customer_projects_map, project_customer_map.keys())
        
        # Get list of customers
        valid_customers = list(customer_projects_map.keys())
        
        # Format customer list for IN clause
        customer_list = _sql_in_list(valid_customers)
        
        # Calls intervals query
        calls_intervals = frappe.db.sql(f"""
            SELECT 
                name AS call_id,
                employee AS employee_id,
                employee_name,
                NULL as project,
                call_datetime as start_time,
                ADDTIME(call_datetime, SEC_TO_TIME(duration)) as end_time,
                date,
                'call' as activity_type,
                link_name as customer
            FROM `tabEmployee Fincall` 
            WHERE date BETWEEN '{from_date}' AND '{to_date}'
            AND calltype NOT IN ('Missed', 'Rejected')
            AND link_to = 'Customer'
            AND link_name IN {customer_list}
            AND employee = {escaped_employee_id}
        """, as_dict=True)
        
        # Optimization: Map projects to calls once, using the pre-loaded customer-projects mapping
        for call in calls_intervals:
            customer = call.get('customer')
            if customer and customer in customer_projects_map:
                # Keep the call's own project; else the ranked pick for this customer
                if customer_projects_map[customer] and not call.get('project'):
                    call['project'] = _ranked_call_project(customer, customer_projects_map[customer], call.get('start_time'))
        
        # Remove calls without project assignment
        calls_intervals = [call for call in calls_intervals if call.get('project')]
        
        # Convert all datetime strings to actual datetime objects
        for intervals in [application_intervals, meeting_intervals, calls_intervals]:
            for interval in intervals:
                if 'start_time' in interval and isinstance(interval['start_time'], str):
                    interval['start_time'] = frappe.utils.get_datetime(interval['start_time'])
                if 'end_time' in interval and isinstance(interval['end_time'], str):
                    interval['end_time'] = frappe.utils.get_datetime(interval['end_time'])
        
        # Every minute counts once (call > meeting > desktop timer), so a minute is never
        # in two categories
        application_intervals, meeting_intervals, calls_intervals = apply_overlap_rule(
            application_intervals, meeting_intervals, calls_intervals,
            combined, from_date, to_date,
        )

        # Prepare interval categorization
        project_intervals = {
            'dedicated': [],     # Resource-based projects (external customers)
            'internal': [],      # Projects with internal customers
            'non_hourly': [],     # Non-resource and non-hourly projects
            'milestone':[]
       
        }
        
        # Categorize intervals by project type
        for interval in application_intervals + meeting_intervals + calls_intervals:
            project = interval.get('project')
            if project in resource_projects and project not in internal_projects:
                project_intervals['dedicated'].append((interval['start_time'], interval['end_time']))
            elif project in milestone_based_project and project not in internal_projects and project not in resource_projects:
                project_intervals['milestone'].append((interval['start_time'], interval['end_time']))
                
            elif project in internal_projects:
                project_intervals['internal'].append((interval['start_time'], interval['end_time']))
        
        
        # Calculate hours for each category
        dedicated_hours = calculate_non_overlapping_hours(project_intervals['dedicated'])
        internal_hours = calculate_non_overlapping_hours(project_intervals['internal'])
        milestone_hours = calculate_non_overlapping_hours(project_intervals['milestone'])
        
        # Get support hours from Issue's time involvement table (hourly projects)
        support_hours, non_hourly_issue_hours = split_issue_support_hours(
            issue_hours, issue_projects, emp.user_id
        )
        
        # Calculate total billable and utilized hours
        total_billable = dedicated_hours + support_hours +milestone_hours
        total_utilized_hours = dedicated_hours + milestone_hours +support_hours + internal_hours + non_hourly_issue_hours
        
        # Calculate percentage billable
        percentage_billable = (total_billable / available_hours * 100) if available_hours > 0 else 0
        
        # Create a row for this employee
        employee_row = {
            "employee_id": employee_id,
            "employee_name": emp.employee_name,
            "days_available": days_count,
            "hours_per_day": daily_working_hours,
            "leaves": leave_days,
            "weekly_hours": available_hours,
            "dedicated_hours": round(dedicated_hours, 2),
            'milestone_hours' : round(milestone_hours, 2),
            "support_hours": round(support_hours, 2),
            "internal_hours": round(internal_hours, 2),
            "non_hourly_issue_hours": round(non_hourly_issue_hours, 2),
            "total_billable": round(total_billable, 2),
            "total_utilized_hours": round(total_utilized_hours, 2),
            "percentage_billable": round(percentage_billable, 2)
        }
        
        result_data.append(employee_row)
    
    # Sort by percentage billable in descending order
    result_data.sort(key=lambda x: -x.get('percentage_billable', 0) if x.get('employee_name') != 'Total' else -999)
    
    return result_data


def get_billable_summary(employees, from_date, to_date):
    """Deployment Rate figures per employee for the desktop app, so its Billable % is the
    report's own: billable hours / working hours of the whole period (not capped at 100).
    Employees outside the Productify user list are left out."""
    if not employees:
        return {}
    _, rows = execute({
        "from_date": from_date,
        "to_date": to_date,
        "employee": list(employees),
        "show_employee": 1,
        "show_deployment_rate": 1,
    })
    return {
        row["employee_id"]: {
            "billing_seconds": round(3600 * flt(row["total_billable"])),
            "internal_seconds": round(3600 * flt(row["internal_hours"])),
            "required_seconds": round(3600 * flt(row["weekly_hours"])),
            "billable_percent": flt(row["percentage_billable"]),
        }
        for row in rows
    }


def get_issue_project_flags(issue_hours):
    projects = {project for _user, project in issue_hours if project}
    if not projects:
        return {}
    return {
        p.name: p
        for p in frappe.get_all(
            "Project",
            filters={"name": ("in", list(projects))},
            fields=["name", "based_on_hourly_package", "resource_based_project", "milestone_based_project"],
        )
    }


def split_issue_support_hours(issue_hours, issue_projects, user):
    """Return (hours on hourly-package projects, hours on other non-hourly projects).

    Non-hourly means not hourly, not resource based and not milestone based.
    """
    hourly = non_hourly = 0
    for (row_user, project), hours in issue_hours.items():
        flags = issue_projects.get(project)
        if row_user != user or not flags:
            continue
        if flags.based_on_hourly_package:
            hourly += hours
        elif not flags.resource_based_project and not flags.milestone_based_project:
            non_hourly += hours
    return hourly, non_hourly


def apply_overlap_rule(application_intervals, meeting_intervals, calls_intervals, report_projects, from_date, to_date, split=None):
    """Return the report's intervals cut so every minute counts once (FinByz rule, as in
    timesheets and the Dashboard): a call wins over a meeting, a meeting over the desktop
    timer, and the employee's other activity (other projects, no project) competes too, so
    a call without a project during project timer time takes those minutes from the project.
    Each returned interval is a copy of a report row with the start/end it won; touching
    timer rows of the same employee, project and day are joined first (as timesheets do).
    """
    from productivity_next.activity_time import APPLICATION, CALL, MEETING, allocate, day_bounds

    employees = sorted({
        row.get("employee_id")
        for row in (*application_intervals, *meeting_intervals, *calls_intervals)
        if row.get("employee_id")
    })
    if not employees:
        return application_intervals, meeting_intervals, calls_intervals
    start_at, end_at = day_bounds(from_date, to_date)
    params = {
        "employees": tuple(employees), "from_date": getdate(from_date), "to_date": getdate(to_date),
        "start_at": start_at, "end_at": end_at, "projects": tuple(report_projects) or ("",),
    }
    # Plain tuples: this can be a few hundred thousand rows for a month
    other_applications = _join_touching_tuples(frappe.db.sql("""
        SELECT employee, IFNULL(project, ''), date, from_time, to_time
        FROM `tabApplication Usage log`
        WHERE employee IN %(employees)s AND date BETWEEN %(from_date)s AND %(to_date)s
            AND from_time IS NOT NULL AND to_time IS NOT NULL
            AND (IFNULL(project, '') = '' OR project NOT IN %(projects)s)
    """, params))
    report_calls = {row.get("call_id") for row in calls_intervals}
    other_calls = [
        row for row in frappe.db.sql("""
            SELECT name AS call_id, employee AS employee_id, call_datetime AS start_time,
                ADDTIME(call_datetime, SEC_TO_TIME(duration)) AS end_time,
                IF(link_to IN ('Company', 'Employee'), 1, 0) AS is_internal
            FROM `tabEmployee Fincall`
            WHERE employee IN %(employees)s AND date BETWEEN %(from_date)s AND %(to_date)s
                AND calltype NOT IN ('Missed', 'Rejected')
        """, params, as_dict=True)
        if row.call_id not in report_calls
    ]
    report_meetings = {(row.get("meeting_id"), row.get("employee_id")) for row in meeting_intervals}
    other_meetings = [
        row for row in frappe.db.sql(f"""
            SELECT m.name AS meeting_id, r.employee AS employee_id,
                m.meeting_from AS start_time, m.meeting_to AS end_time,
                (SELECT COUNT(*) FROM `tabMeeting Company Representative` p WHERE p.parent = m.name) AS participants, m.internal_meeting AS is_internal, {client_level_sql("m")} AS client_level
            FROM `tabMeeting` m
            JOIN `tabMeeting Company Representative` r ON r.parent = m.name
            WHERE r.employee IN %(employees)s AND m.docstatus = 1
                AND m.meeting_from < %(end_at)s AND m.meeting_to > %(start_at)s
        """, params, as_dict=True)
        if (row.meeting_id, row.employee_id) not in report_meetings
    ]

    by_employee = defaultdict(list)
    for rank, rows, in_report in (
        (APPLICATION, _join_touching(application_intervals), True),
        (MEETING, meeting_intervals, True),
        (CALL, calls_intervals, True),
        (MEETING, other_meetings, False),
        (CALL, other_calls, False),
    ):
        for row in rows:
            start, end = row.get("start_time"), row.get("end_time")
            if not start or not end:
                continue
            start = max(_as_datetime(start), start_at)
            end = min(_as_datetime(end), end_at)
            if end > start:
                # a meeting or call outside the report still needs these to compete
                item = row if in_report else {
                    "participants": row.get("participants"), "is_internal": row.get("is_internal"),
                    "client_level": row.get("client_level"), "_outside": 1,
                }
                by_employee[row.get("employee_id")].append((start, end, rank, item))
    for employee, _project, _day, start, end in other_applications:
        start, end = max(start, start_at), min(end, end_at)
        if end > start:
            by_employee[employee].append((start, end, APPLICATION, None))

    result = {APPLICATION: [], MEETING: [], CALL: []}
    for intervals in by_employee.values():
        for start, end, rank, row in (split or allocate)(intervals):
            if row is not None and not row.get("_outside"):
                result[rank].append({**row, "start_time": start, "end_time": end})
    return result[APPLICATION], result[MEETING], result[CALL]


def _as_datetime(value):
    return value if isinstance(value, datetime) else frappe.utils.get_datetime(value)


def _join_touching_tuples(rows):
    """_join_touching for (employee, project, day, start, end) tuples."""
    joined = []
    for employee, project, day, start, end in sorted(rows):
        last = joined[-1] if joined else None
        if last and last[0] == employee and last[1] == project and last[2] == day and start <= last[4]:
            if end > last[4]:
                last[4] = end
        else:
            joined.append([employee, project, day, start, end])
    return joined


def _join_touching(rows, keys=("employee_id", "project", "date")):
    """Join timer rows with the same keys (by default employee, project and day) that
    touch or overlap."""
    to_datetime = frappe.utils.get_datetime
    prepared = []
    for row in rows:
        start, end = row.get("start_time"), row.get("end_time")
        if not start or not end:
            continue
        start = start if isinstance(start, datetime) else to_datetime(start)
        end = end if isinstance(end, datetime) else to_datetime(end)
        prepared.append((tuple(str(row.get(key) or "") for key in keys), start, end, row))
    prepared.sort(key=lambda item: (item[0], item[1]))
    joined = []
    last_key = None
    for key, start, end, row in prepared:
        if joined and key == last_key and start <= joined[-1]["end_time"]:
            if end > joined[-1]["end_time"]:
                joined[-1]["end_time"] = end
        else:
            joined.append({**row, "start_time": start, "end_time": end})
            last_key = key
    return joined


def calculate_time_aggregates(application_intervals, meeting_intervals, calls_intervals, group_keys, filters, only=None):
    
    """
    Optimized function that calculates time aggregates without repeated calls to merge_intervals.
    Processes all intervals at once per group and calculates non-overlapping time.
    """
    start_time = frappe.utils.now_datetime()
    # Group intervals by keys
    grouped_data = defaultdict(lambda: {
        'intervals': {
            'application': [],
            'meeting': [],
            'call': []
        },
        'details': {}
    })
    
    # Helper function to get group key from an interval
    def get_group_key(interval, keys):
        return tuple(str(interval.get(key)) for key in keys)
    
    # Group all intervals
    for interval in application_intervals:
        key = get_group_key(interval, group_keys)
        grouped_data[key]['intervals']['application'].append((interval['start_time'], interval['end_time']))
        # Store group identification info
        for gk in group_keys:
            grouped_data[key]['details'][gk] = interval.get(gk)
        if 'employee_name' in interval:
            grouped_data[key]['details']['employee_name'] = interval['employee_name']
    
    for interval in meeting_intervals:
        key = get_group_key(interval, group_keys)
        grouped_data[key]['intervals']['meeting'].append((interval['start_time'], interval['end_time']))
        # Store group identification info
        for gk in group_keys:
            grouped_data[key]['details'][gk] = interval.get(gk)
        if 'employee_name' in interval:
            grouped_data[key]['details']['employee_name'] = interval['employee_name']
    
    for interval in calls_intervals:
        key = get_group_key(interval, group_keys)
        if interval.get('project'):  # Skip calls without project
            grouped_data[key]['intervals']['call'].append((interval['start_time'], interval['end_time']))
            # Store group identification info
            for gk in group_keys:
                grouped_data[key]['details'][gk] = interval.get(gk)
            if 'employee_name' in interval:
                grouped_data[key]['details']['employee_name'] = interval['employee_name']
    
    # Get all users who have issue hours
    issue_hours = get_issue_hours(filters.get('from_date'), filters.get('to_date'))
    
    # Add entries for users who only have issue hours
    for user_id, project in issue_hours:
        employee = frappe.db.get_value('Employee', {'user_id': user_id}, ['name', 'employee_name'], as_dict=True)
        
        if employee and (only is None or employee.name in only):
            # Create a key for this user and project
            key_parts = []
            for k in group_keys:
                if k == 'employee_id':
                    key_parts.append(employee.name)
                elif k == 'project':
                    key_parts.append(project)
                elif k == 'date' and 'date' in filters:
                    key_parts.append(filters.get('date'))
                else:
                    key_parts.append('')
            key = tuple(key_parts)
            
            # If this user doesn't already have an entry, create one
            if key not in grouped_data:
                grouped_data[key] = {
                    'intervals': {
                        'application': [],
                        'meeting': [],
                        'call': []
                    },
                    'details': {
                        'employee_id': employee.name,
                        'employee_name': employee.employee_name,
                        'project': project
                    }
                }
    
    # Calculate non-overlapping time for each group
    result_data = []
    
    for key, data in grouped_data.items():
        # Calculate non-overlapping hours for each activity type and total
        app_hours = calculate_non_overlapping_hours(data['intervals']['application'])
        meeting_hours = calculate_non_overlapping_hours(data['intervals']['meeting'])
        call_hours = calculate_non_overlapping_hours(data['intervals']['call'])
        
        # Calculate total non-overlapping hours from all activity types combined
        all_intervals = []
        all_intervals.extend(data['intervals']['application'])
        all_intervals.extend(data['intervals']['meeting'])
        all_intervals.extend(data['intervals']['call'])
        total_hours = calculate_non_overlapping_hours(all_intervals)
        
        # Round to 2 decimal places
        total_hours = round(total_hours, 2)
        app_hours = round(app_hours, 2)
        meeting_hours = round(meeting_hours, 2)
        call_hours = round(call_hours, 2)
        
        # Ensure activity hours don't exceed total hours
        sum_activity_hours = app_hours + meeting_hours + call_hours
        if sum_activity_hours > total_hours and sum_activity_hours > 0:
            # Apply proportional adjustment
            factor = total_hours / sum_activity_hours
            app_hours = round(app_hours * factor, 2)
            meeting_hours = round(meeting_hours * factor, 2)
            call_hours = round(call_hours * factor, 2)
        
        # Create result row with details and hours
        result_row = {
            'total_hours': total_hours,
            'application_hours': app_hours,
            'meeting_hours': meeting_hours,
            'call_hours': call_hours,
            'issue_hours': 0  # Initialize issue hours to 0
        }
        
        # Add group keys from details
        for gk in group_keys:
            if gk in data['details']:
                result_row[gk] = data['details'][gk]
        
        # Add employee name if present
        if 'employee_name' in data['details']:
            result_row['employee_name'] = data['details']['employee_name']
            
            # Get issue hours for this employee only if not showing daily data
            if not filters.get('show_daily_data') and 'employee_id' in data['details'] and 'project' in data['details']:
                employee_id = data['details']['employee_id']
                project = data['details']['project']
                user_id = frappe.db.get_value('Employee', employee_id, 'user_id')
                result_row['issue_hours'] = 0
                if user_id and project and filters.get('project') in (None, '', project):
                    result_row['issue_hours'] = round(issue_hours.get((user_id, project), 0), 2)
            else:
                result_row['issue_hours'] = 0
        
        # Only add to result if there are any hours (total or issue)
        if result_row['total_hours'] > 0 or (not filters.get('show_daily_data') and result_row['issue_hours'] > 0):
            result_data.append(result_row)
    
    end_time = frappe.utils.now_datetime()
    duration = (end_time - start_time).total_seconds()
    frappe.logger("project_time_analysis").debug(
        f"time in calculate_time_aggregates {start_time} {end_time} {duration}"
    )
    
    return result_data


def calculate_non_overlapping_hours(intervals):
    """
    Calculate total non-overlapping hours from a list of (start, end) tuples.
    This is a highly optimized version that completely replaces the merge_intervals function.
    """
    start_time = frappe.utils.now_datetime()
    if not intervals:
        return 0
    
    # Sort intervals by start time
    intervals.sort()
    
    total_seconds = 0
    current_start, current_end = intervals[0]
    
    for start, end in intervals[1:]:
        if start <= current_end:
            # Overlapping interval, extend current_end if needed
            current_end = max(current_end, end)
        else:
            # Non-overlapping interval, add current interval to total and start a new one
            total_seconds += (current_end - current_start).total_seconds()
            current_start, current_end = start, end
    
    # Add the last interval
    total_seconds += (current_end - current_start).total_seconds()
    
    end_time = frappe.utils.now_datetime()
    duration = (end_time - start_time).total_seconds()
    
    # Convert to hours
    return total_seconds / 3600


@frappe.whitelist()
def calculate_total_working_hours(employee, from_date, to_date, daily_working_hours,saturday_working_hours):
    staff_only()
    check_employee_access(employee, enforce=True)
    return get_total_working_hours(employee, from_date, to_date, daily_working_hours, saturday_working_hours)


def get_total_working_hours(employee, from_date, to_date, daily_working_hours, saturday_working_hours):
    """Hours the employee is expected to work in the period: hours per day (Saturday hours on
    Saturdays, none on Sundays), skipping holidays and approved leave. Also used by Team
    Productivity; callers check access."""
    from_date = datetime.strptime(str(from_date), '%Y-%m-%d')
    to_date = datetime.strptime(str(to_date), '%Y-%m-%d')
    date_range = [from_date + timedelta(days=x) for x in range((to_date - from_date).days + 1)]
    holidays = frappe.db.sql("""
        SELECT holiday_date 
        FROM `tabHoliday` 
        WHERE holiday_date BETWEEN %s AND %s
    """, (from_date, to_date), as_dict=True)
    holiday_dates = set(holiday.holiday_date for holiday in holidays)
    
    if not frappe.db.exists("DocType", "Leave Application"):
        leaves = []
    else:
        leaves = frappe.db.sql("""
            SELECT from_date, to_date, half_day,half_day_date
            FROM `tabLeave Application`
            WHERE employee = %s
            AND status = 'Approved'
            AND ((from_date BETWEEN %s AND %s) OR (to_date BETWEEN %s AND %s) OR (from_date <= %s AND to_date >= %s))
        """, (employee, from_date, to_date, from_date, to_date, from_date, to_date), as_dict=True)
    total_working_hours = 0
    for date in date_range:
        current_date = date.date()

        if current_date in holiday_dates:
            continue

        # Check if it's a Saturday (weekday 5) or Sunday (weekday 6)
        is_saturday = date.weekday() == 5
        is_sunday = date.weekday() == 6
        
        # Set initial hours based on day type
        if is_sunday:
            day_hours = 0  # No hours on Sunday
        elif is_saturday:
            day_hours = saturday_working_hours
        else:
            day_hours = daily_working_hours
            
        # Skip further calculations if already 0
        if day_hours == 0:
            continue
            
        # Apply leave deductions
        half_day_count = 0
        for leave in leaves:
            if leave.from_date <= current_date <= leave.to_date:
                if not leave.half_day:
                    day_hours = 0
                    break
                if leave.half_day  and leave.half_day_date == current_date:
                    half_day_count += 1
                    continue
                    
                day_hours = 0
                break
                    # For half-day leaves:
                    # If Saturday, set to 0 hours (skip the day)
                    # For other days, apply half of the daily hours
        if day_hours > 0:
            if half_day_count >= 2:
                day_hours = 0
            elif half_day_count == 1:
                if is_saturday:
                    day_hours = 0
                else:
                    day_hours *= 0.5
        total_working_hours += day_hours

    return total_working_hours