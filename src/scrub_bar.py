"""Fortschrittsbalken zum Spulen (Film und Live-Sendungsleiste).

Verhalten wie man es von Video-Seiten kennt:
- Zeit-Blase folgt der Maus ohne Verzoegerung
- heller "Vorschau"-Bereich bis zur Mausposition
- Balken wird beim Ueberfahren dicker, Griff groesser
- Klicken und Ziehen; gesprungen wird erst beim Loslassen

Signale wie QSlider: sliderPressed beim Druecken, sliderReleased beim Loslassen.
"""

import time

from PySide6.QtCore import Qt, QRectF, QVariantAnimation, QEasingCurve, QPoint
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QSlider, QLabel

import theme

_MARGIN = 8           # Platz links/rechts, damit der Griff nicht abgeschnitten wird
_GROOVE_H = (4.0, 6.0)  # normal / beim Ueberfahren
_HANDLE_R = (5.0, 7.5)


class ScrubBar(QSlider):
    def __init__(self, orientation=Qt.Horizontal, hover_text=None, max_ratio=None, parent=None):
        """hover_text(ratio) -> str | None: Text der Zeit-Blase.
        max_ratio() -> float | None: Ende des erreichbaren Bereichs (Live: "jetzt");
        dahinter wird keine Vorschau gezeichnet."""
        super().__init__(orientation, parent)
        self._hover_text = hover_text
        self._max_ratio = max_ratio
        self._hover_x = None
        self._dragging = False
        self._bubble = None
        self._grow = 0.0
        self._hold_value = None
        self._hold_until = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(120)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setMouseTracking(True)
        self.setMinimumHeight(24)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)  # Pfeiltasten gehoeren dem Player
        self.setStyleSheet("QSlider { background: transparent; }")  # sonst schwarze Player-Palette

    # --- Geometrie -------------------------------------------------------
    def _track(self):
        return _MARGIN, max(1.0, self.width() - 2 * _MARGIN)

    def _ratio_at(self, x: float) -> float:
        left, w = self._track()
        return max(0.0, min(1.0, (x - left) / w))

    def _x_for_ratio(self, r: float) -> float:
        left, w = self._track()
        return left + r * w

    def _value_ratio(self) -> float:
        span = self.maximum() - self.minimum()
        return (self.value() - self.minimum()) / span if span else 0.0

    def _set_from_x(self, x: float):
        r = self._ratio_at(x)
        self.setValue(self.minimum() + round((self.maximum() - self.minimum()) * r))

    # --- Nach dem Springen festhalten -------------------------------------
    def hold(self, seconds: float = 4.0, tolerance: int = 10):
        """Haelt den Balken nach einem Sprung an der Zielstelle, bis die Wiedergabe
        dort angekommen ist (oder die Zeit abgelaufen ist). Verhindert, dass er
        kurz auf die alte Position zurueckzuckt, waehrend das Video nachlaedt."""
        self._hold_value = self.value()
        self._hold_tolerance = tolerance
        self._hold_until = time.monotonic() + seconds

    def cancel_hold(self):
        self._hold_value = None

    def setValue(self, value: int):
        if self._hold_value is not None and not self._dragging:
            if time.monotonic() < self._hold_until and abs(value - self._hold_value) > self._hold_tolerance:
                return
            self._hold_value = None
        super().setValue(value)

    # --- Animation -------------------------------------------------------
    def _on_anim(self, v):
        self._grow = float(v)
        self.update()

    def _animate_to(self, target: float):
        self._anim.stop()
        self._anim.setStartValue(self._grow)
        self._anim.setEndValue(target)
        self._anim.start()

    # --- Zeit-Blase ------------------------------------------------------
    def _ensure_bubble(self):
        win = self.window()
        if self._bubble is None:
            self._bubble = QLabel(win)
            self._bubble.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._bubble.setStyleSheet(theme.qss("""
                QLabel {
                    background: rgba(20, 20, 40, 235);
                    color: @text-1;
                    border: 1px solid rgba(255, 255, 255, 25);
                    border-radius: 6px;
                    padding: 3px 8px;
                    font-size: 13px;
                    font-weight: 600;
                }
            """))
        elif self._bubble.parent() is not win:
            # Balken wurde umgehaengt (z.B. Vollbild/PiP) → Blase mitnehmen
            self._bubble.setParent(win)
        return self._bubble

    def _show_bubble(self, x: float):
        if self._hover_text is None:
            return
        text = self._hover_text(self._ratio_at(x))
        if not text:
            self._hide_bubble()
            return
        b = self._ensure_bubble()
        b.setText(text)
        b.adjustSize()
        win = b.parentWidget()
        anchor = self.mapTo(win, QPoint(int(self._x_for_ratio(self._ratio_at(x))), 0))
        bx = anchor.x() - b.width() // 2
        bx = max(4, min(win.width() - b.width() - 4, bx))
        by = max(4, anchor.y() - b.height() - 2)
        b.move(bx, by)
        b.show()
        b.raise_()

    def _hide_bubble(self):
        if self._bubble is not None:
            self._bubble.hide()

    def hideEvent(self, event):
        self._hide_bubble()
        self._hover_x = None
        self._dragging = False
        super().hideEvent(event)

    # --- Maus ------------------------------------------------------------
    def enterEvent(self, event):
        self._animate_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self._dragging:
            self._hover_x = None
            self._hide_bubble()
            self._animate_to(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.width() == 0:
            super().mousePressEvent(event)
            return
        x = event.position().x()
        self._dragging = True
        self._hold_value = None
        self.sliderPressed.emit()
        self._set_from_x(x)
        self._hover_x = x
        self._show_bubble(x)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        self._hover_x = x
        if self._dragging:
            self._set_from_x(x)
        self._show_bubble(x)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or not self._dragging:
            super().mouseReleaseEvent(event)
            return
        self._set_from_x(event.position().x())
        self._dragging = False
        if not self.rect().contains(event.position().toPoint()):
            self._hover_x = None
            self._hide_bubble()
            self._animate_to(0.0)
        self.sliderReleased.emit()
        self.update()
        event.accept()

    def wheelEvent(self, event):
        event.ignore()  # kein versehentliches Spulen per Mausrad

    # --- Zeichnen --------------------------------------------------------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = self._grow
        gh = _GROOVE_H[0] + (_GROOVE_H[1] - _GROOVE_H[0]) * g
        hr = _HANDLE_R[0] + (_HANDLE_R[1] - _HANDLE_R[0]) * g
        cy = self.height() / 2.0
        left, w = self._track()
        top = cy - gh / 2
        rad = gh / 2
        p.setPen(Qt.NoPen)

        # Hintergrund
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(QRectF(left, top, w, gh), rad, rad)

        # Vorschau bis zur Maus
        if self._hover_x is not None:
            r = self._ratio_at(self._hover_x)
            if self._max_ratio is not None:
                limit = self._max_ratio()
                if limit is not None:
                    r = min(r, max(0.0, limit))
            if r > 0:
                p.setBrush(QColor(255, 255, 255, 80))
                p.drawRoundedRect(QRectF(left, top, r * w, gh), rad, rad)

        vr = self._value_ratio()
        live = QColor(theme.LIVE)

        # Live-Leiste zurueckgespult: Stueck bis "jetzt" zeigen + Strich bei "jetzt"
        limit = self._max_ratio() if self._max_ratio is not None else None
        if limit is not None and limit - vr > 0.004:
            lr = min(1.0, limit)
            behind = QColor(live)
            behind.setAlpha(95)
            p.setBrush(behind)
            p.drawRoundedRect(QRectF(left, top, lr * w, gh), rad, rad)
            p.setBrush(QColor(255, 255, 255, 230))
            tick_h = gh + 8
            p.drawRoundedRect(QRectF(left + lr * w - 1, cy - tick_h / 2, 2, tick_h), 1, 1)

        # Abgespielt
        if vr > 0:
            p.setBrush(live)
            p.drawRoundedRect(QRectF(left, top, vr * w, gh), rad, rad)

        # Griff
        p.setBrush(live)
        p.drawEllipse(QRectF(left + vr * w - hr, cy - hr, 2 * hr, 2 * hr))
        p.end()
