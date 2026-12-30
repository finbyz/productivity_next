from . import __version__ as app_version

app_name = "productivity_next"
app_title = "Productivity Next"
app_publisher = "Finbyz Tech Pvt Ltd"
app_description = "Productify for ERPNext: work hours, applications, websites, calls, meetings and timesheets"
app_email = "info@finbyz.tech"
app_license = "GPL 3.0"
required_apps = ["erpnext"]

add_to_apps_screen = [
	{
		"name": "productivity_next",
		"logo": "/assets/productivity_next/images/productivity_next-logo.svg",
		"title": "Productify",
		"route": "/desk/productify",
	}
]

on_session_creation = "productivity_next.session.on_session_creation"

# Includes in <head>
# ------------------
app_include_js = [
    "assets/productivity_next/productivity_next/setup.js",
]

doctype_js = {
    "Lead": "public/js/doctype_js/lead.js",
    "Customer": "public/js/doctype_js/customer.js",
    "Opportunity": "public/js/doctype_js/opportunity.js",
    "Auto Repeat": "public/js/doctype_js/auto_repeat.js",
    "Notification": "public/js/doctype_js/notification.js",
    "Task": "public/js/doctype_js/task.js",
    "Meeting": "public/js/doctype_js/meeting_minutes.js",
}

doctype_list_js = {
    "Task": "public/js/list_js/task.js",
}

doctype_calendar_js = {
    "Task": "overrides/task/task_calendar.js"
}

# override_doctype_class is kept for Task because it inherits from ERPNext's
# Task class via super() — a true class replacement, not a mixin.
# Notification and AutoRepeat use extend_doctype_class (v16 mixin pattern).
override_doctype_class = {
    "Task": "productivity_next.task_enhancement.overrides.doctype.task.Task",
}

# extend_doctype_class (v16): mixin-based, stackable — replaces override_doctype_class
# for classes that don't need to inherit from the original base class.
extend_doctype_class = {
    "Notification": ["productivity_next.productivity_next.override_doctype_class.notification.Notification"],
    "Auto Repeat": ["productivity_next.productivity_next.override_doctype_class.auto_repeat.AutoRepeat"],
}

# Document Events
# ---------------
# Hook on document methods and events
# Productify tools for Frappe Flow agents
# FinByz AI (optional): the transcript and summary of recorded calls
finbyzai_prompts = ["productivity_next.call_transcripts.prompts"]
finbyzai_functions = ["productivity_next.call_transcripts.functions"]

flow_tools = [
    "productivity_next.flow_tools.people.whoami",
    "productivity_next.flow_tools.people.team_activity",
    "productivity_next.flow_tools.work_time.work_time",
    "productivity_next.flow_tools.tasks.task_status",
    "productivity_next.flow_tools.tasks.project_status",
]

doc_events = {
    "Meeting": {
        "before_validate": "productivity_next.meeting_sync.meeting_events.before_validate",
    },
    "Meeting Call Log": {
        "on_update": "productivity_next.meeting_sync.meeting_events.queue_missing_meeting",
    },
    "Communication": {
        "before_insert": "productivity_next.meeting_sync.minutes_email.on_communication_before_insert",
    },
    "Task": {
        "on_change": "productivity_next.task_enhancement.employee_task_notifications.queue_task_sync",
        "after_delete": "productivity_next.task_enhancement.employee_task_notifications.queue_task_sync",
    },
    "ToDo": {
        "validate": "productivity_next.task_enhancement.overrides.doctype.task.keep_assignment_on_completed_task",
    },
    "Employee": {
        "on_change": "productivity_next.task_enhancement.employee_task_notifications.queue_employee_refresh",
        "after_delete": "productivity_next.task_enhancement.employee_task_notifications.queue_employee_refresh",
    },
    "Contact": {
        "validate": "productivity_next.productivity_next.doc_events.contact.validate",
    },
    "Timesheet": {
       "on_submit": "productivity_next.productivity_next.doc_events.timesheet.update_task_actual_time",
        "before_submit": "productivity_next.productivity_next.doc_events.timesheet.before_submit",
   }
}

base_template_map = {
    r"crm_activities.html": "productivity_next/public/templates/crm_activities.html"
}

override_whitelisted_methods = {
    # NewV16: removed dead override "erpnext.crm.doctype.lead.lead.get_activities" -> productivity_next.productivity_next.lead.get_activities
    # (target module never existed in this app and the core method is gone in v16)
 }


# Scheduled Tasks
# ---------------

