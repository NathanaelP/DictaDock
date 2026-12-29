"""Local x86-64 Flatpak bundle builder for the DictaDock preview."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import tinyasr_build

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".build/cache"
OUT = ROOT / "dist"
APP = "io.github.NathanaelP.DictaDock"
BRANCH = "25.08"
HERE = ROOT / "packaging"


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def dependencies():
    CACHE.mkdir(exist_ok=True, parents=True)
    for entry in json.loads((ROOT/"sources.lock.json").read_text()):
        target = CACHE / entry["filename"]
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=CACHE) as temp:
                part = Path(temp) / target.name
                run("curl", "-fsSL", "--retry", "3", entry["url"], "-o", part)
                if digest(part) != entry["sha256"]:
                    raise ValueError(f"Checksum mismatch for {target.name}")
                part.rename(target)
        if digest(target) != entry["sha256"]:
            raise ValueError(f"Checksum mismatch for {target.name}")
        yield target


def prepare():
    sdk = Path(subprocess.check_output(["flatpak", "info", "--show-location",
                                        "org.freedesktop.Sdk//"+BRANCH], text=True).strip())/"files"
    files = list(dependencies())
    site = ROOT/".build/site"
    marker = ROOT/".build/wheels.sha256"
    checksum = digest(ROOT/"sources.lock.json")
    if not site.exists() or not marker.exists() or marker.read_text() != checksum:
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            target = Path(tmp)/"packages"
            run(sdk/"lib64/ld-linux-x86-64.so.2", "--library-path",
                f"{sdk}/lib/x86_64-linux-gnu:{sdk}/lib", sdk/"bin/python3.13",
                "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
                "--no-cache-dir", "--no-deps", "--no-index", "--target", target,
                *(file for file in files if file.suffix == ".whl"),
                env={**os.environ, "PYTHONHOME":str(sdk)})
            for direct in target.glob("*.dist-info/direct_url.json"):
                direct.unlink()
            if site.exists():
                shutil.rmtree(site)
            target.rename(site)
            marker.write_text(checksum)
    return site


def export(work, tree):
    # Hosts that cannot run the icon validator inside the nested sandbox
    # still need a validated icon in the exported desktop integration.
    result = subprocess.run(["flatpak", "build-export", "--disable-sandbox",
                             work/"repo", tree, "stable"], capture_output=True, text=True)
    if result.returncode:
        if "is not a valid icon: Format not recognized" not in result.stderr + result.stdout:
            raise RuntimeError(result.stderr + result.stdout)
        icon = Path("export/share/icons/hicolor/256x256/apps")/(APP+".png")
        overlay = work/"overlay"
        (overlay/icon).parent.mkdir(parents=True)
        (tree/icon).rename(overlay/icon)
        run("flatpak", "build-export", work/"repo", tree, "stable")
        ref = f"app/{APP}/x86_64/stable"
        run("ostree", f"--repo={work}/repo", "commit", "--branch="+ref,
            "--canonical-permissions", "--keep-metadata=xa.metadata", "--keep-metadata=xa.ref",
            "--tree=ref="+ref, "--tree=dir="+str(overlay), "--subject=DictaDock desktop icon")
        run("flatpak", "build-update-repo", "--no-update-appstream", work/"repo")
    name = "DictaDock-0.1.3-x86_64.flatpak"
    run("flatpak", "build-bundle", "--runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo",
        work/"repo", work/name, APP, "stable")
    OUT.mkdir(exist_ok=True)
    (work/name).replace(OUT/name)
    (OUT/"SHA256SUMS.txt").write_text(f"{digest(OUT/name)}  {name}\n")
    print(OUT/name)


def build():
    site = prepare()
    with tempfile.TemporaryDirectory(dir=ROOT/".build") as tmp:
        work = Path(tmp)
        tree = work/"app"
        run("flatpak", "build-init", tree, APP, "org.freedesktop.Sdk", "org.freedesktop.Platform", BRANCH)
        files = tree/"files"
        shutil.copytree(site, files/"lib/python3.13/site-packages", copy_function=os.link)
        share = files/"share"
        app = share/"dictadock"
        shutil.copytree(ROOT/"app", app, ignore=shutil.ignore_patterns("__pycache__", "base", "tiny", "tinyasr", "silero.onnx", "*-LICENSE.txt"))
        tinyasr_build.install(app)
        (app/"base").mkdir()
        for file in CACHE.glob("base-*"):
            (app/"base"/file.name[5:]).hardlink_to(file)
        (files/"bin").mkdir()
        shutil.copy(HERE/"dictadock", files/"bin/dictadock")
        (files/"bin/dictadock").chmod(0o755)
        for src, dest in [(HERE/"dictadock.desktop", "applications/"+APP+".desktop"),
                          (HERE/"dictadock.metainfo.xml", "metainfo/"+APP+".metainfo.xml"),
                          (HERE/"icon.png", "icons/hicolor/256x256/apps/"+APP+".png"),
                          (ROOT/"LICENSE", "licenses/"+APP+"/LICENSE"),
                          (HERE/"Needle-LICENSE.txt", "licenses/"+APP+"/Needle-LICENSE.txt"),
                          (HERE/"Whisper-LICENSE.txt", "licenses/"+APP+"/Whisper-LICENSE.txt"),
                          (HERE/"LGPL-3.0-only.txt", "licenses/"+APP+"/LGPL-3.0-only.txt"),
                          (ROOT/"THIRD_PARTY.md", "licenses/"+APP+"/THIRD_PARTY.md")]:
            (share/dest).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src, share/dest)
        run("flatpak", "build-finish", "--command=dictadock", "--share=ipc",
            "--socket=wayland", "--socket=fallback-x11", "--socket=pulseaudio",
            # Without the tray, closing the window would have to quit the app.
            "--talk-name=org.kde.StatusNotifierWatcher", tree)
        export(work, tree)


if __name__ == "__main__":
    build()
