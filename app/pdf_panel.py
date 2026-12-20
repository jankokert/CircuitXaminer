"""
pdf_panel.py - Betrachter für PDFs: Dokumente eines Projekts (Original-Schaltplan …) und
Datenblätter des Literatur-Katalogs (Fundstellen der Factsheets, window_documents.show_source).

Sitzt in der zentralen Fläche des Hauptfensters (im Wechsel mit Schaltplan und
Bestückungsplan) und zeigt immer GENAU EINE Seite eines PDFs; gewählt wird sie im
Navigator unter „Dokumente“ oder mit den Pfeilen der Werkzeugleiste.

Gezeichnet wird mit PyMuPDF in zwei Lagen: die ganze Seite einmal in mittlerer Auflösung
(sofort da, beim Verschieben nie leer) und darüber der sichtbare Ausschnitt in der
Auflösung des Bildschirms, neu gezeichnet, sobald Zoomen/Verschieben ruht. Die Szene
rechnet in Punkt der PDF-Seite (Ursprung oben links), so liegen die Markierungen der
RefDes-Suche (`projectdocs.find_refdes`) ohne Umrechnung richtig.
"""
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QToolButton,
                               QVBoxLayout, QWidget)

from schematic_view import ZOOM_STEP       # Faktor je Mausrad-Raste wie im Schaltplan

# Interne Schalter (Defines)
BASE_PX = 3000            # lange Kante der Grundlage (ganze Seite) in Pixel
DETAIL_MAX_SCALE = 12.0   # schärfste Ausschnitt-Auflösung in Pixel je Punkt
ZOOM_MAX = 10.0           # größter Zoom in Bildschirm-Pixel je Punkt
REVEAL_SCALE = 2.5        # „Im Original zeigen“: mindestens so groß (Pixel je Punkt)
DETAIL_DELAY_MS = 120     # so lange muss Zoomen/Verschieben ruhen, bis scharf gezeichnet wird
MARK_PAD = 2.0            # Rand der Markierung um das Wort (Punkt)
REVEAL_MARGIN = 24.0      # Rand um einen markierten Bereich beim Hinzeigen (Punkt)
MARK_COLOR = "#1A78C8"   # Farbe der Markierung als RGB (#RRGGBB): Hellblau des Logos
MARK_FILL_PERCENT = 10    # Deckkraft der Fläche in %: nur ein Hauch, der Text bleibt lesbar
MARK_PEN_PX = 3           # Rahmenstärke in Bildschirm-Pixel

_MARK_COLOR_DEFAULT = "#1A78C8"   # Rückfall bei ungültigem MARK_COLOR (Logo, app/assets/icon.svg)


def _qimage(pix):
    """PyMuPDF-Pixmap (RGB) -> QImage (eigene Kopie der Daten)."""
    return QImage(pix.samples, pix.width, pix.height, pix.stride,
                  QImage.Format_RGB888).copy()


