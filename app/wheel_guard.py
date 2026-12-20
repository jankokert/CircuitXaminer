"""
wheel_guard.py - Mausrad in scrollbaren Formularen: scrollt das Formular, statt im
Vorbeifahren ein Dropdown oder Zahlenfeld zu verstellen.

App-weiter Ereignisfilter (`install(app)` einmal beim Start): Ein Mausrad-Ereignis über
einem QComboBox/QAbstractSpinBox ohne Tastaturfokus, das in einer QScrollArea liegt, geht an
deren Bildlaufleiste. Erst nach einem Klick ins Feld (Fokus) wählt das Rad wie gewohnt.
Felder außerhalb von Scrollbereichen (Werkzeugleisten) bleiben unverändert.
"""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox

GUARDED = (QComboBox, QAbstractSpinBox)


def _scroll_area(widget):
    w = widget.parentWidget()
    while w is not None:
        if isinstance(w, QAbstractScrollArea) and not isinstance(w, GUARDED):
            return w
        w = w.parentWidget()
    return None


class WheelGuard(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Polish and isinstance(obj, GUARDED):
            if obj.focusPolicy() == Qt.WheelFocus:          # sonst holt das Rad den Fokus
                obj.setFocusPolicy(Qt.StrongFocus)
        elif (ev.type() == QEvent.Wheel and isinstance(obj, GUARDED) and not obj.hasFocus()):
            area = _scroll_area(obj)
            if area is not None:
                bar = (area.horizontalScrollBar() if ev.angleDelta().y() == 0
                       else area.verticalScrollBar())
                QApplication.sendEvent(bar, ev)
                return True
        return False


def install(app):
    """Filter an der Anwendung anmelden (bleibt bis zum Ende bestehen)."""
    app._wheel_guard = WheelGuard(app)
    app.installEventFilter(app._wheel_guard)
