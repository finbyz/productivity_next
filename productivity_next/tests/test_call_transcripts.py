"""Transcripts of recorded calls: when they run, what they save. No database, no model call."""
import unittest
from unittest.mock import MagicMock, patch

import frappe

from productivity_next import call_transcripts

NOTES = {"has_speech": True, "transcript": "A: hello", "summary": "Demo on Friday."}


class TestSave(unittest.TestCase):
	def save(self, notes, spoke_about=None):
		doc = frappe._dict(spoke_about=spoke_about, flags=frappe._dict(), save=MagicMock())
		with patch.object(frappe, "get_doc", return_value=doc):
			call_transcripts.save_notes("EC-1", notes)
		doc.save.assert_called_once()
		return doc

	def test_summary_goes_to_an_empty_spoke_about_only(self):
		self.assertEqual(self.save(NOTES).spoke_about, "Demo on Friday.")
		doc = self.save(NOTES, "my own note")
		self.assertEqual((doc.spoke_about, doc.transcript), ("my own note", "A: hello"))

	def test_no_speech(self):
		doc = self.save({"has_speech": False, "transcript": "", "summary": ""})
		self.assertEqual((doc.transcript_status, doc.transcript, doc.spoke_about), ("No Speech", None, None))


class TestQueue(unittest.TestCase):
	def queued(self, recording, changed, transcript=None):
		doc = MagicMock()
		doc.get.side_effect = {"call_recording": recording, "transcript": transcript}.get
		doc.has_value_changed.return_value = changed
		with patch.object(call_transcripts, "queue") as queue:
			call_transcripts.on_call_saved(doc)
		return queue.called

	def test_only_a_new_recording_without_transcript(self):
		self.assertTrue(self.queued("/private/files/call-1.mp3", True))
		self.assertFalse(self.queued("/private/files/call-1.mp3", False))
		self.assertFalse(self.queued(None, True))
		self.assertFalse(self.queued("/private/files/call-1.mp3", True, "A: hello"))


class TestReady(unittest.TestCase):
	def test_no_finbyzai(self):
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "productivity_next"]):
			self.assertFalse(call_transcripts.ready())


class TestTranscribe(unittest.TestCase):
	def run_with(self, status=None, **run):
		db = MagicMock()
		db.get_value.return_value = frappe._dict(transcript_status=status, transcript_attempts=1)
		run_function = MagicMock(**run)
		with (
			patch.object(frappe.local, "db", db, create=True),
			patch.object(call_transcripts, "ready", return_value=True),
			patch.object(call_transcripts, "recording_of", return_value=object()),
			patch.object(call_transcripts, "save_notes") as save,
			patch.object(frappe, "log_error") as log,
			patch.dict("sys.modules", {"finbyzai.hub.functions": MagicMock(run_function=run_function)}),
		):
			call_transcripts.transcribe("EC-1")
		return db, run_function, save, log

	def test_saves_the_notes(self):
		db, run, save, _ = self.run_with(return_value={"output": NOTES})
		self.assertEqual(run.call_args.args[1], {"call": "EC-1"})
		self.assertEqual(db.set_value.call_args.args[2:], ("transcript_attempts", 2))
		save.assert_called_once_with("EC-1", NOTES)

	def test_a_failure_or_an_empty_transcript_is_marked_failed(self):
		empty = {"output": {"has_speech": True, "transcript": " ", "summary": "x"}}
		for run in ({"side_effect": Exception("down")}, {"return_value": empty}):
			db, _, save, log = self.run_with(**run)
			self.assertEqual(db.set_value.call_args.args[2:], ("transcript_status", "Failed"))
			save.assert_not_called()
			log.assert_called_once()

	def test_a_finished_call_is_not_sent_again(self):
		for status in ("Done", "No Speech"):
			self.run_with(status)[1].assert_not_called()