class PdfView(QGraphicsView):
    """Eine PDF-Seite: Mausrad zoomt unter dem Mauszeiger, Ziehen verschiebt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setBackgroundBrush(QBrush(QColor("#808080")))
        self._page = None                      # pymupdf.Page
        self._base = self._detail = None
        self._marks = []
        self._timer = QTimer(self, singleShot=True, interval=DETAIL_DELAY_MS)
        self._timer.timeout.connect(self._render_detail)
        self.horizontalScrollBar().valueChanged.connect(self._later)
        self.verticalScrollBar().valueChanged.connect(self._later)

    # ------------------------------------------------------------ Seite
    def set_page(self, page, fit=True):
        """`page` (pymupdf.Page) zeigen; `fit`: ganze Seite einpassen."""
        sc = self.scene()
        sc.clear()
        self._marks, self._detail, self._page = [], None, page
        rect = page.rect
        k = BASE_PX / max(rect.width, rect.height)
        import pymupdf
        self._base = sc.addPixmap(QPixmap.fromImage(
            _qimage(page.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False))))
        self._base.setScale(1 / k)
        self._base.setTransformationMode(Qt.SmoothTransformation)
        sc.setSceneRect(QRectF(0, 0, rect.width, rect.height))
        if fit:
            self.fit()
        self._later()

    def clear(self):
        self.scene().clear()
        self._page = self._base = self._detail = None
        self._marks = []

    def fit(self):
        if self._page is not None:
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
            self._later()

    def scale_now(self):
        return self.transform().m11()

    def _fit_scale(self):
        r = self.sceneRect()
        if r.isEmpty():
            return 1.0
        return min(self.viewport().width() / r.width(), self.viewport().height() / r.height())

    def wheelEvent(self, ev):
        if self._page is None:
            return
        f = ZOOM_STEP if ev.angleDelta().y() > 0 else 1 / ZOOM_STEP
        cur = self.scale_now()
        new = min(max(cur * f, 0.5 * self._fit_scale()), ZOOM_MAX)
        if abs(new - cur) > 1e-9 * cur:
            self.scale(new / cur, new / cur)
            self._later()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._later()

    # ------------------------------------------------------------ scharfer Ausschnitt
    def _later(self, *_):
        if self._page is not None:
            self._timer.start()

    def _render_detail(self):
        """Den sichtbaren Ausschnitt in Bildschirmauflösung über die Grundlage legen."""
        page = self._page
        if page is None:
            return
        if self._detail is not None:
            self.scene().removeItem(self._detail)
            self._detail = None
        k = min(self.scale_now() * self.devicePixelRatioF(), DETAIL_MAX_SCALE)
        if k <= BASE_PX / max(page.rect.width, page.rect.height):
            return                                     # die Grundlage ist scharf genug
        vis = self.mapToScene(self.viewport().rect()).boundingRect() & self.sceneRect()
        if vis.isEmpty():
            return
        import pymupdf
        clip = pymupdf.Rect(vis.left(), vis.top(), vis.right(), vis.bottom())
        pix = page.get_pixmap(matrix=pymupdf.Matrix(k, k), clip=clip, alpha=False)
        item = self.scene().addPixmap(QPixmap.fromImage(_qimage(pix)))
        item.setScale(1 / k)
        item.setPos(clip.x0, clip.y0)
        item.setZValue(1)
        self._detail = item

    # ------------------------------------------------------------ Markierungen
    def mark(self, rects, reveal=True):
        """Fundstellen markieren (Rechtecke in Punkt) und bei `reveal` hinzeigen."""
        for it in self._marks:
            self.scene().removeItem(it)
        self._marks = []
        color = QColor(MARK_COLOR)
        if not color.isValid():                        # Tippfehler im Schalter: Standard
            color = QColor(_MARK_COLOR_DEFAULT)
        pen = QPen(color, MARK_PEN_PX)
        pen.setCosmetic(True)
        fill = QColor(color)
        fill.setAlpha(round(255 * min(max(MARK_FILL_PERCENT, 0), 100) / 100))
        union = QRectF()
        for x0, y0, x1, y1 in rects:
            r = QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-MARK_PAD, -MARK_PAD,
                                                          MARK_PAD, MARK_PAD)
            item = QGraphicsRectItem(r)
            item.setPen(pen)
            item.setBrush(QBrush(fill))
            item.setZValue(2)
            self.scene().addItem(item)
            self._marks.append(item)
            union = union.united(r)
        if reveal and not union.isEmpty():
            # mindestens REVEAL_SCALE, aber ein großer Bereich (Tabelle) passt ganz hinein
            vp = self.viewport()
            fit = min(vp.width() / (union.width() + 2 * REVEAL_MARGIN),
                      vp.height() / (union.height() + 2 * REVEAL_MARGIN))
            cur = self.scale_now()
            want = max(min(REVEAL_SCALE, fit), 0.5 * self._fit_scale())
            if cur < want or cur > max(fit, want):
                self.scale(want / cur, want / cur)
            self.centerOn(union.center())
            self._later()


class PdfPanel(QWidget):
    """Werkzeugleiste (Titel, Seite, Einpassen, Zurück, Bauteilsuche, extern öffnen) + PdfView."""
    page_changed = Signal(str, int)            # Schlüssel, Seite (0-basiert)
    search_requested = Signal(str)             # RefDes aus dem Suchfeld
    external_requested = Signal()              # im Standardprogramm öffnen
    back_requested = Signal()                  # zurück zur Ansicht vor dem Betrachter

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = PdfView(self)
        self.key = None
        self.path = None
        self.page = 0
        self._doc = None

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 4)
        self.title = QLabel("")
        self.title.setStyleSheet("font-weight: bold")
        bar.addWidget(self.title)
        bar.addSpacing(12)
        self.prev_btn = self._button("◀", "Vorige Seite", lambda: self.show_page(self.page - 1))
        bar.addWidget(self.prev_btn)
        self.page_lbl = QLabel("")
        bar.addWidget(self.page_lbl)
        self.next_btn = self._button("▶", "Nächste Seite", lambda: self.show_page(self.page + 1))
        bar.addWidget(self.next_btn)
        bar.addWidget(self._button("⤢", "Ganze Seite einpassen", self.view.fit))
        bar.addStretch(1)
        self.back_btn = self._button("← Zurück", "Zurück zur vorigen Ansicht "
                                     "(Schaltplan bzw. Bestückungsplan)",
                                     lambda: self.back_requested.emit())
        self.back_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        bar.addWidget(self.back_btn)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Bauteil suchen (RefDes) …")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self.search.returnPressed.connect(
            lambda: self.search.text().strip() and self.search_requested.emit(
                self.search.text().strip()))
        bar.addWidget(self.search)
        bar.addWidget(self._button("↗", "Im PDF-Programm öffnen",
                                   lambda: self.external_requested.emit()))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)

    @staticmethod
    def _button(text, tip, slot):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.clicked.connect(slot)
        return b

    def open(self, key, path, title, page=0):
        """Dokument `path` (Katalogschlüssel `key`) öffnen und Seite `page` zeigen; ist es
        schon offen, nur die Seite wechseln. False, wenn die Datei nicht lesbar ist."""
        if path != self.path or self._doc is None:
            import pymupdf
            pymupdf.TOOLS.mupdf_display_errors(False)
            try:
                doc = pymupdf.open(path)
            except Exception:
                return False
            if self._doc is not None:
                self.view.clear()
                self._doc.close()
            self._doc, self.path, self.page = doc, path, -1
        self.key = key
        self.title.setText(title)
        self.show_page(page)
        return True

    def page_count(self):
        return self._doc.page_count if self._doc is not None else 0

    def document(self):
        """Die offene PDF (pymupdf.Document) oder None — zum Suchen von Fundstellen."""
        return self._doc

    def show_page(self, page):
        n = self.page_count()
        if not n:
            return
        page = max(0, min(int(page), n - 1))
        if page != self.page:
            self.page = page
            self.view.set_page(self._doc[page])
            self.page_changed.emit(self.key or "", page)
        self.page_lbl.setText(f"Seite {page + 1}/{n}")
        self.prev_btn.setEnabled(page > 0)
        self.next_btn.setEnabled(page < n - 1)

    def mark(self, rects, reveal=True):
        self.view.mark(rects, reveal)
