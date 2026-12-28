"""Private inference process. One model per process, including native imports."""
import ctypes as ct
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

RATE = 16000
CHUNK = 28 * RATE
BASE = Path(__file__).resolve().parent / "base"
if sys.platform == "win32":
    MODELS = Path(os.environ["LOCALAPPDATA"]) / "DictaDock/models"
else:
    MODELS = Path(os.environ.get("XDG_DATA_HOME", Path.home()/".local/share")) / "dictadock/models"
WHISTLE_LANGS = ["en", "de", "fr", "es", "it", "nl", "pl"]
FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt",
         "vocabulary.json", "preprocessor_config.json")


def find_model(source):
    """Accept a model folder or a Hugging Face cache entry (models--org--name)."""
    if (source / "model.bin").is_file():
        return source
    cached = [path.parent for path in source.glob("snapshots/*/model.bin") if path.is_file()]
    if cached:
        return max(cached, key=lambda path: path.stat().st_mtime)
    if (source / "model.bin").is_symlink():
        # A Flatpak only sees the chosen folder, so links leading out of it break.
        raise ValueError("This folder only links to its files. For a Hugging Face download, "
                         "choose the whole “models--…” folder instead.")
    return source


def import_model(source):
    MODELS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODELS) as temp:
        stage = Path(temp)
        if source.is_dir():
            folder = find_model(source)
            for name in FILES:
                part = folder / name
                if part.is_file():
                    shutil.copyfile(part, stage / name)
        elif source.suffix.lower() == ".cact":
            shutil.copyfile(source, stage / "whistle.cact")
        else:
            raise ValueError("Choose a faster-whisper directory or Whistle .cact file.")
        engine = load(stage)
        name = source.name
        if name.startswith("models--"):
            name = name.split("--")[-1]
        meta = {"name": name, "languages": engine.languages}
        (stage / "info.json").write_text(json.dumps(meta))
        key = uuid.uuid4().hex
        stage.rename(MODELS / key)
        return key


class Whistle:
    languages = WHISTLE_LANGS

    def __init__(self, path):
        import needle
        library = "libneedle3.dll" if sys.platform == "win32" else "libneedle3.so"
        self.lib = lib = ct.CDLL(str(Path(next(iter(needle.__path__))) / library))
        lib.needle_last_error.restype = ct.c_char_p
        lib.needle_load.argtypes = [ct.c_char_p, ct.c_ulonglong]
        lib.needle_transcribe.argtypes = [ct.c_void_p, ct.c_int, ct.c_char_p,
                                          ct.c_char_p, ct.c_int, ct.c_void_p, ct.c_int]
        self.data = path.read_bytes()
        if len(self.data) < 512 or lib.needle_load(self.data, len(self.data)) < 0:
            raise ValueError("Invalid Whistle model. Choose a speech .cact file.")
        if not lib.needle_models() & 2:
            raise ValueError("This Needle file does not contain a speech model.")

    def decode(self, audio, lang):
        out = ct.create_string_buffer(4 * 1024 * 1024)
        code = self.lib.needle_transcribe(audio.ctypes.data, len(audio),
                                         lang.encode() if lang else None, None, 0,
                                         out, len(out))
        if code < 0:
            raise ValueError(self.lib.needle_last_error().decode(errors="replace"))
        return json.loads(out.value)["text"].strip()


class Whisper:
    def __init__(self, path):
        required = ("model.bin", "config.json", "tokenizer.json")
        if not all((path / name).is_file() for name in required):
            raise ValueError("Select the folder containing model.bin, config.json and tokenizer.json.")
        from faster_whisper import WhisperModel
        self.model = WhisperModel(str(path), device="cpu", compute_type="int8",
                                  local_files_only=True, cpu_threads=min(os.cpu_count() or 2, 6))
        self.languages = self.model.supported_languages

    def decode(self, audio, lang):
        segments, _ = self.model.transcribe(audio, language=lang, beam_size=5,
                                             vad_filter=True, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()


def load(path):
    if (path / "whistle.cact").is_file():
        return Whistle(path / "whistle.cact")
    return Whisper(path)


def windows(stream):
    # Cut near the quietest 100 ms in the last two seconds of each window.
    import numpy as np
    tail = b""
    while True:
        raw = tail + stream.read(2 * CHUNK - len(tail))
        raw = raw[:len(raw) // 2 * 2]
        if not raw:
            return
        audio = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
        if len(audio) < CHUNK:
            yield audio
            return
        energy = np.square(audio[-2 * RATE:]).reshape(-1, 1600).mean(axis=1)
        cut = CHUNK - 2 * RATE + int(energy.argmin()) * 1600 + 800
        yield audio[:cut]
        tail = raw[cut * 2:]


def transcribe(engine, stream, language):
    if language != "auto" and language not in engine.languages:
        raise ValueError("Select a supported language for this model.")
    result = []
    for audio in windows(stream):
        if len(audio) < RATE // 3 or abs(audio).max() < 0.002:
            continue
        part = engine.decode(audio, None if language == "auto" else language)
        if part:
            result.append(part)
    return " ".join(result)


def main():
    command, path, *args = sys.argv[1:]
    path = Path(path)
    if command == "import":
        return import_model(path)
    model = load(path)
    if command == "test":
        import numpy as np
        model.decode(np.zeros(RATE, dtype="float32"), "en")
        return model.languages
    if command == "transcribe":
        with open(args[0], "rb") as audio:
            return transcribe(model, audio, args[1])
    raise ValueError("Unknown engine command")


if __name__ == "__main__":
    try:
        print(json.dumps({"result": main()}))
    except Exception as error:
        print(json.dumps({"error": str(error)[:350]}))
        sys.exit(1)