# Meetings are visible only to their creator, organizer and internal participants
permission_query_conditions = {
	"Meeting": "productivity_next.productivity_next.doctype.meeting.meeting.get_permission_query_conditions",
	# Activity records: own and team only (access.EMPLOYEE_LOGS)
	"Application Usage log": "productivity_next.access.log_query_conditions",
	"Screen Screenshot Log": "productivity_next.access.log_query_conditions",
	"Employee Idle Time": "productivity_next.access.log_query_conditions",
	"Work Intensity": "productivity_next.access.log_query_conditions",
	"Software Session": "productivity_next.access.log_query_conditions",
	"Activity Check": "productivity_next.activity_check.query_conditions",
	"Location History": "productivity_next.access.log_query_conditions",
	"Employee Fincall": "productivity_next.access.log_query_conditions",
	"Productify Work Summary": "productivity_next.access.log_query_conditions",
	"Working Hours Exception": "productivity_next.access.log_query_conditions",
	"Productify Error Log": "productivity_next.access.log_query_conditions",
	"Productify API Log": "productivity_next.access.log_query_conditions",
}
has_permission = {
	"Meeting": "productivity_next.productivity_next.doctype.meeting.meeting.has_permission",
	"Application Usage log": "productivity_next.access.log_has_permission",
	"Screen Screenshot Log": "productivity_next.access.log_has_permission",
	"Employee Idle Time": "productivity_next.access.log_has_permission",
	"Work Intensity": "productivity_next.access.log_has_permission",
	"Software Session": "productivity_next.access.log_has_permission",
	"Activity Check": "productivity_next.activity_check.has_permission",
	"Location History": "productivity_next.access.log_has_permission",
	"Employee Fincall": "productivity_next.access.log_has_permission",
	"Productify Work Summary": "productivity_next.access.log_has_permission",
	"Working Hours Exception": "productivity_next.access.log_has_permission",
	"Productify Error Log": "productivity_next.access.log_has_permission",
	"Productify API Log": "productivity_next.access.log_has_permission",
}

scheduler_events = {
    "all": [
        "productivity_next.schedule.schedule_comments",
        "productivity_next.schedule.create_productify_work_summary_today",
        "productivity_next.schedule.set_challenge",
    ],
    "cron": {
        "*/15 * * * *": [
            "productivity_next.task_enhancement.employee_task_notifications.retry_pending_notifications",
            "productivity_next.meeting_sync.tasks.google_every_15_minutes",
        ],
        "0 6 * * *": [
            "productivity_next.task_enhancement.employee_task_notifications.morning_warmup_and_notify",
        ],
        "30 6 * * *": [
            "productivity_next.activity_check.run_daily",
        ],
        "*/10 * * * *": [
            "productivity_next.task_enhancement.employee_task_notifications.remind_pending_tasks",
            "productivity_next.meeting_sync.tasks.teams_every_10_minutes",
        ],
        "*/30 * * * *": [
            "productivity_next.meeting_sync.tasks.teams_every_30_minutes",
            "productivity_next.call_transcripts.queue_missed",
        ],
        "0 1 * * *": [
            "productivity_next.schedule.create_productify_work_summary",
            "productivity_next.schedule.delete_productify_error_logs",
            "productivity_next.schedule.delete_screenshots",
            "productivity_next.schedule.delete_application_logs",
            "productivity_next.software_log.delete_old_sessions",
            "productivity_next.call_recordings.delete_call_recordings",
            "productivity_next.schedule.create_auto_email_report",
            "productivity_next.schedule.create_auto_email_report_weekly",
        ],
        "0 0 * * *": [
            "productivity_next.schedule.update_due_period",
        ],
        # after create_timesheet_logs (00:30) has built the previous day's timesheets
        "30 1 * * *": [
            "productivity_next.schedule.submit_timesheet_created_by_productify",
        ],
        "0 1 * * 2-7": [
            "productivity_next.api.task_mail_remainder",
        ],
        "30 0 * * *" : [
            "productivity_next.schedule.create_timesheet_logs"
        ],

        # "5 4 * * sun" :[
        #     "productivity_next.schedule.send_weekly_report",
        # ]
    },
    "hourly_long": ["productivity_next.meeting_sync.tasks.google_hourly"],
    "daily": [
        "productivity_next.schedule.create_working_hours_exceptions"
    ]
}


fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["name", "in", [
                "Project-milestone_based_project",
                "Employee-deployed",
                "Employee-deployable"

           
            ]]
        ]
    }
]


# Installation
# ------------

# before_install = "productivity_next.install.before_install"
after_install = "productivity_next.setup.install.after_install"
after_migrate = [
    "productivity_next.meeting_sync.install.ensure_meeting_fields",
    "productivity_next.task_enhancement.task_comments.ensure_task_fields",
    # after the schema sync: these read List of User.send_productivity_report
    "productivity_next.schedule.create_auto_email_report",
    "productivity_next.schedule.create_auto_email_report_weekly",
]


# Apps screen tile (added Dec 2026, FinByz logo set)
add_to_apps_screen = [
	{
		"name": "productivity_next",
		"logo": "/assets/productivity_next/images/productivity_next-logo.svg",
		"title": "Productivity Next",
		"route": "/app/productify",
	}
]
