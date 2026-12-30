"""Transcript and short summary of a call FinCall recorded.

FinByz AI (finbyzai) is the base: this file ships the prompt and the AI Function `fincall_call_notes` through the
hub hooks and calls it with run_function, so the model, the on/off switch, the budget and the cost log are in
FinByz AI. The function needs only the call's name (`call`), so a FinByz AI workflow can run it as a step too.
Without finbyzai a call keeps its recording and gets no transcript.

The transcript is a field of the call, so it stays when call_recordings deletes the audio."""

import base64
from datetime import timedelta

import frappe
from frappe.utils import cint, now_datetime

FUNCTION = "fincall_call_notes"
MODELS = ["openrouter/google/gemini-3.8-flash", "gemini/gemini-3.8-flash", "openrouter/google/gemini-3.5-flash-lite"]
MAX_ATTEMPTS = 3
RETRY_DAYS = 3
RETRY_BATCH = 40
JOB_TIMEOUT = 1400
DONE, NO_SPEECH, FAILED = "Done", "No Speech", "Failed"

SYSTEM = """You write down phone calls of FinByz Tech, an ERPNext and software company in India. You get the recording of one call.

Transcript:
- Write what was said, in order, in the language it was said. Calls mix Gujarati, Hindi and English: write Gujarati in Gujarati script, Hindi in Devanagari, and English words in English letters. Never translate the transcript.
- Start a new line each time the speaker changes, with the speaker's name and a colon. Work out who is who from what they say. If you cannot tell, write "Speaker 1:" and "Speaker 2:".
- Write [unclear] for words you cannot hear. Never guess or add anything that was not said.
- Write [hidden] in place of passwords, OTPs, PINs, API keys, and bank account, card, Aadhaar or PAN numbers.

Summary:
- Plain, short English, one to three sentences, at most 50 words: what the call was about, what was agreed, and who does what next with the date if one was said.
- Start with the subject itself, not with "The call was about". Only what was said, no filler. Nothing marked [hidden].

If nobody speaks in the recording, or it is only ringing, music or a recorded announcement, set has_speech to false and leave transcript and summary empty."""

USER = """Our employee: {{ employee }}
Other person: {{ other }}
Call: {{ calltype }}, {{ call_datetime }}, {{ duration }} seconds

Write down the attached recording."""

SCHEMA = {
	"type": "object",
	"properties": {
		"has_speech": {"type": "boolean"},
		"transcript": {"type": "string"},
		"summary": {"type": "string"},
	},
	"required": ["has_speech", "transcript", "summary"],
}


def prompts():
	"""Hub hook finbyzai_prompts."""
	return [{"name": FUNCTION, "category": "Calls", "system": SYSTEM, "user": USER,
			 "description": "FinCall: transcript and short summary of a recorded call."}]


def functions():
	"""Hub hook finbyzai_functions. The site may change the model in FinByz AI, only to one that takes audio."""
	return [{"name": FUNCTION, "kind": "JSON", "prompt": FUNCTION, "output_schema": SCHEMA, "temperature": 0,
			 "max_tokens": 60000, "timeout": 300, "models": MODELS,
			 "prepare_inputs": "productivity_next.call_transcripts.add_recording",
			 "description": "FinCall: transcript and short summary of a recorded call. Needs a model that takes audio."}]


def ready():
	if "finbyzai" not in frappe.get_installed_apps() or not frappe.db.get_value("AI Function", FUNCTION, "enabled"):
		return False
	from finbyzai.hub import functions as hub

	# an older hub would send the text without the recording, and the model would make a call up
	return hasattr(hub, "AUDIO_FORMATS")


def queue(call):
	frappe.enqueue(
		"productivity_next.call_transcripts.transcribe",
		queue="long",
		timeout=JOB_TIMEOUT,
		job_id=f"call_transcript_{call}",
		deduplicate=True,
		enqueue_after_commit=True,
		call=call,
	)


