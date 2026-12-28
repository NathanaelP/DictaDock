"""Capture raw mono PCM in a private, short-lived file."""
from pathlib import Path
import math
import json
import shutil
import subprocess
import sys
import tempfile
import time
from PySide6.QtCore import QObject, QProcess, QTimer, Signal, QStandardPaths


def devices():
    if sys.platform == "win32":
        from windows_audio import inputs
        return inputs()
    choices = [("System default", "")]
    try:
        result = subprocess.run(["pactl", "-f", "json", "list", "sources"],
                                capture_output=True, timeout=3, check=True)
        for source in json.loads(result.stdout):
            if not source["name"].endswith(".monitor"):
                choices.append((source["description"], source["name"]))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    return choices


class Recorder(QObject):
    changed = Signal(str)
    level = Signal(int, int)
    failed = Signal(str)
    captured = Signal(str)

    def __init__(self):
        super().__init__()
        self.state = "idle"
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.samples)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.error)
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.tick)
        self.peak = 0
        location = QStandardPaths.AppLocalDataLocation if sys.platform == "win32" else QStandardPaths.RuntimeLocation
        directory = Path(QStandardPaths.writableLocation(location)) / "dictadock"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The app owns a single-instance lock before constructing the recorder.
        for stale in directory.glob("capture-*.pcm"):
            stale.unlink(missing_ok=True)
        self.directory = directory
        self.file = None

    def change(self, state):
        self.state = state
        self.changed.emit(state)

    def start(self, microphone):
        if self.state != "idle":
            return
        try:
            self.file = tempfile.NamedTemporaryFile(dir=self.directory, prefix="capture-",
                                                    suffix=".pcm", delete=False)
        except OSError as exc:
            self.failed.emit(str(exc))
            return
        self.peak = 0
        self.start_time = time.monotonic()
        self.change("recording")
        args = ["--raw", "--format=s16le", "--channels=1", "--rate=16000",
                "--latency-msec=80", "--client-name=DictaDock"]
        if microphone:
            args.append("--device=" + microphone)
        if sys.platform == "win32":
            worker = Path(__file__).with_name("windows_audio.py")
            self.proc.start(str(Path(sys.executable).with_name("python.exe")), [str(worker), microphone or ""])
        else:
            self.proc.start("parec", args)
        self.timer.start()

    def samples(self):
        data = bytes(self.proc.readAllStandardOutput())
        if not data or self.state == "discarding" or self.file is None:
            return
        try:
            self.file.write(data)
            if len(data) >= 2:
                peak = max(map(abs, memoryview(data)[:len(data)//2*2].cast("h")))
                self.peak = max(self.peak, min(100, int(100 * math.sqrt(peak/32768))))
        except OSError as error:
            self.cancel()
            self.failed.emit(str(error))

    def tick(self):
        self.level.emit(int(time.monotonic()-self.start_time), self.peak)
        self.peak = 0
        if shutil.disk_usage(self.directory).free < 16 * 1024 * 1024:
            self.stop()

    def stop(self):
        if self.state == "recording":
            self.change("stopping")
            if sys.platform == "win32":
                self.proc.write(b"q")
            else:
                self.proc.terminate()
            QTimer.singleShot(1800, self.force_stop)

    def force_stop(self):
        if self.state in ("stopping", "discarding"):
            self.proc.kill()

    def cancel(self):
        if self.state in ("recording", "stopping"):
            self.change("discarding")
            self.proc.kill()

    def error(self, code):
        if code == QProcess.FailedToStart:
            self.finished(-1)

    def finished(self, code, *_):
        self.timer.stop()
        if self.file is None:
            return
        path = Path(self.file.name)
        previous = self.state
        try:
            self.samples()
            self.file.close()
            if previous == "stopping" and self.state == previous and path.stat().st_size >= 2:
                self.captured.emit(str(path))
                return
            if previous != "discarding":
                self.failed.emit("Microphone unavailable. Check the selected input and audio permissions.")
        except OSError as exc:
            self.failed.emit(str(exc))
        finally:
            self.file = None
            if self.state != "transcribing":
                path.unlink(missing_ok=True)
                self.change("idle")
