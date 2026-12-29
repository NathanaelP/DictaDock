"""Private inference process. One model per process, including native imports."""
import ctypes as ct
import errno
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
import zlib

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


ROOT = BASE.parent
TINY = ROOT / "tiny"
TINY_LANGS = ["en", "es", "it", "pt"]
TINY_LIMIT = 128 * 1024**2


def copy_pack(source, target):
    """Accept only data. Bound the decompressed size even for concatenated gzip streams."""
    compressed = source.name.lower().endswith(".gz")
    try:
        with (gzip.open if compressed else open)(source, "rb") as src, target.open("wb") as dst:
            header = src.read(4)
            if len(header) != 4 or header[:3] != b"TZF" or header[3] not in b"1234567":
                raise ValueError("Expected a TinyASR TZF1–7 speech pack. Download the actual .tzf.gz file, not a web page, language detector or checkpoint.")
            dst.write(header)
            while part := src.read(1024 * 1024):
                if dst.tell() + len(part) > TINY_LIMIT:
                    raise ValueError("TinyASR pack exceeds the 128 MiB unpacked limit.")
                dst.write(part)
    except (gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise ValueError("Damaged or incomplete gzip archive. Download the TinyASR .tzf.gz again.") from exc


def copy_folder(source, stage):
    folder = find_model(source)
    missing = [f for f in FILES[:3] if not (folder / f).is_file()]
    if missing:
        if any(folder.glob("*.safetensors")) or (folder/"pytorch_model.bin").exists():
            raise ValueError("These are training weights. Download a faster-whisper model converted to CTranslate2.")
        if any(folder.glob("*.tzf*")):
            raise ValueError("Choose the TinyASR button and select a single .tzf or .tzf.gz speech pack.")
        raise ValueError("Incomplete faster-whisper folder. Missing: " + ", ".join(missing) +
                         ". Select the folder containing these files.")
    for name in FILES:
        part = folder / name
        if part.is_file():
            if part.stat().st_size == 0:
                raise ValueError(f"{name} is empty. Complete the download first.")
            with part.open("rb") as src:
                if src.read(42).startswith(b"version https://git-lfs.github.com"):
                    raise ValueError(f"{name} is a Git LFS pointer. Download the actual model files.")
            shutil.copyfile(part, stage / name)


def import_model(source):
    MODELS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODELS) as temp:
        stage = Path(temp)
        if source.is_dir():
            copy_folder(source, stage)
        elif not source.is_file():
            raise ValueError("The selected file is unavailable. Check access and choose a local copy.")
        elif source.name.lower().endswith((".tzf", ".tzf.gz")):
            copy_pack(source, stage/"model.tzf")
        elif source.suffix.lower() == ".cact":
            if source.stat().st_size > 512 * 1024**2:
                raise ValueError("Whistle speech file exceeds the 512 MiB limit.")
            shutil.copyfile(source, stage / "whistle.cact")
        else:
            raise ValueError("Unsupported format. Choose a TinyASR .tzf or .tzf.gz, a Whistle .cact, or a faster-whisper folder.")
        engine = load(stage)
        if not engine.languages:
            raise ValueError("No supported speech languages found in this model.")
        if not isinstance(engine, TinyASR):
            test_audio(engine)
        name = source.name
        if name.startswith("models--"):
            name = name.split("--")[-1]
        meta = {"name": name, "languages": engine.languages}
        (stage / "info.json").write_text(json.dumps(meta))
        key = uuid.uuid4().hex
        stage.rename(MODELS / key)
        return key


def test_audio(model):
    import numpy as np
    model.decode(np.zeros(RATE, dtype="float32"), next(iter(model.languages)))


class TinyASR:
    """The Rust worker loads one pack and exits after each recording."""
    def __init__(self, directory, check=True):
        binary = ROOT / ("tinyasr.exe" if sys.platform == "win32" else "tinyasr")
        self.command = [binary, directory/"model.tzf", ROOT/"silero.onnx"]
        if check:
            self.languages = self.run().split()

    def run(self, *args):
        try:
            job = subprocess.run([*self.command, *args], capture_output=True,
                                 timeout=None if args else 60)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("TinyASR took over a minute to load. Check the pack and available memory.") from exc
        except OSError as exc:
            raise ValueError("Cannot start the bundled TinyASR engine. Reinstall DictaDock.") from exc
        if job.returncode:
            reason = job.stderr.decode(errors="replace").strip()
            if job.returncode == 1 and reason:
                raise ValueError(reason)
            raise ValueError("TinyASR stopped while reading the model. Try a fresh pack and check available RAM.")
        return job.stdout.decode("utf-8").strip()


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
        if path.stat().st_size > 512 * 1024**2:
            raise ValueError("Whistle speech file exceeds the 512 MiB limit.")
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
        try:
            self.model = WhisperModel(str(path), device="cpu", compute_type="int8",
                                      local_files_only=True, cpu_threads=min(os.cpu_count() or 2, 6))
        except (RuntimeError, ValueError) as exc:
            raise ValueError("Cannot load this CTranslate2 Whisper model. Verify that the files are from the same download. " + str(exc)) from exc
        self.languages = self.model.supported_languages

    def decode(self, audio, lang):
        segments, _ = self.model.transcribe(audio, language=lang, beam_size=5,
                                             vad_filter=True, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()


def load(path):
    if path == TINY or (path/"model.tzf").is_file():
        return TinyASR(path)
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
    if command == "transcribe" and (path == TINY or (path/"model.tzf").is_file()):
        if args[1] == "auto":
            raise ValueError("TinyASR needs a specific language. Choose one in Settings.")
        return TinyASR(path, check=False).run(*args)
    model = load(path)
    if command == "test":
        if not isinstance(model, TinyASR):
            test_audio(model)
        return model.languages
    if command == "transcribe":
        with open(args[0], "rb") as audio:
            return transcribe(model, audio, args[1])
    raise ValueError("Unknown engine command")


if __name__ == "__main__":
    try:
        print(json.dumps({"result": main()}))
    except Exception as error:
        message = str(error)
        if isinstance(error, PermissionError):
            message = "Access denied. Choose a readable local model and check access to DictaDock’s data folder."
        elif isinstance(error, OSError) and error.errno == errno.ENOSPC:
            message = "Not enough storage for a private model copy. Free space and retry."
        elif isinstance(error, MemoryError) or (isinstance(error, OSError) and error.errno == errno.ENOMEM):
            message = "Not enough RAM to load the model. Close other apps or choose a smaller model."
        elif isinstance(error, FileNotFoundError):
            message = "A required file is missing. Check the model download and recording location."
        elif isinstance(error, json.JSONDecodeError):
            message = f"Invalid model JSON at line {error.lineno}. Download a complete model again."
        elif not isinstance(error, ValueError):
            message = "Could not run the model. Check the format and download. " + message
        print(json.dumps({"error": message[:350]}))
        sys.exit(1)
