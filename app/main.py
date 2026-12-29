"""DictaDock desktop client. The UI owns the microphone and all app state."""
import json
import os
from pathlib import Path
import socket
import shutil
import sys

from PySide6.QtCore import (Qt, QProcess, QSettings, QSocketNotifier,
                            QStandardPaths, QLocale, QRectF)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QWidget, QMainWindow, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QComboBox, QMenu, QSystemTrayIcon, QPlainTextEdit, QFileDialog,
    QMessageBox, QProgressBar, QTabWidget, QFrame, QFormLayout, QSizePolicy,
)
from engine import MODELS, BASE, TINY, TINY_LANGS
from recorder import Recorder, devices
WINDOWS = sys.platform == "win32"
if WINDOWS:
    from windows_desktop import Desktop, KEYS, run_single
else:
    import fcntl
    from portals import Desktop, KEYS

APP_ID = "io.github.NathanaelP.DictaDock"
ROOT = Path(__file__).resolve().parent
TITLE = "DictaDock"
LEVELS = 8
STYLE = """
QWidget {background:#111922;color:#eff4fa;font-size:14px;}
QLabel {background:transparent;}
QLabel#title {font-size:23px;font-weight:700;}
QLabel#muted {color:#aabed0;font-size:13px;}
QLabel#status {color:#70dfc2;font-weight:600;}
QTabWidget::pane {border:0px;}
QTabBar::tab {background:#111922;padding:12px 17px;color:#aabed0;border-bottom:2px solid #263544;}
QTabBar::tab:selected {color:#7ce8c9;border-color:#64dbb9;}
QFrame#card {background:#1b2835;border-radius:16px;}
QPushButton,QComboBox {background:#263849;border:1px solid #374c60;border-radius:9px;padding:9px 13px;}
QPushButton:hover,QComboBox:hover {background:#33495d;}
QPushButton:disabled,QComboBox:disabled {color:#8998a5;background:#1e2a36;}
QPushButton#primary {background:#70e0be;color:#102920;font-weight:bold;border:none;padding:13px 17px;}
QPushButton#primary:hover {background:#99f2d6;}
QPushButton#stop {background:#ff9284;color:#301310;font-weight:bold;padding:13px 17px;}
QPlainTextEdit {background:#17232f;border:1px solid #34485c;border-radius:12px;padding:9px;
                 selection-background-color:#236756;font-size:16px;}
QProgressBar {border:0;background:#354758;border-radius:4px;}
QProgressBar::chunk {background:#70e0be;border-radius:4px;}
QMenu::item {padding:7px 18px;}
QMenu::item:selected,QAbstractItemView::item:selected {background:#27534c;}
QCheckBox {spacing:9px;}
QCheckBox::indicator {width:17px;height:17px;border-radius:5px;border:1px solid #6c8397;}
QCheckBox::indicator:checked {background:#70e0be;border-color:#70e0be;}
QToolTip {background:#223241;color:#fff;}
"""


def label(text, name="muted"):
    widget = QLabel(text, objectName=name)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    return widget


def button(title, slot, name=""):
    widget = QPushButton(title, objectName=name)
    widget.clicked.connect(slot)
    return widget


def row(*items):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return layout


def timecode(seconds):
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def language_label(code):
    if code == "en":
        return "English"
    if code == "pt":
        return "Português (Brasil)"
    if code == "auto":
        return "Detect automatically"
    name = QLocale(code).nativeLanguageName()
    return name[:1].upper() + name[1:] if name and name != "C" else code


