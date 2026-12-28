# DictaDock

Offline voice typing for Linux. Press a shortcut, speak, press it again, and
the words are pasted into the app you were using. Speech recognition runs on
your CPU and the app has no network access.

![Dictation window](docs/dictation.png)

DictaDock targets KDE Plasma on Wayland and is developed on Bazzite. This is an
early release for x86-64.

## Install

Build the bundle (see below) or get `DictaDock-0.1.1-x86_64.flatpak`, then:

```sh
flatpak install --user DictaDock-0.1.1-x86_64.flatpak
flatpak run io.github.NathanaelP.DictaDock
```

To remove it along with its settings and imported models:

```sh
flatpak uninstall --user --delete-data io.github.NathanaelP.DictaDock
```

## First use

1. On **Dictation**, click **Enable automatic paste…**. KDE will ask to allow
   keyboard and clipboard control. Approve the request to use automatic paste.
   The Settings checkbox shows whether the session is active.
2. Choose **Set up global shortcuts…** or **Change shortcuts…** in Settings.
   Assign **Toggle dictation** to a free shortcut, for example Meta+Shift+F8.
   Check that KDE shows the actual binding. Meta+Shift+D may already belong to
   Voice Keyboard. Hold mode uses **Hold to talk** instead of the toggle key.
3. Put your cursor in Kate, Writer or a document in the browser. Press the assigned
   shortcut, speak, then press it again. Leave the cursor in place until the words appear.
   With **Hold to talk**, release the key to finish.
4. To use the window, focus your document first and open DictaDock. Click
   **Start recording**, speak and click **Stop and paste**. DictaDock minimizes.
   Keep the destination document focused through transcription. The tray menu also
   supports starting and stopping. Without permission use **Copy** and Ctrl+V.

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
