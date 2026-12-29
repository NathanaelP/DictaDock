"""Run with the staged embedded interpreter before creating a ZIP."""
import ctypes
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "windows"
import needle
import numpy as np
import soxr
import windows_audio
import main
from PySide6.QtWidgets import QApplication
from windows_desktop import Input

assert ctypes.sizeof(Input) == 40
assert ctypes.CDLL(str(Path(next(iter(needle.__path__))) / "libneedle3.dll")).needle_transcribe
assert len(soxr.resample(np.zeros(48000, dtype="float32"), 48000, 16000)) == 16000
stop = threading.Event()
stop.set()
output = io.BytesIO()
with patch.object(windows_audio.sd, "query_devices", return_value={
        "default_samplerate": 48000, "max_input_channels": 2
}), patch.object(windows_audio.sd, "InputStream") as stream:
    stream.return_value.__enter__.return_value.read.return_value = (
        np.full((2400, 2), 0.25, dtype="float32"), False)
    windows_audio.record(None, stop, output)
assert len(output.getvalue()) == 1600
app = QApplication([])
app.setApplicationName("DictaDockTest")
window = main.Window(offline=True)
window.show()
app.processEvents()
assert window.model_dir("base").joinpath("model.bin").is_file()
assert not window.windowIcon().isNull()
window.desktop.register()
app.processEvents()
assert window.bound, ctypes.WinError(ctypes.get_last_error())
assert "toggle" in window.bound
window.desktop.unbind()
window.quit()

with tempfile.TemporaryDirectory() as temp:
    pcm = Path(temp)/"speech.pcm"
    import gzip
    pcm.write_bytes(gzip.decompress(Path(__file__).with_name("speech.pcm.gz").read_bytes()))
    worker = subprocess.run([sys.executable, main.ROOT/"engine.py", "transcribe",
                             main.BASE, pcm, "en"], capture_output=True, timeout=120)
    if worker.returncode:
        raise RuntimeError((worker.stdout + worker.stderr).decode(errors="replace"))
    result = json.loads(worker.stdout)["result"]
    print("Synthetic speech:", result)
    assert "offline voice keyboard" in result.lower()

    import engine
    assert engine.load(engine.TINY).languages == engine.TINY_LANGS
    pcm.write_bytes(gzip.decompress(Path(__file__).with_name("tiny.pcm.gz").read_bytes()))
    text = engine.TinyASR(engine.TINY, check=False).run(pcm, "en")
    print("TinyASR synthetic speech:", text)
    assert "keyboard" in text.lower()
