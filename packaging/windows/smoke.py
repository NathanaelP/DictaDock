"""Run with the staged embedded interpreter before creating a ZIP."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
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
app = QApplication([])
app.setApplicationName("DictaDockTest")
window = main.Window(offline=True)
window.show()
app.processEvents()
assert window.model_dir("base").joinpath("model.bin").is_file()
assert not window.windowIcon().isNull()
window.desktop.register()
app.processEvents()
assert window.bound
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