def on_call_saved(doc):
	"""Employee Fincall on_update: FinCall has just put the recording on the call."""
	if doc.get("call_recording") and doc.has_value_changed("call_recording") and not doc.get("transcript"):
		queue(doc.name)


def queue_missed():
	"""Every 30 minutes: calls whose recording has no transcript yet, such as after a failed try."""
	if not ready():
		return
	now = now_datetime()
	for call in frappe.db.sql_list(
		"""select distinct f.attached_to_name
		from tabFile f join `tabEmployee Fincall` c on c.name = f.attached_to_name
		where f.attached_to_doctype = 'Employee Fincall'
			and (f.attached_to_field = 'call_recording' or f.file_name like 'call-20%%')
			and f.creation between %s and %s
			and ifnull(c.transcript_status, '') in ('', %s) and ifnull(c.transcript_attempts, 0) < %s
		limit %s""",
		(now - timedelta(days=RETRY_DAYS), now - timedelta(minutes=15), FAILED, MAX_ATTEMPTS, RETRY_BATCH),
	):
		queue(call)


def recording_of(call):
	"""The File of the call's recording, the newest one."""
	name = frappe.db.sql(
		"""select name from tabFile
		where attached_to_doctype = 'Employee Fincall' and attached_to_name = %s
			and (attached_to_field = 'call_recording' or file_name like 'call-20%%')
		order by creation desc limit 1""",
		call,
	)
	return frappe.get_doc("File", name[0][0]) if name else None


def audio_url(file):
	content = file.get_content(encodings=[])
	if isinstance(content, str):
		content = content.encode()
	ending = (file.file_name or file.file_url or "").rsplit(".", 1)[-1].lower()
	return f"data:audio/{ending};base64,{base64.b64encode(content).decode()}"


def add_recording(inputs):
	"""The function's prepare_inputs: the call's details and its recording, for someone who may read the call."""
	doc = frappe.get_doc("Employee Fincall", inputs.get("call"))
	doc.check_permission("read")
	file = recording_of(doc.name)
	if not file:
		frappe.throw(f"{doc.name} has no recording.")
	return {
		"employee": doc.employee_name,
		"other": doc.client or doc.link_name or "not known",
		"calltype": doc.calltype,
		"call_datetime": doc.call_datetime,
		"duration": cint(doc.duration),
		"audio_url": audio_url(file),
	}


def transcribe(call):
	"""Background job: one call. A person's own note in Spoke About is never replaced."""
	row = frappe.db.get_value("Employee Fincall", call, ["transcript_status", "transcript_attempts"], as_dict=True)
	if not row or row.transcript_status in (DONE, NO_SPEECH) or not ready() or not recording_of(call):
		return
	frappe.db.set_value("Employee Fincall", call, "transcript_attempts", cint(row.transcript_attempts) + 1,
						update_modified=False)
	_commit()

	from finbyzai.hub.functions import run_function

	try:
		notes = run_function(FUNCTION, {"call": call}, reference_doctype="Employee Fincall", reference_name=call)["output"]
		if notes["has_speech"] and not notes["transcript"].strip():
			raise ValueError("The model heard speech and wrote no transcript")
	except Exception:
		frappe.db.set_value("Employee Fincall", call, "transcript_status", FAILED, update_modified=False)
		frappe.log_error(title="Call transcript failed", reference_doctype="Employee Fincall", reference_name=call)
		_commit()
		return
	save_notes(call, notes)
	_commit()


def save_notes(call, notes):
	doc = frappe.get_doc("Employee Fincall", call, for_update=True)
	if notes["has_speech"]:
		doc.transcript = notes["transcript"].strip()
		doc.transcript_status = DONE
		if not (doc.spoke_about or "").strip():
			doc.spoke_about = notes["summary"].strip()
	else:
		doc.transcript_status = NO_SPEECH
	doc.flags.ignore_permissions = True
	doc.save()  # also puts the summary into the call's line on the customer's timeline


def _commit():
	if not frappe.flags.in_test:
		frappe.db.commit()
