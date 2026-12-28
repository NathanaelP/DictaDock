"""Desktop permissions and shortcuts live on one asynchronous session bus."""
import asyncio
import os
import threading
import uuid
from contextlib import suppress
from PySide6.QtCore import QObject, Signal
from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus

DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
PREFIX = "org.freedesktop.portal."
SHORT = "GlobalShortcuts"
REMOTE = "RemoteDesktop"
CLIP = "Clipboard"
CLIP_LIMIT = 32 * 1024 * 1024
TEXT = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING")
KEYS = {"toggle": ("Toggle dictation", "LOGO+SHIFT+d"),
        "hold": ("Hold to talk", "LOGO+SHIFT+v"),
        "cancel": ("Cancel dictation", "LOGO+SHIFT+x")}


class Denied(RuntimeError):
    """The person said no, as opposed to the desktop failing."""


def variant(value):
    return Variant({str: "s", bool: "b", int: "u", list: "as"}[type(value)], value)


def options(**kwargs):
    return {k: variant(v) for k, v in kwargs.items()}


def value(data, key, default=None):
    return data[key].value if key in data else default


def read_pipe(fd):
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(CLIP_LIMIT + 1)
        if len(data) > CLIP_LIMIT:
            raise ValueError("Clipboard too large to restore")
        return data


def write_pipe(fd, data):
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


