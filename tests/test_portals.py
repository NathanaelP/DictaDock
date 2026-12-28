"""Paste and permission logic against a stand-in for KDE's portals."""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from dbus_next import Variant

import portals


class Fake(portals.Desktop):
    def __init__(self, clipboard=None, grant=3):
        super().__init__()
        self.loop.close()
        self.loop = asyncio.get_running_loop()
        self.clipboard = clipboard or {}
        self.formats = list(self.clipboard)
        self.grant = grant
        self.calls = []
        self.events = []
        self.selections = []
        self.event.connect(lambda kind, data: self.events.append((kind, data)))

    async def session(self, interface):
        return "/session"

    async def request(self, interface, method, sig="", args=(), **opts):
        self.calls.append((method, opts))
        if method == "Start":
            if self.grant is None:
                raise portals.Denied("Start was cancelled or denied by the desktop.")
            return {"devices": Variant("u", self.grant), "clipboard_enabled": Variant("b", True),
                    "restore_token": Variant("s", "next")}
        return {}

    async def call(self, interface, method, signature="", args=None, path=portals.PATH):
        self.calls.append((method, args))
        if method == "SelectionRead":
            read, write = os.pipe()
            os.write(write, self.clipboard[args[1]])
            os.close(write)
            return SimpleNamespace(unix_fds=[read], body=[0])
        if method == "NotifyKeyboardKeycode" and args[2:] == [47, 1]:
            self.delivery.set()
        if method == "SetSelection":
            self.selections.append(dict(self.payload))

    def named(self, name):
        return [args for method, args in self.calls if method == name]


class Shortcuts(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_setup_opens_editor_if_kde_left_every_key_blank(self):
        desktop = Fake()
        await desktop.bind(True)
        self.assertEqual(desktop.named("ConfigureShortcuts"), [["/session", "", {}]])

    async def test_background_reconnect_never_opens_settings(self):
        desktop = Fake()
        await desktop.bind()
        self.assertFalse(desktop.named("ConfigureShortcuts"))


class Access(unittest.IsolatedAsyncioTestCase):
    async def test_first_grant_is_kept_for_next_time(self):
        desktop = Fake()
        await desktop.access(True)
        self.assertEqual(desktop.named("SelectDevices"), [{"types": 1, "persist_mode": 2}])
        self.assertEqual(desktop.events, [("token", "next"), ("access", True)])

    async def test_saved_grant_is_reused(self):
        desktop = Fake()
        await desktop.access(True, "saved")
        self.assertEqual(desktop.named("SelectDevices")[0]["restore_token"], "saved")

    async def test_refusal(self):
        for grant in (None, 0):
            desktop = Fake(grant=grant)
            with self.assertRaises(portals.Denied):
                await desktop.access(True)
            self.assertEqual(desktop.events, [("access", False), ("denied", True)])
            self.assertIsNone(desktop.remote)


@mock.patch.object(portals.asyncio, "sleep", mock.AsyncMock())
class Paste(unittest.IsolatedAsyncioTestCase):
    async def paste(self, clipboard, text="Olá, ônibus"):
        desktop = Fake(clipboard)
        desktop.remote = "/session"
        await desktop.paste(text)
        return desktop

    async def test_accents_are_pasted_and_every_format_comes_back(self):
        before = {"text/uri-list": b"file:///tmp/a", "text/plain": b"/tmp/a",
                  "application/x-kde-cutselection": b"0", "image/png": b"\x89PNG"}
        desktop = await self.paste(before)
        pasted, restored = desktop.selections
        self.assertEqual(pasted["text/plain;charset=utf-8"].decode(), "Olá, ônibus")
        self.assertEqual(restored, before)
        self.assertEqual([args[2:] for args in desktop.named("NotifyKeyboardKeycode")],
                         [[29, 1], [47, 1], [47, 0], [29, 0]])
        self.assertEqual(desktop.events[-1][0], "pasted")

    async def test_clipboard_too_large_to_keep_is_left_alone(self):
        with mock.patch.object(portals, "CLIP_LIMIT", 8):
            desktop = await self.paste({"text/plain": b"x" * 9})
            split = await self.paste({"text/plain": b"x" * 6, "text/html": b"x" * 6})
        for result in (desktop, split):
            self.assertEqual(result.selections, [])
            self.assertEqual(result.events[-1][0], "fallback")

    async def test_keys_are_released_when_typing_fails(self):
        desktop = Fake({"text/plain": b"before"})
        desktop.remote = "/session"
        original = desktop.call

        async def call(interface, method, signature="", args=None, path=portals.PATH):
            reply = await original(interface, method, signature, args, path)
            if method == "NotifyKeyboardKeycode" and args[2:] == [47, 1]:
                raise RuntimeError("lost")
            return reply

        desktop.call = call
        await desktop.paste("text")
        self.assertEqual([args[2:] for args in desktop.named("NotifyKeyboardKeycode")][-2:],
                         [[47, 0], [29, 0]])
        self.assertEqual(desktop.events[-1][0], "fallback")
        self.assertEqual(desktop.selections[-1], {"text/plain": b"before"})

    async def test_unrequested_text_is_reported_as_a_failed_paste(self):
        desktop = Fake({"text/plain": b"before"})
        desktop.remote = "/session"
        with mock.patch.object(portals.asyncio.Event, "set"), \
             mock.patch.object(portals.asyncio.Event, "wait", side_effect=TimeoutError):
            await desktop.paste("text")
        self.assertEqual(desktop.events[-1][0], "fallback")
        self.assertEqual(desktop.selections[-1], {"text/plain": b"before"})

    async def test_without_permission(self):
        desktop = Fake({"text/plain": b"before"})
        await desktop.paste("text")
        self.assertEqual(desktop.events[-1][0], "fallback")
        self.assertEqual(desktop.calls, [])


class Signals(unittest.IsolatedAsyncioTestCase):
    async def test_closed_shortcut_session_is_reported_as_lost(self):
        desktop = Fake()
        desktop.shortcuts = "/keys"
        desktop.signal(SimpleNamespace(message_type=portals.MessageType.SIGNAL, path="/keys", body=[{}],
                                       interface=portals.PREFIX + "Session", member="Closed"))
        self.assertEqual(desktop.events, [("shortcuts_lost", True)])


if __name__ == "__main__":
    unittest.main()
