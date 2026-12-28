"""Render the existing DictaDock vector icon at Windows asset sizes."""
from pathlib import Path
import sys

from PySide6.QtGui import QGuiApplication, QIcon

app = QGuiApplication([])
assets = Path(sys.argv[1])
icon = QIcon(str(assets.parent/"app/icon.svg"))
for name, size in (("StoreLogo.png", 50), ("Small.png", 44), ("Medium.png", 150),
                   ("icon.ico", 256)):
    image = icon.pixmap(size, size)
    if image.width() != size or not image.save(str(assets/name)):
        raise RuntimeError("Failed to generate " + name)