def live_icon(level):
    """Tray icon while recording: a red dot beside a bar that follows the microphone."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#ff6f61"))
    painter.drawEllipse(QRectF(2, 14, 36, 36))
    painter.setBrush(QColor("#5a6f82"))
    painter.drawRoundedRect(QRectF(46, 4, 14, 56), 6, 6)
    height = 56 * level / LEVELS
    painter.setBrush(QColor("#70e0be"))
    painter.drawRoundedRect(QRectF(46, 60 - height, 14, height), 6, 6)
    painter.end()
    return QIcon(pixmap)


class Window(QMainWindow):
    def __init__(self, offline=False):
        super().__init__()
        self.settings = QSettings("DictaDock", "DictaDock")
        self.setStyleSheet(STYLE)
        self.setWindowTitle(TITLE)
        self.setWindowIcon(QIcon(str(ROOT / "icon.svg")))
        self.setMinimumWidth(540)
        self.resize(575, 610)
        self.desktop = Desktop()
        self.desktop.event.connect(self.portal_event)
        self.desktop.key.connect(self.hotkey)
        self.rec = Recorder()
        self.rec.changed.connect(self.state)
        self.rec.level.connect(self.level)
        self.rec.failed.connect(self.problem)
        self.rec.captured.connect(self.decode)
        self.job = QProcess(self)
        self.job.finished.connect(self.done)
        self.job.errorOccurred.connect(self.job_error)
        self.job_kind = ""
        self.rust_job = False
        self.recording_key = None
        self.audio_path = None
        self.pasting = False
        self.enabled_paste = False
        self.shown_level = None
        self.live_icons = [live_icon(step) for step in range(LEVELS + 1)]
        self.bound = {}
        self.quitting = False
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.dictation_page()
        self.model_page()
        self.settings_page()
        self.make_tray()
        self.load_models(self.settings.value("model", "base"))
        self.state("idle")
        self.key_hint()
        if offline:
            self.mic.addItem("System default", "")
        else:
            self.refresh_mics()
            self.desktop.start()

    def page(self, title):
        widget = QWidget()
        self.tabs.addTab(widget, title)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        return layout

    def dictation_page(self):
        layout = self.page("Dictation")
        self.status = label("Ready", "status")
        layout.addLayout(row(label(TITLE, "title"), None, self.status))
        card = QFrame(objectName="card")
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(14)
        self.elapsed = label("00:00", "title")
        self.meter = QProgressBar(textVisible=False, maximum=100, value=0)
        self.meter.setFixedHeight(9)
        self.meter.setAccessibleName("Microphone level")
        box.addLayout(row(self.elapsed, self.meter))
        self.record = button("Start recording", lambda: self.toggle("window"), "primary")
        self.cancel = button("Cancel", self.abort)
        box.addLayout(row(self.record, self.cancel))
        self.hint = label("Set up a global shortcut in Settings to dictate in other apps.")
        box.addWidget(self.hint)
        layout.addWidget(card)
        self.setup = button("Enable automatic paste…", self.setup_paste)
        self.setup.setEnabled(False)
        layout.addWidget(self.setup)
        self.current = label("")
        layout.addWidget(self.current)
        self.output = QPlainTextEdit()
        self.output.setPlaceholderText("Your latest transcript will appear here.")
        self.output.setAccessibleName("Last transcript")
        self.output.setReadOnly(True)
        layout.addWidget(self.output, 1)
        self.copy = button("Copy", self.copy_text)
        self.copy.setEnabled(False)
        self.clear = button("Clear", self.output.clear)
        self.output.textChanged.connect(lambda: self.copy.setEnabled(bool(self.output.toPlainText())))
        layout.addLayout(row(label("Offline  •  Audio deleted after use"), None, self.clear, self.copy))

    def model_page(self):
        layout = self.page("Models")
        layout.addWidget(label("Speech models", "title"))
        self.models = QComboBox()
        self.models.setAccessibleName("Speech model to test or select")
        self.models.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.models.currentIndexChanged.connect(self.model_info)
        layout.addWidget(self.models)
        self.info = label("")
        layout.addWidget(self.info)
        self.test = button("Test", lambda: self.worker("test", self.model_dir()))
        self.select = button("Select", self.activate, "primary")
        self.remove = button("Remove", self.remove_model)
        layout.addLayout(row(self.test, self.select, None, self.remove))
        self.feedback = label("Whisper Base and TinyASR are ready offline.", "status")
        layout.addWidget(self.feedback)
        layout.addStretch()
        layout.addWidget(label("Import a trusted local model", "title"))
        layout.addWidget(label("TinyASR  •  One .tzf or .tzf.gz speech pack. Choose a language in Settings."))
        layout.addWidget(label("faster-whisper  •  CTranslate2 folder with model.bin, config.json and tokenizer.json."))
        layout.addWidget(label("Needle Whistle  •  A .cact file containing speech recognition."))
        layout.addWidget(label("Unsupported: .gguf, .pt, .safetensors, standalone ONNX, ZIP and translation-only models."))
        self.tiny = button("TinyASR pack…", lambda: self.import_model("tiny"))
        self.folder = button("Whisper folder…", lambda: self.import_model("folder"))
        self.file = button("Whistle file…", lambda: self.import_model("whistle"))
        layout.addLayout(row(self.tiny, self.folder, self.file))

    def settings_page(self):
        layout = self.page("Settings")
        layout.addWidget(label("Input", "title"))
        self.mic = QComboBox()
        self.mic.activated.connect(self.mic_changed)
        self.language = QComboBox()
        self.language.activated.connect(self.language_chosen)
        self.mode = QComboBox()
        self.mode.addItem("Press to start and stop", "toggle")
        self.mode.addItem("Hold to talk", "hold")
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.settings.value("mode", "toggle"))))
        self.mode.activated.connect(self.mode_changed)
        self.refresh = button("Refresh", self.refresh_mics)
        self.mic.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.mic.setMinimumWidth(155)
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.addRow("Microphone", row(self.mic, self.refresh))
        form.addRow("Language", self.language)
        form.addRow("Recording", self.mode)
        layout.addLayout(form)
        self.keys = label("No global shortcut connected yet.")
        layout.addWidget(self.keys)
        self.configure = button("Set up global shortcuts…", self.configure_keys)
        layout.addWidget(self.configure)
        self.automatic = QCheckBox("Automatically paste into the focused app")
        self.automatic.clicked.connect(self.permission)
        self.startup = QCheckBox("Start at login")
        self.startup.setChecked(self.settings.value("startup", False, bool))
        self.startup.clicked.connect(lambda enabled: self.desktop.submit(self.desktop.background(enabled)))
        layout.addWidget(self.automatic)
        if WINDOWS:
            layout.addWidget(label("Automatic paste uses Ctrl+V. Keep the cursor in your document until insertion finishes."))
        else:
            layout.addWidget(label("KDE asks for keyboard and clipboard control for automatic paste. You can copy the last transcript at any time."))
        if WINDOWS and os.environ.get("DICTADOCK_MSIX") == "1":
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            layout.addWidget(button("Manage startup in Windows Settings…",
                                    lambda: QDesktopServices.openUrl(QUrl("ms-settings:startupapps"))))
        else:
            layout.addWidget(self.startup)
        self.notice = label("Waiting for the desktop…", "status")
        layout.addWidget(self.notice)
        layout.addStretch()
        self.configure.setEnabled(False)
        self.automatic.setEnabled(False)
        self.startup.setEnabled(False)

    def make_tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.menu = QMenu()
        self.menu.addAction("Open DictaDock", self.present)
        self.tray_toggle = self.menu.addAction("Start recording", lambda: self.toggle("tray"))
        self.tray_cancel = self.menu.addAction("Cancel", self.abort)
        self.menu.addSeparator()
        self.menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_click)
        self.tray.show()

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.present()

    def present(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.quitting or not self.tray.isSystemTrayAvailable():
            self.quit()
            event.accept()
        else:
            event.ignore()
            self.hide()

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        self.rec.cancel()
        self.rec.proc.waitForFinished(1000)
        self.job.kill()
        self.job.waitForFinished(1500)
        self.cleanup()
        self.tray.hide()
        QApplication.quit()

    def refresh_mics(self):
        self.mic.clear()
        for name, device in devices():
            self.mic.addItem(name, device)
        self.mic.setCurrentIndex(max(0, self.mic.findData(self.settings.value("mic", ""))))

        self.show_current()

    def mic_changed(self):
        self.settings.setValue("mic", self.mic.currentData())
        self.show_current()

    def load_models(self, selected):
        self.models.blockSignals(True)
        self.models.clear()
        self.models.addItem("Whisper Base   ·   Included", "base")
        self.details = {"base": ("Whisper Base", (ROOT / "languages.txt").read_text().split())}
        self.models.addItem("TinyASR   ·   Included", "tiny")
        self.details["tiny"] = ("TinyASR", TINY_LANGS)
        for folder in sorted(MODELS.glob("*/info.json")):
            try:
                data = json.loads(folder.read_text())
                key = folder.parent.name
                if (key in ("base", "tiny") or not isinstance(data["name"], str)
                        or not isinstance(data["languages"], list) or not data["languages"]
                        or not all(isinstance(code, str) and code for code in data["languages"])):
                    continue
                self.details[key] = data["name"], data["languages"]
                self.models.addItem(data["name"], key)
            except (KeyError, OSError, ValueError):
                continue
        self.models.setCurrentIndex(max(0, self.models.findData(selected)))
        self.models.blockSignals(False)
        self.model_info()
        self.update_languages()

    def model_dir(self, key=None):
        key = key or self.models.currentData()
        if key == "tiny":
            return TINY
        return BASE if key == "base" else MODELS / key

    def is_tiny(self, key):
        return key == "tiny" or (self.model_dir(key)/"model.tzf").is_file()

    def model_info(self):
        key = self.models.currentData()
        directory = self.model_dir()
        try:
            size = sum(f.stat().st_size for f in directory.iterdir() if f.is_file())
        except OSError:
            size = 0
        langs = self.details[key][1]
        engine = "Needle Whistle" if (directory / "whistle.cact").exists() else "faster-whisper"
        if self.is_tiny(key):
            engine = "TinyASR"
        summary = ", ".join(map(language_label, langs)) if len(langs) < 9 else f"{len(langs)} languages"
        active = self.settings.value("model", "base") == key
        self.info.setText(f"{engine}   •   {size/1048576:.1f} MiB   •   {summary}")
        self.select.setEnabled(not active)
        self.select.setText("Selected" if active else "Select")
        self.remove.setEnabled(key not in ("base", "tiny"))
        self.feedback.setText("Selected for dictation." if active else
                              "Select runs an offline test before switching models.")
        self.tested = None

    def activate(self):
        if self.tested != self.models.currentData():
            self.worker("select", self.model_dir())
            return
        selected = self.tested
        self.settings.setValue("model", selected)
        self.update_languages()
        self.model_info()
        self.feedback.setText(f"Now using {self.details[selected][0]} · {self.language.currentText()}.")

    def update_languages(self):
        key = self.settings.value("model", "base")
        if key not in self.details:
            key = "base"
            self.settings.setValue("model", key)
        name, languages = self.details[key]
        self.language.clear()
        items = list(dict.fromkeys(["en", "pt", "auto"] + sorted(languages, key=language_label)))
        for item in items:
            if item in languages or (item == "auto" and not self.is_tiny(key)):
                self.language.addItem(language_label(item), item)
        self.language.setCurrentIndex(max(0, self.language.findData(self.settings.value("lang", "en"))))
        self.show_current()

    def language_chosen(self):
        # Only a deliberate choice is saved, so trying a model without your
        # language does not forget it.
        self.settings.setValue("lang", self.language.currentData())
        self.show_current()

    def show_current(self):
        key = self.settings.value("model", "base")
        self.current.setText(f"{self.details[key][0]}   •   {self.language.currentText()}   •   {self.mic.currentText() or 'System default'}")

    def import_model(self, kind):
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(self, "Import faster-whisper")
        else:
            pattern = "TinyASR (*.tzf *.tzf.gz)" if kind == "tiny" else "Whistle (*.cact)"
            path = QFileDialog.getOpenFileName(self, "Import speech model", "", pattern + ";;All files (*)")[0]
        if path:
            self.worker("import", path)

    def remove_model(self):
        key = self.models.currentData()
        if key in ("base", "tiny") or QMessageBox.question(self, "Remove model", "Remove this imported copy?") != QMessageBox.Yes:
            return
        if self.settings.value("model") == key:
            self.settings.setValue("model", "base")
        try:
            shutil.rmtree(self.model_dir())
        except OSError as exc:
            self.feedback.setText(str(exc))
        self.load_models(self.settings.value("model", "base"))

    def configure_keys(self):
        if WINDOWS:
            self.desktop.configure(self)
            return
        self.notice.setText("Choose an unused key in KDE. Check that Toggle dictation has a binding.")
        self.desktop.submit(self.desktop.bind(True))

    def mode_changed(self):
        self.settings.setValue("mode", self.mode.currentData())
        self.key_hint()

    def setup_paste(self):
        self.tabs.setCurrentIndex(2)
        if not self.enabled_paste:
            self.permission(True)
        else:
            self.configure_keys()

    def key_hint(self):
        assigned = self.bound.get(self.mode.currentData())
        self.setup.setVisible(not self.enabled_paste or not assigned)
        self.setup.setEnabled(self.automatic.isEnabled() and self.rec.state == "idle")
        self.setup.setText("Enable automatic paste…" if not self.enabled_paste else "Assign a dictation shortcut…")
        if not self.enabled_paste:
            self.hint.setText("Manual copy is on. Enable automatic paste to dictate directly into another app.")
            return
        if assigned:
            if self.mode.currentData() == "hold":
                self.hint.setText(f"Hold {assigned} to talk. Release to paste.")
            else:
                self.hint.setText(f"Press {assigned} to start, then press it again to paste.")
        else:
            self.hint.setText("Use Stop and paste to return to your document, or assign a shortcut.")

    def permission(self, enabled):
        self.automatic.setEnabled(False)
        self.setup.setEnabled(False)
        self.notice.setText("Waiting for the desktop…")
        if not enabled:
            self.enabled_paste = False
            self.settings.setValue("paste", False)
            self.settings.remove("paste_token")
            self.settings.sync()
        self.desktop.submit(self.desktop.access(enabled, self.settings.value("paste_token", "")))

    def portal_event(self, kind, data):
        if kind == "connected":
            for w in (self.configure, self.automatic, self.startup):
                w.setEnabled(True)
            self.notice.setText("Ready for desktop setup.")
            self.key_hint()
            if self.settings.value("bound", WINDOWS, bool):
                self.desktop.submit(self.desktop.bind())
            if self.settings.value("paste", WINDOWS, bool):
                self.permission(True)
        elif kind == "shortcuts":
            self.bound = data
            self.settings.setValue("bound", bool(data))
            self.settings.sync()
            self.keys.setText("\n".join(f"{desc}    {data.get(key) or 'Unassigned'}"
                                         for key, (desc, _) in KEYS.items()))
            self.configure.setText("Change shortcuts…" if data else "Set up global shortcuts…")
            self.notice.setText("Assign the keys marked Unassigned in Settings." if any(not data.get(k) for k in KEYS) else "Shortcuts ready.")
            self.key_hint()
        elif kind == "shortcuts_lost":
            # Keep "bound" saved so the next launch registers the keys again.
            self.bound = {}
            self.configure.setText("Reconnect shortcuts…")
            self.notice.setText("KDE closed the shortcut session. Reconnect to use your keys.")
            self.key_hint()
        elif kind == "denied":
            # Do not ask again at every launch. The checkbox asks again.
            self.settings.setValue("paste", False)
            self.settings.remove("paste_token")
        elif kind == "token":
            self.settings.setValue("paste_token", data)
            self.settings.sync()
        elif kind == "startup":
            self.startup.setChecked(data)
            self.settings.setValue("startup", data)
            self.notice.setText("Login preference saved.")
        elif kind == "access":
            self.enabled_paste = data
            if data:
                self.settings.setValue("paste", True)
            self.settings.sync()
            self.automatic.setChecked(data)
            self.automatic.setEnabled(True)
            self.notice.setText("Automatic paste enabled." if data else "Manual copy enabled.")
            self.key_hint()
            if data and not self.bound.get(self.mode.currentData()):
                self.notice.setText("Automatic paste enabled. Assign a shortcut above or use Stop and paste.")
        elif kind == "error":
            self.startup.setChecked(self.settings.value("startup", False, bool))
            self.notice.setText(data)
            self.problem(data)
        elif kind in ("pasted", "fallback"):
            self.pasting = False
            self.rec.change("idle")
            self.hint.setText(data)
            if kind == "fallback":
                self.present()
                self.tabs.setCurrentIndex(0)

    def hotkey(self, key, down):
        if key == "cancel" and down:
            self.abort()
        elif key == "hold" and self.mode.currentData() == "hold":
            if down and self.rec.state == "idle":
                self.toggle("hold")
            elif not down and self.recording_key == "hold":
                self.rec.stop()
        elif key == "toggle" and down and self.mode.currentData() == "toggle":
            self.toggle("toggle")

    def toggle(self, origin="manual"):
        if self.rec.state == "recording":
            if self.enabled_paste and self.isActiveWindow() and origin == "window":
                self.showMinimized()
            self.rec.stop()
        elif self.rec.state == "idle":
            self.recording_key = origin
            self.rec.start(self.mic.currentData())

    def level(self, seconds, peak):
        self.elapsed.setText(timecode(seconds))
        self.meter.setValue(peak)
        step = round(peak * LEVELS / 100)
        if self.rec.state == "recording" and step != self.shown_level:
            self.shown_level = step
            self.tray.setIcon(self.live_icons[step])
        self.tray.setToolTip("Recording • " + timecode(seconds))

    def state(self, mode):
        ready = mode == "idle"
        live = mode == "recording"
        status = {"idle":"Ready", "recording":"Recording", "stopping":"Stopping…",
                  "discarding":"Cancelled", "transcribing":"Transcribing…",
                  "working":"Testing model…", "pasting":"Inserting…"}[mode]
        self.status.setText(status)
        self.tray.setToolTip(TITLE + " • " + status)
        self.shown_level = 0 if live else None
        self.tray.setIcon(self.live_icons[0] if live else self.windowIcon())
        self.record.setObjectName("stop" if live else "primary")
        self.record.style().unpolish(self.record)
        self.record.style().polish(self.record)
        self.setup.setEnabled(ready and self.automatic.isEnabled())
        self.record.setText(("Stop and paste" if self.enabled_paste else "Stop recording") if live else "Start recording")
        self.tray_toggle.setText(self.record.text())
        for w in (self.record, self.tray_toggle):
            w.setEnabled(ready or live)
        for w in (self.cancel, self.tray_cancel):
            w.setEnabled(live or mode in ("transcribing", "stopping"))
        for i in (1, 2):
            self.tabs.setTabEnabled(i, ready)
        if live:
            self.elapsed.setText("00:00")
            self.key_hint()
            if self.enabled_paste and self.recording_key == "window":
                self.hint.setText("Stop and paste minimizes DictaDock. Keep the cursor in your document.")
            self.tray.showMessage(TITLE, "Recording • " + self.hint.text(), self.windowIcon(), 2000)
        if not live:
            self.meter.setValue(0)
        if mode == "transcribing":
            self.tray.showMessage(TITLE, status, self.windowIcon(), 1500)

    def abort(self):
        if self.rec.state == "transcribing":
            self.job_kind = "cancel"
            self.job.kill()
        elif self.rec.state in ("recording", "stopping"):
            self.rec.cancel()
        else:
            return
        self.hint.setText("Cancelled. Recording discarded.")

    def decode(self, audio):
        self.audio_path = Path(audio)
        self.worker("transcribe", self.model_dir(self.settings.value("model", "base")),
                    audio, self.language.currentData())

    def worker(self, action, path, *args):
        self.job_kind = action
        self.tested = None
        if action == "transcribe":
            self.rec.change("transcribing")
        else:
            self.rec.change("working")
            self.feedback.setText("Checking model locally…")
        cmd = "test" if action == "select" else action
        executable = str(Path(sys.executable).with_name("python.exe")) if WINDOWS else sys.executable
        # Start Rust directly so Cancel terminates inference, including on Windows.
        self.rust_job = action == "transcribe" and self.is_tiny(self.settings.value("model", "base"))
        if self.rust_job:
            from engine import TinyASR
            binary, *files = TinyASR(path, check=False).command
            self.job.start(str(binary), [str(f) for f in files + list(args)])
        else:
            self.job.start(executable, [str(ROOT/"engine.py"), cmd, str(path), *args])

    def cleanup(self):
        if self.audio_path:
            self.audio_path.unlink(missing_ok=True)
            self.audio_path = None

    def job_error(self, error):
        if error == QProcess.FailedToStart:
            self.done(-1)

    def done(self, code, *_):
        self.cleanup()
        action, self.job_kind = self.job_kind, ""
        self.rec.change("idle")
        if action == "cancel" or self.quitting:
            self.job.readAllStandardOutput()
            return
        try:
            output = bytes(self.job.readAllStandardOutput())
            stderr = bytes(self.job.readAllStandardError()) if self.job.isOpen() else b""
            if self.rust_job:
                if code:
                    raise ValueError(stderr.decode(errors='replace').strip() if code == 1 and stderr else
                                     "TinyASR stopped. Check available memory or switch to Whisper Base.")
                result = {"result": output.decode("utf-8").strip()}
            else:
                result = json.loads(output)
            if code or "error" in result:
                raise ValueError(result.get("error", "Model failed. Try Whisper Base."))
            data = result["result"]
        except (KeyError, ValueError) as exc:
            if isinstance(exc, json.JSONDecodeError):
                message = ("Transcription stopped. Try Whisper Base or a shorter recording."
                           if action == "transcribe" else
                           "Model validation stopped. Check for a damaged download or low memory.")
            else:
                message = str(exc)
            self.problem(message)
            return
        if action == "import":
            self.load_models(data)
            self.tested = data
            self.feedback.setText("Offline test passed. Choose Select to start using this copy.")
        elif action in ("test", "select"):
            self.tested = self.models.currentData()
            if action == "select":
                self.activate()
            else:
                self.feedback.setText("Model loaded and passed the offline audio test.")
        elif not data:
            self.problem("No speech detected. Check the microphone, speak clearly and try again. "
                         "If TinyASR misses your voice, try Whisper Base.")
        else:
            self.output.setPlainText(data)
            if self.enabled_paste and not self.isActiveWindow() and not QApplication.activeModalWidget():
                self.pasting = True
                self.rec.change("pasting")
                self.desktop.submit(self.desktop.paste(data))
            else:
                if self.enabled_paste:
                    self.hint.setText("DictaDock has focus. Use Copy or dictate with your cursor in a document.")
                else:
                    self.hint.setText("Manual copy is on. Enable automatic paste above or choose Copy.")
                self.tabs.setCurrentIndex(0)
                if self.recording_key in ("toggle", "hold", "tray") and not self.isActiveWindow():
                    self.tray.showMessage(TITLE, "Transcript ready in DictaDock. Automatic paste is off.",
                                          self.windowIcon(), 4000)
                else:
                    self.present()

    def copy_text(self):
        QApplication.clipboard().setText(self.output.toPlainText())
        self.hint.setText("Copied. Press Ctrl+V in your document.")

    def problem(self, message):
        self.hint.setText(message)
        self.feedback.setText(message)
        self.tray.showMessage(TITLE, message, QSystemTrayIcon.Warning, 5000)


def claim(directory):
    """Hold a kernel lock for the life of the process.

    Flatpak gives every launch its own process IDs, so PID-based lock files
    cannot tell whether the first copy is still running.
    """
    handle = open(directory / (APP_ID + ".lock"), "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def discard_partial_imports():
    # A quit during an import can leave its working copy behind.
    for stale in MODELS.glob("tmp*"):
        shutil.rmtree(stale, ignore_errors=True)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    if WINDOWS:
        return run_single(app, APP_ID, Window, discard_partial_imports)
    runtime = Path(QStandardPaths.writableLocation(QStandardPaths.RuntimeLocation))
    lock = claim(runtime)
    address = str(runtime / APP_ID)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        if lock is None:
            server.settimeout(1)
            try:
                server.connect(address)
            except OSError:
                return 1
            return 0
        Path(address).unlink(missing_ok=True)
        server.bind(address)
        server.listen(4)
        notifier = QSocketNotifier(server.fileno(), QSocketNotifier.Read)
        discard_partial_imports()
        window = Window()

        def reopen():
            peer, _ = server.accept()
            peer.close()
            window.present()

        notifier.activated.connect(reopen)
        app.aboutToQuit.connect(window.quit)
        if "--tray" not in sys.argv or not window.tray.isSystemTrayAvailable():
            window.show()
        return app.exec()


if __name__ == "__main__":
    sys.exit(main())
