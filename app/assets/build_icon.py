"""build_icon.py - erzeugt die Rasterformate des App-Icons aus icon.svg.

Einmalig / bei Änderung des SVG ausführen:
    .venv\\Scripts\\python app\\assets\\build_icon.py

Ergebnis (im selben Ordner, versioniert):
    icon.png   256x256 (für About-Dialog / Fallback)
    icon.ico   Multi-Size (16/24/32/48/64/128/256) für Fenster-/Taskleisten-Icon
               und den späteren PyInstaller-Build (--icon).

Rendern per Qt (QSvgRenderer), Zusammensetzen der .ico per Pillow.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "icon.svg")


def _render(size):
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        QApplication(sys.argv[:1])
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(SVG).render(p)
    p.end()
    return img


def _to_pil(qimg):
    from PIL import Image
    from PySide6.QtGui import QImage
    qimg = qimg.convertToFormat(QImage.Format_RGBA8888)
    w, h = qimg.width(), qimg.height()
    ptr = qimg.constBits()
    return Image.frombytes("RGBA", (w, h), bytes(ptr))


def main():
    png = _to_pil(_render(256))
    png.save(os.path.join(HERE, "icon.png"))
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = {s: _to_pil(_render(s)) for s in sizes}
    imgs[256].save(os.path.join(HERE, "icon.ico"),
                   sizes=[(s, s) for s in sizes],
                   append_images=[imgs[s] for s in sizes if s != 256])
    print("icon.png + icon.ico geschrieben:", HERE)


if __name__ == "__main__":
    main()
