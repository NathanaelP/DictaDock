"""Build the isolated speech worker and stage its shared offline data."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
CACHE = HERE.parent/".build/tiny"


def fetch(entry):
    path = CACHE/entry["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        subprocess.run(["curl.exe" if sys.platform == "win32" else "curl",
                        "-fsSL", "--retry", "3", "--max-time", "240",
                        entry["url"], "-o", path.with_suffix(".part")], check=True)
        path.with_suffix(".part").replace(path)
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != entry["sha256"]:
            path.unlink()
            raise ValueError(f"TinyASR checksum mismatch: {path.name}. Retry the build.")


def install(app):
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(fetch, json.loads((HERE/"tinyasr.lock.json").read_text())))
    worker = CACHE/"src/main.rs"
    if not worker.exists() or worker.read_bytes() != (HERE/"tinyasr.rs").read_bytes():
        shutil.copyfile(HERE/"tinyasr.rs", worker)
    subprocess.run(["cargo", "build", "--offline", "--release", "--bin", "tinyasr",
                    "--target-dir", CACHE/"target"], cwd=CACHE, check=True)
    exe = "tinyasr.exe" if sys.platform == "win32" else "tinyasr"
    shutil.copy(CACHE/"target/release"/exe, app/exe)
    (app/exe).chmod(0o755)
    (app/"tiny").mkdir(exist_ok=True)
    for source, dest in (("silero_vad.onnx.gz", app/"silero.onnx"),
                         ("en-es-it-pt.tzf.gz", app/"tiny/model.tzf")):
        with gzip.open(CACHE/source) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out)
    for source, name in (("LICENSE", "TinyASR"), ("silero-LICENSE", "Silero")):
        shutil.copyfile(CACHE/source, app/(name + "-LICENSE.txt"))


if __name__ == "__main__":
    install(HERE.parent/"app")
