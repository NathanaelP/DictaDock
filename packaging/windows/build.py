"""Assemble portable and Store x64 builds with CPython 3.13 on Windows."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import runpy
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CACHE = ROOT / ".build/windows"
OUT = ROOT / "dist"
PYTHON = {
    "filename": "python-3.13.17-embed-amd64.zip",
    "url": "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip",
    "sha256": "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
}


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(entry):
    path = CACHE / entry["filename"]
    if not path.exists() or digest(path) != entry["sha256"]:
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            part = Path(temp) / path.name
            subprocess.run(["curl.exe", "-fsSL", "--retry", "4", "--max-time", "300",
                            entry["url"], "-o", part], check=True)
            if digest(part) != entry["sha256"]:
                raise ValueError("Checksum mismatch for " + path.name)
            part.replace(path)
    return path


def package(bundle):
    manifest = HERE/"AppxManifest.xml"
    version = ET.parse(manifest).find("{*}Identity").attrib["Version"]
    target = OUT/f"DictaDock-{version}-x64.msix"
    shutil.copy(manifest, bundle)
    assets = bundle/"Assets"
    assets.mkdir()
    site = bundle/"runtime/Lib/site-packages"
    # Reuse the Qt renderer shipped with the staged app.
    subprocess.run([bundle/"runtime/python.exe", HERE/"logos.py", assets], check=True)
    for dll in (site/"PySide6").glob("msvcp140*.dll"):
        shutil.copy(dll, bundle/"runtime")
    for name in ("DictaDock", "DictaDockTray"):
        defines = "/define:STORE" + (";TRAY" if name.endswith("Tray") else "")
        subprocess.run([r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
                        "/target:winexe", "/platform:x64", defines, "/win32icon:" + str(assets/"icon.ico"),
                        "/out:" + str(bundle/(name + ".exe")), HERE/"Launcher.cs"], check=True)
    sdk = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    tool = max(sdk.glob("10.*/x64/makeappx.exe"),
               key=lambda p: tuple(map(int, p.parents[1].name.split("."))))
    subprocess.run([tool, "pack", "/o", "/d", bundle, "/p", target], check=True)
    target.with_suffix(".sha256").write_text(f"{digest(target)}  {target.name}\n")


def build():
    CACHE.mkdir(exist_ok=True, parents=True)
    wheels = json.loads((HERE/"wheels.json").read_text())
    models = [item for item in json.loads((ROOT/"sources.lock.json").read_text())
              if item["filename"].startswith("base-")]
    with ThreadPoolExecutor(5) as pool:
        python, *files = pool.map(fetch, [PYTHON, *wheels, *models])
    with tempfile.TemporaryDirectory(dir=CACHE) as temp:
        bundle = Path(temp)/"DictaDock"
        runtime = bundle/"runtime"
        with ZipFile(python) as archive:
            archive.extractall(runtime)
        (runtime/"python313._pth").write_text("python313.zip\n.\nLib/site-packages\n../app\nimport site\n")
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                        "--no-compile", "--target", runtime/"Lib/site-packages",
                        *files[:len(wheels)]], check=True)
        app = bundle/"app"
        (app/"base").mkdir(parents=True)
        for source in files[len(wheels):]:
            shutil.copyfile(source, app/"base"/source.name.removeprefix("base-"))
        for name in ("main.py", "engine.py", "recorder.py", "windows_desktop.py",
                     "windows_audio.py", "icon.svg", "languages.txt"):
            shutil.copyfile(ROOT/"app"/name, app/name)
        runpy.run_path(str(HERE.parent/"tinyasr_build.py"))["install"](app)
        for notice in [ROOT/"LICENSE", ROOT/"THIRD_PARTY.md", *HERE.parent.glob("*.txt")]:
            shutil.copy(notice, bundle)
        shutil.copy(HERE/"README.txt", bundle)
        subprocess.run([r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
                        "/target:winexe", "/platform:x64", "/out:" + str(bundle/"DictaDock.exe"),
                        HERE/"Launcher.cs"], check=True)
        subprocess.run([runtime/"python.exe", HERE/"smoke.py"], check=True)
        OUT.mkdir(exist_ok=True)
        target = OUT/"DictaDock-Windows-x64.zip"
        with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=1) as archive:
            for path in sorted(bundle.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    archive.write(path, path.relative_to(bundle.parent))
        (OUT/"DictaDock-Windows-x64.sha256").write_text(f"{digest(target)}  {target.name}\n")
        for cache in bundle.rglob("__pycache__"):
            shutil.rmtree(cache)
        package(bundle)


if __name__ == "__main__":
    build()