class Desktop(QObject):
    key = Signal(str, bool)
    event = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.pending = {}
        self.shortcuts = self.remote = None
        self.formats = None
        self.owned = False
        self.payload = {}
        self.sending = False
        self.generation = 0
        self.delivery = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def start(self):
        self.thread.start()
        self.submit(self.connect())

    def submit(self, task):
        asyncio.run_coroutine_threadsafe(self.guard(task), self.loop)

    async def guard(self, task):
        try:
            await task
        except Exception as error:
            self.event.emit("error", str(error))

    async def call(self, interface, method, signature="", args=None, path=PATH):
        reply = await asyncio.wait_for(self.bus.call(Message(
            destination=DEST, path=path, interface=PREFIX + interface, member=method,
            signature=signature, body=args or [])), 10)
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"{method}: {reply.body[0] if reply.body else reply.error_name}")
        return reply

    async def connect(self):
        self.bus = await MessageBus(negotiate_unix_fd=True).connect()
        self.bus.add_message_handler(self.signal)
        for name in ("Request", "Session", SHORT, CLIP):
            rule = f"type='signal',sender='{DEST}',interface='{PREFIX}{name}'"
            reply = await self.bus.call(Message(destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus", interface="org.freedesktop.DBus",
                member="AddMatch", signature="s", body=[rule]))
            if reply.message_type == MessageType.ERROR:
                raise RuntimeError("Desktop signal subscription denied")
        self.event.emit("connected", True)

    async def request(self, interface, method, sig="", args=(), **opts):
        token = "dd" + uuid.uuid4().hex
        sender = self.bus.unique_name[1:].replace(".", "_")
        path = f"{PATH}/request/{sender}/{token}"
        future = self.loop.create_future()
        self.pending[path] = future
        try:
            reply = await self.call(interface, method, sig + "a{sv}",
                                    [*args, options(handle_token=token, **opts)])
            if reply.body[0] != path:
                self.pending[reply.body[0]] = future
            code, data = await asyncio.wait_for(future, 120)
            if code:
                raise Denied(f"{method} was cancelled or denied by the desktop.")
            return data
        finally:
            for key in list(self.pending):
                if self.pending[key] is future:
                    del self.pending[key]

    def signal(self, msg):
        if msg.message_type != MessageType.SIGNAL:
            return
        if msg.interface == PREFIX + "Request" and msg.member == "Response":
            future = self.pending.get(msg.path)
            if future and not future.done():
                future.set_result(msg.body)
        elif msg.interface == PREFIX + "Session" and msg.member == "Closed":
            if msg.path == self.remote:
                self.remote = None
                self.payload.clear()
                self.event.emit("access", False)
            if msg.path == self.shortcuts:
                self.shortcuts = None
                self.event.emit("shortcuts_lost", True)
        elif msg.interface == PREFIX + SHORT and msg.body and msg.body[0] == self.shortcuts:
            if msg.member == "ShortcutsChanged":
                self.display_keys(msg.body[1])
            elif msg.member in ("Activated", "Deactivated"):
                self.key.emit(msg.body[1], msg.member == "Activated")
        elif msg.interface == PREFIX + CLIP and msg.body and msg.body[0] == self.remote:
            if msg.member == "SelectionTransfer":
                self.submit(self.transfer(*msg.body))
            elif msg.member == "SelectionOwnerChanged":
                props = msg.body[1]
                self.owned = value(props, "session_is_owner", False)
                self.formats = value(props, "mime_types", [])
                if not self.owned:
                    self.payload.clear()
                    self.generation += 1

    async def session(self, interface):
        data = await self.request(interface, "CreateSession", session_handle_token="s"+uuid.uuid4().hex)
        return value(data, "session_handle")

    def display_keys(self, entries):
        self.event.emit("shortcuts", {k: value(v, "trigger_description", "") for k, v in entries})

    async def bind(self, configure=False):
        if self.shortcuts and configure:
            await self.call(SHORT, "ConfigureShortcuts", "osa{sv}", [self.shortcuts, "", {}])
            return
        if self.shortcuts:
            return
        session = await self.session(SHORT)
        try:
            entries = [[key, options(description=desc, preferred_trigger=trigger)]
                       for key, (desc, trigger) in KEYS.items()]
            result = await self.request(SHORT, "BindShortcuts", "oa(sa{sv})s", [session, entries, ""])
            self.shortcuts = session
            keys = value(result, "shortcuts", [])
            self.display_keys(keys)
            # KDE may already know the actions but have no active assignments.
            # BindShortcuts then succeeds silently without opening the editor.
            if configure and not any(value(props, "trigger_description") for _, props in keys):
                await self.call(SHORT, "ConfigureShortcuts", "osa{sv}", [session, "", {}])
        except Exception:
            if self.shortcuts != session:
                await self.close_session(session)
            raise

    async def background(self, enabled):
        result = await self.request("Background", "RequestBackground", "s", [""],
                                    reason="Keep dictation shortcuts ready after login",
                                    autostart=enabled, commandline=["dictadock", "--tray"])
        self.event.emit("startup", value(result, "autostart", False))

    async def close_session(self, path):
        if path:
            with suppress(Exception):
                await self.call("Session", "Close", path=path)

    async def access(self, enabled, token=""):
        """Ask for keyboard and clipboard control, reusing an earlier grant if there is one."""
        if self.remote:
            await self.close_session(self.remote)
            self.remote = None
        self.formats = None
        self.payload.clear()
        self.owned = False
        if not enabled:
            self.event.emit("access", False)
            return
        session = None
        try:
            session = await self.session(REMOTE)
            self.remote = session
            restore = {"restore_token": token} if token else {}
            await self.request(REMOTE, "SelectDevices", "o", [session],
                               types=1, persist_mode=2, **restore)
            await self.call(CLIP, "RequestClipboard", "oa{sv}", [session, {}])
            result = await self.request(REMOTE, "Start", "os", [session, ""])
            if not value(result, "devices", 0) & 1 or not value(result, "clipboard_enabled", False):
                raise Denied("KDE did not grant keyboard and clipboard access. Use Copy.")
            # Tokens work once. Each grant returns the one to use next time.
            self.event.emit("token", value(result, "restore_token", ""))
            self.event.emit("access", True)
        except Exception as error:
            await self.close_session(session)
            self.remote = None
            self.event.emit("access", False)
            if isinstance(error, Denied):
                self.event.emit("denied", True)
            raise

    async def transfer(self, session, mime, serial):
        data = self.payload.get(mime)
        delivery = self.delivery
        success = False
        try:
            if data is not None:
                reply = await self.call(CLIP, "SelectionWrite", "ou", [session, serial])
                fd = reply.unix_fds[reply.body[0]]
                await asyncio.to_thread(write_pipe, fd, data)
                success = True
        finally:
            await self.call(CLIP, "SelectionWriteDone", "oub", [session, serial, success])
            if success and delivery and mime in TEXT:
                delivery.set()

    async def snapshot(self):
        if self.owned:
            return self.payload
        backup = {}
        total = 0
        deadline = self.loop.time() + 4
        # Before the desktop reports any formats, plain text is the safe guess.
        for mime in self.formats if self.formats is not None else TEXT:
            if "/" not in mime and mime not in TEXT:
                continue  # X11 bookkeeping targets such as TIMESTAMP
            if self.loop.time() > deadline:
                raise RuntimeError("Clipboard is too slow to preserve. Use Copy.")
            try:
                reply = await self.call(CLIP, "SelectionRead", "os", [self.remote, mime])
                fd = reply.unix_fds[reply.body[0]]
                data = await asyncio.wait_for(asyncio.to_thread(read_pipe, fd), 2)
                if data:
                    total += len(data)
                    if total > CLIP_LIMIT:
                        raise ValueError("Clipboard is too large to preserve. Use Copy.")
                    backup[mime] = data
                    if self.formats is None:
                        break
            except (OSError, RuntimeError, TimeoutError):
                continue
        if self.formats and not backup:
            raise RuntimeError("Clipboard format cannot be preserved. Use Copy.")
        return backup

    async def select(self, payload):
        self.payload = payload
        self.owned = True
        try:
            await self.call(CLIP, "SetSelection", "oa{sv}",
                            [self.remote, options(mime_types=list(payload))])
        except Exception:
            self.owned = False
            self.payload = {}
            raise

    async def paste(self, text):
        if self.sending or not self.remote:
            self.event.emit("fallback", "Use Copy to insert your transcript.")
            return
        self.sending = True
        try:
            generation = self.generation
            backup = await self.snapshot()
            if self.generation != generation or not self.remote:
                raise RuntimeError("Clipboard changed. Use Copy.")
            encoded = text.encode()
            await self.select({mime: encoded for mime in TEXT})
            try:
                await asyncio.sleep(0.12)
                if not self.owned or self.generation != generation or not self.remote:
                    raise RuntimeError("Clipboard changed. Use Copy.")
                # Ignore clipboard manager reads that happened before Ctrl+V.
                self.delivery = asyncio.Event()
                # Linux input keycodes for Left Control and V.
                pressed = []
                try:
                    for key in (29, 47):
                        pressed.append(key)
                        await self.call(REMOTE, "NotifyKeyboardKeycode", "oa{sv}iu",
                                        [self.remote, {}, key, 1])
                finally:
                    for key in reversed(pressed):
                        with suppress(Exception):
                            await self.call(REMOTE, "NotifyKeyboardKeycode", "oa{sv}iu",
                                            [self.remote, {}, key, 0])
                try:
                    await asyncio.wait_for(self.delivery.wait(), timeout=2.5)
                except TimeoutError:
                    raise RuntimeError("The editor did not request the transcript. Check the cursor and press Copy.") from None
                await asyncio.sleep(0.35)
            finally:
                self.delivery = None
                if self.owned and backup and self.generation == generation:
                    await self.select(backup)
            self.event.emit("pasted", "Paste sent • Copy is available below.")
        except Exception as error:
            self.event.emit("fallback", f"Automatic paste failed. {error}")
        finally:
            self.sending = False
