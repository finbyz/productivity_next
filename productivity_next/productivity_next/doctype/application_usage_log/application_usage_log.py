# Copyright (c) 2023, Finbyz Tech Pvt Ltd and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import getdate, time_diff_in_seconds

import re


class ApplicationUsagelog(Document):
    def validate(self):
        if not self.ip_address:
            x_forwarded_for = frappe.get_request_header(
                "X-Forwarded-For", str(frappe.request.headers)
            )
            self.ip_address = re.search(r"^(.+)", x_forwarded_for).group(1)
        application_names = {
            "code.exe": "Visual Studio Code",
            "chrome.exe": "Google Chrome",
            "explorer.exe": "File Explorer",
            "ApplicationFrameHost.exe": "Whatsapp",
            "Skype.exe": "Skype",
            "notepad++.exe": "Notepad++",
            "Notepad.exe": "Notepad",
            "msedge.exe": "Microsoft Edge",
            "firefox.exe": "Mozilla Firefox",
            "AnyDesk.exe": "Any Desk",
            "python.exe": "Python",
            "powershell.exe": "Powershell",
            "cmd.exe": "Command Prompt",
            "devenv.exe": "Visual Studio",
            "outlook.exe": "Outlook",
            "excel.exe": "Excel",
            "winword.exe": "Word",
            "powerpnt.exe": "Powerpoint",
            "olk.exe": "Outlook",
            "teams.exe": "Teams",
            "slack.exe": "Slack",
            "zoom.exe": "Zoom",
            "WINWORD.EXE": "Word",
            "mintty.exe": "Git Bash",
        }
        application_names_lower = {
            key.lower(): value for key, value in application_names.items()
        }
        if self.process_name:
            application_name = application_names_lower.get(self.process_name.lower())
            if application_name:
                self.application_name = application_name
            else:
                self.application_name = (
                    (self.process_name).lower().split(".exe")[0].capitalize()
                )
        if not self.process_name:
            if not self.application_name and self.application_title:
                self.application_name = self.application_title.split("-")[-1].strip()

        # The log's day is the day it started (desktop builds before 5.6 sent the UTC date, so work
        # between midnight and 05:30 IST was filed under the previous day and left out of its Work Summary).
        if self.from_time:
            self.date = getdate(self.from_time)
        self.duration = time_diff_in_seconds(self.to_time, self.from_time)
        self.application_title = self.application_title[:120]
        # url is a TEXT column (65535 bytes); very long URLs (e.g. data: URIs) failed the insert
        if self.url and len(self.url.encode("utf-8")) > 65000:
            self.url = self.url.encode("utf-8")[:65000].decode("utf-8", "ignore")


def on_doctype_update():
    frappe.db.add_unique("Application Usage log", ["employee", "from_time", "to_time"])
    frappe.db.add_index("Application Usage log", ["date", "employee", "domain"])