"""The window, recorder and single-copy lock, driven offscreen with a fake microphone."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HOME = tempfile.TemporaryDirectory()
root = Path(HOME.name)
for name in ("CONFIG", "DATA", "CACHE"):
    os.environ[f"XDG_{name}_HOME"] = str(root / name.lower())
runtime = root / "runtime"
runtime.mkdir(mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = str(runtime)
fake = root / "bin"
fake.mkdir()
(fake / "parec").write_text("#!/bin/sh\nexec cat /dev/zero\n")
(fake / "parec").chmod(0o755)
os.environ["PATH"] = f"{fake}:{os.environ['PATH']}"

import main  # noqa: E402

app = main.QApplication([])


def until(check, seconds=8):
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        app.processEvents()
        time.sleep(0.01)


class App(unittest.TestCase):
    def setUp(self):
        main.QSettings("DictaDock", "DictaDock").clear()
        self.window = main.Window(offline=True)
        self.window.desktop.submit = lambda task: (self.sent.append(task.__name__), task.close())
        self.sent = []
        self.addCleanup(self.window.deleteLater)

    def captures(self):
        return list((runtime / "dictadock").glob("*.pcm"))

    def record(self, key="toggle"):
        self.window.hotkey(key, True)
        until(lambda: self.captures() and self.captures()[0].stat().st_size > 0)
        self.assertEqual(self.window.rec.state, "recording")

    def test_two_presses_make_one_transcript_and_delete_the_audio(self):
        with mock.patch.object(self.window.job, "start") as start:
            self.record()
            self.window.hotkey("toggle", True)
            until(lambda: self.window.rec.state == "transcribing")
        self.assertEqual(start.call_args.args[1][1], "transcribe")
        self.window.enabled_paste = True
        with mock.patch.object(self.window.job, "readAllStandardOutput", return_value=b'{"result": "Ol\\u00e1"}'):
            self.window.done(0)
        self.assertEqual(self.window.output.toPlainText(), "Olá")
        self.assertEqual(self.sent, ["paste"])
        self.assertEqual(self.captures(), [])

    def finish_text(self, active=False):
        self.window.job_kind = "transcribe"
        with mock.patch.object(self.window, "isActiveWindow", return_value=active), \
             mock.patch.object(self.window.job, "readAllStandardOutput", return_value=b'{"result":"hello"}'):
            self.window.done(0)

    def test_button_and_tray_can_paste_into_a_document(self):
        self.window.portal_event("access", True)
        for origin in ("window", "tray"):
            self.window.recording_key = origin
            self.finish_text()
            self.assertEqual(self.sent.pop(), "paste")
            self.window.portal_event("pasted", "Sent")

    def test_do_not_send_keys_to_dictadock(self):
        self.window.enabled_paste = True
        self.window.recording_key = "toggle"
        self.finish_text(active=True)
        self.assertEqual(self.sent, [])
        self.assertIn("focus", self.window.hint.text())

    def test_setup_shows_unassigned_key_and_asks_for_permission(self):
        self.window.portal_event("connected", True)
        self.window.portal_event("shortcuts", {"toggle": ""})
        self.assertFalse(self.window.setup.isHidden())
        self.window.setup.click()
        self.assertEqual(self.sent, ["access"])
        self.window.portal_event("access", True)
        self.assertFalse(self.window.setup.isHidden())
        self.window.portal_event("shortcuts", {"toggle": "Meta+Shift+F8"})
        self.assertTrue(self.window.setup.isHidden())
        self.assertIn("Meta+Shift+F8", self.window.hint.text())

    def test_manual_mode_does_not_take_focus_from_editor(self):
        self.window.recording_key = "tray"
        with mock.patch.object(self.window, "present") as show:
            self.finish_text()
        show.assert_not_called()
        self.assertEqual(self.sent, [])
        self.assertTrue(self.window.copy.isEnabled())

    def test_failed_paste_shows_the_transcript(self):
        self.window.output.setPlainText("words")
        self.window.portal_event("fallback", "Use Copy.")
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.copy.isEnabled())

    def test_hold_to_talk(self):
        self.window.mode.setCurrentIndex(1)
        with mock.patch.object(self.window.job, "start"):
            self.record("hold")
            self.window.hotkey("hold", False)
            until(lambda: self.window.rec.state == "transcribing")
        self.window.job_kind = "cancel"
        self.window.done(0)

    def test_cancel_discards_audio(self):
        self.record()
        self.window.hotkey("cancel", True)
        until(lambda: self.window.rec.state == "idle")
        self.assertEqual(self.captures(), [])
        self.assertIn("Cancelled", self.window.hint.text())

    def test_cancel_when_idle_says_nothing(self):
        before = self.window.hint.text()
        self.window.hotkey("cancel", True)
        self.assertEqual(self.window.hint.text(), before)

    def test_missing_microphone_tool(self):
        with mock.patch.object(self.window.rec.proc, "start",
                               side_effect=lambda *_: self.window.rec.error(main.QProcess.FailedToStart)):
            self.window.toggle()
        self.assertEqual(self.window.rec.state, "idle")
        self.assertIn("Microphone unavailable", self.window.hint.text())

    def test_tray_icon_follows_the_level(self):
        self.window.rec.state = "recording"
        with mock.patch.object(self.window.tray, "setIcon") as icon:
            for peak in (0, 100, 100, 50):
                self.window.level(3, peak)
        self.assertEqual(icon.call_count, 3)
        self.window.rec.state = "idle"

    def test_paste_permission_is_requested_again_at_launch(self):
        self.window.portal_event("connected", True)
        self.assertEqual(self.sent, [])
        self.window.permission(True)
        self.window.portal_event("token", "abc")
        self.window.portal_event("access", True)
        with mock.patch.object(self.window.desktop, "access", new_callable=mock.Mock) as access:
            self.window.desktop.submit = lambda task: None
            self.window.portal_event("connected", True)
        access.assert_called_once_with(True, "abc")

    def test_declined_permission_is_remembered(self):
        self.window.permission(True)
        self.window.portal_event("denied", True)
        self.sent.clear()
        self.window.portal_event("connected", True)
        self.assertEqual(self.sent, [])

    def test_lost_shortcuts_return_at_next_launch(self):
        self.window.portal_event("shortcuts", {"toggle": "Meta+Shift+D", "hold": "H", "cancel": "X"})
        self.window.portal_event("shortcuts_lost", True)
        self.window.portal_event("connected", True)
        self.assertEqual(self.sent, ["bind"])

    def test_model_without_your_language_does_not_forget_it(self):
        self.window.settings.setValue("lang", "pt")
        self.window.details["small"] = ("Small", ["en"])
        self.window.settings.setValue("model", "small")
        self.window.update_languages()
        self.assertEqual(self.window.language.currentData(), "en")
        self.window.settings.setValue("model", "base")
        self.window.update_languages()
        self.assertEqual(self.window.language.currentData(), "pt")

    def test_included_tinyasr_selection_and_real_transcription(self):
        import gzip
        w = self.window
        w.models.setCurrentIndex(w.models.findData("tiny"))
        self.assertFalse(w.remove.isEnabled())
        self.assertIn("TinyASR", w.info.text())
        w.activate()
        until(lambda: w.rec.state == "idle")
        self.assertEqual(w.settings.value("model"), "tiny", w.feedback.text())
        self.assertEqual(w.language.findData("auto"), -1)
        self.assertGreaterEqual(w.language.findData("pt"), 0)
        speech = Path(__file__).resolve().parents[1]/"packaging/windows/tiny.pcm.gz"
        audio = root/"sample.pcm"
        audio.write_bytes(gzip.decompress(speech.read_bytes()))
        w.decode(str(audio))
        until(lambda: w.rec.state == "idle", seconds=25)
        self.assertIn("keyboard", w.output.toPlainText().lower())
        self.assertFalse(audio.exists())

    def test_failed_import_explains_error_and_preserves_selection(self):
        w = self.window
        bad = root/"invalid.tzf.gz"
        bad.write_bytes(b"corrupt")
        w.worker("import", bad)
        until(lambda: w.rec.state == "idle")
        self.assertIn("gzip", w.feedback.text())
        self.assertEqual(w.settings.value("model", "base"), "base")
        self.assertEqual(w.models.count(), 2)

    def test_unfinished_imports_are_cleared(self):
        (main.MODELS / "tmpabc").mkdir(parents=True)
        (main.MODELS / "keep").mkdir()
        main.discard_partial_imports()
        self.assertEqual([path.name for path in main.MODELS.iterdir()], ["keep"])

    def test_only_one_copy_runs(self):
        code = "import main,sys,pathlib; sys.exit(main.claim(pathlib.Path(sys.argv[1])) is None)"
        def second():
            return subprocess.run([sys.executable, "-c", code, str(runtime)]).returncode
        held = main.claim(runtime)
        self.assertEqual(second(), 1)
        held.close()
        self.assertEqual(second(), 0)


if __name__ == "__main__":
    unittest.main()
