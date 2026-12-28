"""Windows desktop integration, on the Qt GUI thread."""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
import winreg

from PySide6.QtCore import Qt, QSettings, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QWidget)

KEYS = {"toggle": ("Toggle dictation", "D"),
        "hold": ("Hold to talk", "V"),
        "cancel": ("Cancel dictation", "X")}
MODIFIERS = {"Ctrl+Shift": 6, "Alt+Shift": 5, "Ctrl+Alt": 3, "Ctrl+Alt+Shift": 7}
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
user = ct.WinDLL("user32", use_last_error=True)
user.GetForegroundWindow.restype = wt.HWND
user.GetAsyncKeyState.restype = ct.c_short
user.RegisterHotKey.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
user.UnregisterHotKey.argtypes = [wt.HWND, ct.c_int]


class Keyboard(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class Payload(ct.Union):
    # The largest member of the Win64 INPUT union is a 32-byte MOUSEINPUT.
    _fields_ = [("keyboard", Keyboard), ("padding", ct.c_byte * 32)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("payload", Payload)]


def send_paste():
    events = (Input * 4)()
    for entry, (vk, flags) in zip(events, [(17, 0), (86, 0), (86, 2), (17, 2)]):
        entry.kind = 1  # INPUT_KEYBOARD
        entry.payload.keyboard = Keyboard(vk, 0, flags, 0, 0)
    return user.SendInput(4, events, ct.sizeof(Input)) == 4


def pressed(vk):
    return bool(user.GetAsyncKeyState(vk) & 0x8000)


class Desktop(QWidget):
    event = Signal(str, object)
    key = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self.settings = QSettings("DictaDock", "DictaDock")
        self.active = {}
        self.release = QTimer(self, interval=20)
        self.release.timeout.connect(self.check_hold)
        self.setAttribute(Qt.WA_DontShowOnScreen)
        self.handle = int(self.winId())
        QApplication.instance().aboutToQuit.connect(self.unbind)

    def start(self):
        self.event.emit("connected", True)

    def submit(self, task):
        QTimer.singleShot(0, self, task)

    def access(self, enabled, token):
        return lambda: self.event.emit("access", enabled)

    def background(self, enabled):
        def update():
            try:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
                    if enabled:
                        cmd = subprocess.list2cmdline([sys.executable, str(Path(__file__).with_name("main.py")), "--tray"])
                        winreg.SetValueEx(key, "DictaDock", 0, winreg.REG_SZ, cmd)
                    else:
                        try:
                            winreg.DeleteValue(key, "DictaDock")
                        except FileNotFoundError:
                            pass
                self.event.emit("startup", enabled)
            except OSError as error:
                self.event.emit("error", str(error))
        return update

    def shortcut(self, name):
        return self.settings.value("keys/" + name, "Ctrl+Shift+" + KEYS[name][1])

    def configure(self, parent):
        dialog = QDialog(parent)
        dialog.setWindowTitle("Global shortcuts")
        form = QFormLayout(dialog)
        rows = {}
        for name, (description, _) in KEYS.items():
            mods, letter = self.shortcut(name).rsplit("+", 1)
            modifier, key = QComboBox(), QComboBox()
            modifier.addItems(list(MODIFIERS))
            modifier.setCurrentText(mods)
            key.addItems(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"))
            key.setCurrentText(letter)
            rows[name] = modifier, key
            form.addRow(description, modifier)
            form.addRow("Key", key)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            choices = {name: mod.currentText() + "+" + key.currentText()
                       for name, (mod, key) in rows.items()}
            if len(set(choices.values())) != len(choices):
                self.event.emit("error", "Choose different shortcuts for each action.")
                return
            for name, value in choices.items():
                self.settings.setValue("keys/" + name, value)
            self.register()

    def unbind(self):
        self.release.stop()
        for ident in self.active:
            user.UnregisterHotKey(self.handle, ident)
        self.active.clear()

    def bind(self):
        return self.register

    def register(self):
        self.unbind()
        assigned = {}
        for ident, name in enumerate(KEYS, 1):
            shortcut = self.shortcut(name)
            mods, letter = shortcut.rsplit("+", 1)
            if user.RegisterHotKey(self.handle, ident, MODIFIERS[mods] | 0x4000, ord(letter)):
                self.active[ident] = name
                assigned[name] = shortcut
        self.event.emit("shortcuts", assigned)

    def nativeEvent(self, kind, message):
        msg = wt.MSG.from_address(int(message))
        if msg.message == 0x0312 and msg.wParam in self.active:  # WM_HOTKEY
            name = self.active[msg.wParam]
            self.key.emit(name, True)
            if name == "hold":
                self.held = msg.lParam >> 16
                self.release.start()
            return True, 0
        return False, 0

    def check_hold(self):
        if not pressed(self.held):
            self.release.stop()
            self.key.emit("hold", False)

    def paste(self, text):
        target = user.GetForegroundWindow()

        def insert(attempt=0):
            if not target or target != user.GetForegroundWindow() or QApplication.activeWindow():
                self.event.emit("fallback", "Focus changed. Use Copy to insert your transcript.")
                return
            if any(pressed(k) for k in (16, 17, 18, 91, 92)):
                if attempt < 40:
                    QTimer.singleShot(40, self, lambda: insert(attempt + 1))
                else:
                    self.event.emit("fallback", "Release the shortcut keys and use Copy.")
                return
            clipboard = QApplication.clipboard()
            item = clipboard.mimeData()
            if item and item.formats() and not item.hasText():
                self.event.emit("fallback", "Clipboard contains non-text data. Use Copy to replace it.")
                return
            old = clipboard.text()
            clipboard.setText(text)
            sequence = user.GetClipboardSequenceNumber()
            sent = clipboard.ownsClipboard() and target == user.GetForegroundWindow() and send_paste()

            def restore():
                if user.GetClipboardSequenceNumber() == sequence and clipboard.ownsClipboard():
                    if old:
                        clipboard.setText(old)
                    else:
                        clipboard.clear()
                if sent:
                    self.event.emit("pasted", "Paste sent. Copy is available below.")
                else:
                    self.event.emit("fallback", "Windows blocked insertion. Use Copy.")
            QTimer.singleShot(500 if sent else 0, self, restore)
        return insert


def run_single(app, name, factory, cleanup):
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(name):
        peer = QLocalSocket()
        peer.connectToServer(name)
        return 0 if peer.waitForConnected(1000) else 1
    cleanup()
    window = factory()

    def reopen():
        server.nextPendingConnection().deleteLater()
        window.present()

    server.newConnection.connect(reopen)
    app.aboutToQuit.connect(window.quit)
    if "--tray" not in sys.argv or not window.tray.isSystemTrayAvailable():
        window.present()
    return app.exec()
