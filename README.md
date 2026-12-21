# Productivity Next (Productify for ERPNext)

Productivity Next is the ERPNext app behind **Productify**, the employee productivity product by
[FinByz Tech](https://finbyz.tech/erpnext). It records how the working day is spent, on computers, on phone calls
and in meetings, and keeps that data inside ERPNext next to your employees, tasks, projects, leads and customers.

- Product page and guide: https://finbyz.tech/solutions/productify
- Privacy policy: https://finbyz.tech/solutions/productify/privacy-policy
- Frappe Cloud Marketplace: https://cloud.frappe.io/marketplace/apps/productivity_next
- Support: https://finbyz.tech/contact

## How it works

Productify has four parts that send data to one ERPNext site:

- **Productify desktop app** (version 5.6, Windows, macOS and Linux): active and idle time, the application in use,
  keyboard and mouse activity and, if turned on, periodic screenshots. Employees start and stop their day from it and
  can pick the task they are working on.
- **Browser extension** for Google Chrome, Microsoft Edge and Brave: websites and pages visited, and time on each.
- **Mobile call logging**: the Productify mobile app (FinCall) sends each call made or received on an employee's
  phone to ERPNext, with number, call type, time and duration.
- **This app**, installed on your ERPNext site: stores the data, links it to your records, builds timesheets and runs
  the dashboards and reports.

## What the app adds

**Activity**
- Productify Activity Analysis page: a Gantt chart of the day (applications, idle time, internal and external
  meetings, calls), a User Activity card, a work intensity heat map, applications used, web browsing time and the
  screenshot gallery.
- Productify Consolidated Analysis page: the whole team on one screen (hours, calls, work intensity, meetings,
  documents changed, top clients by call time).
- Reports: Productify Activity Summary, Application Analysis, Application Checkin Checkout, Domains Analysis,
  Calls Analysis, Employee Productivity Matrix, Employee Activity Analysis, Time Utilization Summary.
- Blocked Software, for applications that should not be used, for everyone or one employee.
- Screenshot blur, and nightly deletion of old screenshots and application logs after the number of days you set.

**Phone calls**
- Fincall Log for each call from the mobile app, turned into an Employee Fincall linked to the matching Contact and
  its Customer, Lead, Supplier or other party, with what was discussed, call outcome, and task, issue or project.
- Create a missing contact from a call, an ignore list for numbers that should not be tracked, and Phone
  Reconciliation for numbers that were not matched.
- Lead and Opportunity follow-ups can be checked against calls and can create Tasks instead of ToDos.

**Meetings**
- Meeting document for minutes, with company and party representatives, purpose, action items and project or task.
- Version 16 only: Microsoft Teams and Google Meet sync (see below).

**Timesheets and projects**
- Every night, draft Timesheets are built for the previous day from tracked time against the task, project or issue,
  then submitted. Submitting updates actual time on the tasks.
- Timesheet Verification page, Project Time Analysis report and dashboard.

**Tasks**
- Approvers, assignees and process flows (reusable steps and checks) on Task.
- Due date for tasks created by Auto Repeat.
- Reminders for pending tasks, and an alert to managers when an employee has no open tasks.
- Task Analysis report.

**Alerts**
- Working Hours Exception each day for anyone below the expected hours in Productify Configuration, with an
  optional email alert.
- Daily and weekly summary emails as Auto Email Reports.

**Who can see what (version 16)**
- Employees see their own data and that of everyone who reports to them, directly or indirectly.
- Users who can read an employee's record in ERPNext (for example HR) can see that employee's data.
- System Manager, and a Productify Manager role if you create one, see everyone. Portal users see no employee data.
- Calls from the desktop and mobile apps that break this rule are logged to `logs/productify_access.log`. List
  endpoints in the site config key `productify_access_enforce` (or `"*"` for all) to refuse them instead.

## Set-up and first use

1. Install the app on a site that has ERPNext. Installation turns on the scheduler, which Productify needs.
   ```sh
   bench get-app https://github.com/finbyz/productivity_next --branch version-16
   bench --site <site> install-app productivity_next
   ```
2. Give each employee an Employee record with a user ID and, for call logging, a mobile number.
3. [Contact FinByz](https://finbyz.tech/contact) to connect your site. The Productify Subscription page holds your
   organization's connection details, the users to track, screenshot blur and the location tracking window.
4. In Productify Configuration set expected working hours, how long to keep screenshots and logs, and the default
   task type.
5. Install the desktop app and browser extension on each computer and the mobile app on each phone, and sign in with
   the employee's ERPNext user.
6. After a day of work, open Productify Activity Analysis for an employee, then Consolidated Analysis for the team,
   and check the timesheets made for the previous day.

## Meeting sync (version 16)

Open **Meeting Sync Settings** to enable Microsoft Teams or Google Meet. The form includes provider setup guides.
For Google Meet, use **Test Google Connection** to check access to Meet, Calendar and Directory, then use
**Sync Google Meet Now** to run a poll.

Each completed call is stored in **Meeting Call Log**. Eligible calls get a draft **Meeting** linked to the log, with
party, project, task and subject filled where they can be worked out. Transcripts are fetched separately, and
**Send MOM** opens an email draft using the saved Discussion.

### Move an existing Meeting Sync site

Take a site backup and pause the scheduler while moving the integration. Use the following commands to detach the
standalone app and load the Productivity Next DocType definitions. Detaching preserves the existing settings and
call logs.

```sh
bench --site <site> remove-from-installed-apps meeting_sync
bench --site <site> migrate
```

Restart the processes that load app hooks, then resume the scheduler. If Teams is enabled, use
**Renew Teams Subscriptions** to register the new webhook URLs.

## Versions

| Branch | Frappe / ERPNext | Notes |
| --- | --- | --- |
| `version-16` | 16 (Python 3.14) | Current code. Meeting sync and access rules. |
| `version-15` | 15 | Published on Frappe Cloud. |
| `version-14` | 14 | Published on Frappe Cloud. |

## Licence

GPL 3.0. Built and maintained by [FinByz Tech](https://finbyz.tech/erpnext), an ERPNext partner founded in 2016.
More open-source apps: [ERPNext apps by FinByz](https://finbyz.tech/erpnext/apps).
