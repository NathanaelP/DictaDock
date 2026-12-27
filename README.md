# DictaDock

Offline voice typing for Linux. Press a shortcut, speak, press it again, and
the words are pasted into the app you were using. Speech recognition runs on
your CPU and the app has no network access.

![Dictation window](docs/dictation.png)

DictaDock targets KDE Plasma on Wayland and is developed on Bazzite. This is an
early release for x86-64.

## Install

Build the bundle (see below) or get `DictaDock-0.1.0-x86_64.flatpak`, then:

```sh
flatpak install --user DictaDock-0.1.0-x86_64.flatpak
flatpak run io.github.NathanaelP.DictaDock
```

To remove it along with its settings and imported models:

```sh
flatpak uninstall --user --delete-data io.github.NathanaelP.DictaDock
```

## First use

1. Open **Settings** and choose **Set up global shortcuts…**. KDE shows its own
   dialog, where you can change any key. The suggestions are:

   | Action | Shortcut |
   | --- | --- |
   | Start and stop | Meta+Shift+D |
   | Hold to talk | Meta+Shift+V |
   | Cancel | Meta+Shift+X |

   If another app already uses a key, KDE leaves it unassigned and DictaDock says so.
2. Turn on **Automatically paste into the focused app** and allow keyboard and
   clipboard control when KDE asks. DictaDock remembers the permission for next
   time. Without it, copy each transcript from the window.
3. Pick a microphone and language.

Closing the window keeps the shortcuts working from the system tray. While you
record, the tray icon shows the microphone level and its tooltip shows the time.
Choose **Quit** in the tray menu to stop DictaDock.

Automatic paste sends Ctrl+V, so it does not work in apps that use a different
key, such as most terminals. The transcript stays in the window until your next
dictation, so you can always copy it.

## Models

Multilingual Whisper Base is included. On the **Models** page you can import:

- **faster-whisper (CTranslate2) folders** containing `model.bin`, `config.json`
  and `tokenizer.json`. For a model in the Hugging Face cache, choose the whole
  `models--…` folder, not the `snapshots` folder inside it.
- **Needle Whistle `.cact` speech files.** These support English, German, French,
  Spanish, Italian, Dutch and Polish, but not Portuguese.

Imports are copied into the app's storage and must load before they are added.

## Privacy

Audio is recorded only while you dictate, kept in memory-backed storage, and
deleted after transcription or cancellation. The latest transcript is held in
memory until the next dictation or until you quit. To paste, DictaDock briefly
puts the transcript on the clipboard and then restores what was there. Clipboard
managers such as Klipper may keep the transcript in their history.

## Build and test

You need `flatpak`, `ostree`, `curl`, Python 3 and the 25.08 freedesktop runtime:

```sh
flatpak install flathub org.freedesktop.Platform//25.08 org.freedesktop.Sdk//25.08
python3 packaging/build.py
```

The bundle is written to `dist/`. Downloads are pinned by checksum in
`sources.lock.json`.

```sh
tests/run                                         # everything
tests/run app portals                             # chosen modules
DICTADOCK_WHISTLE=path/to/whistle.cact tests/run  # include Whistle
```

The speech tests need `espeak-ng`.

## License

MIT. See [THIRD_PARTY.md](THIRD_PARTY.md) for bundled components.
