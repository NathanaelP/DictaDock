# Third-party components

The bundled model is SYSTRAN's CTranslate2 conversion of OpenAI Whisper Base.
Whisper code and model weights are MIT licensed, copyright 2022 OpenAI.
The MIT grant in packaging/Whisper-LICENSE.txt applies with that attribution
as well as to faster-whisper (copyright 2023 SYSTRAN).
See https://github.com/openai/whisper and https://huggingface.co/Systran/faster-whisper-base.

The Cactus Compute Needle 3.3.3 Linux runtime is distributed under Apache-2.0.
See packaging/Needle-LICENSE.txt and https://huggingface.co/Cactus-Compute/needle3.
Users supply Whistle speech weights separately.

PySide6 Essentials, Qt and Shiboken are dynamically loaded. See the included
LGPL-3.0 text, the wheel metadata, https://download.qt.io/official_releases/QtForPython/
and https://download.qt.io/official_releases/qt/ for the corresponding sources.
Wheel names, upstream URLs and SHA-256 hashes are in sources.lock.json.
The application includes the license files supplied inside the wheels under
/app/lib/python3.13/site-packages and additional notices under /app/share/licenses.

TinyASR (Telegram Messenger) and its en-es-it-pt model are distributed under
Apache-2.0. See TinyASR-LICENSE.txt and https://github.com/dkaraush/tinyasr.
The Rust worker also uses Silero VAD (MIT, Silero Team), see Silero-LICENSE.txt.
The pinned sources and pack checksums are in packaging/tinyasr.lock.json.
