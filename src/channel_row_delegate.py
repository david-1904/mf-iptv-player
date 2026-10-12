"""
Zweizeilige Live-Senderzeile: Logo | Name / laufende Sendung + Fortschritt.

Laufender Sender (orange Balken) und Auswahl (blaue Flaeche) sind bewusst
getrennt markiert. Das Catchup-Symbol erscheint nur bei Hover/Auswahl.
Andere Listen (Suche, Favoriten, Grid) zeichnet der Standard-Delegate.
"""
import time

from PySide6.QtWidgets import QStyledItemDelegate, QStyle
from PySide6.QtCore import Qt, QSize, QRect, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QIcon

from xtream_api import LiveStream
import theme

CHANNEL_ROW_HEIGHT = 58
LOGO_SIZE = 40
_PAD_LEFT = 12
_GAP = 12
_PAD_RIGHT = 12
_CATCHUP_W = 24          # Platz rechts fuer das Catchup-Symbol (nur bei Hover/Auswahl)

# Platz neben dem Namen, fuer die Breitenmessung der Liste
CHANNEL_ROW_CHROME_WIDTH = _PAD_LEFT + LOGO_SIZE + _GAP + _CATCHUP_W + _PAD_RIGHT

_STAR = "★ "


def channel_name_font(base: QFont) -> QFont:
    f = QFont(base)
    f.setFamily("Fira Sans")
    f.setPixelSize(14)
    f.setWeight(QFont.Medium)
    return f


def current_entry(entries, now: float | None = None):
    """Laufende Sendung aus einer EPG-Liste (oder None)."""
    if not entries:
        return None
    now = now or time.time()
    for e in entries:
        if e.start_timestamp <= now < e.stop_timestamp:
            return e
    return None


class ChannelRowDelegate(QStyledItemDelegate):
    def __init__(self, parent=None, main_window=None):
        super().__init__(parent)
        self._mw = main_window
        self._hovered_row = -1

    # ── Hilfen ───────────────────────────────────────────────

    def _is_channel_row(self, data) -> bool:
        return isinstance(data, LiveStream) and getattr(self._mw, "current_mode", None) == "live"

    def _is_playing(self, data) -> bool:
        mw = self._mw
        return (getattr(mw, "_current_stream_type", None) == "live"
                and getattr(mw, "_current_playing_stream_id", None) == data.stream_id)

    def _now_entry(self, data):
        cache = getattr(self._mw, "_epg_cache", {}) or {}
        return current_entry(cache.get(data.stream_id))

    def _right_margin(self, stream) -> int:
        """Kompatibilitaet: reservierte Breite rechts (Tooltip-Berechnung)."""
        return _CATCHUP_W if getattr(stream, "tv_archive", False) else 0

    def tooltip_text(self, item, rect_width: int) -> str:
        """Voller Name, falls abgeschnitten, plus laufende Sendung."""
        data = item.data(Qt.UserRole)
        if not self._is_channel_row(data):
            return ""
        lines = []
        text_w = rect_width - CHANNEL_ROW_CHROME_WIDTH
        fm = QFontMetrics(channel_name_font(self.parent().font()))
        if fm.horizontalAdvance(item.text()) > text_w:
            lines.append(item.text())
        entry = self._now_entry(data)
        if entry:
            start = time.strftime("%H:%M", time.localtime(entry.start_timestamp))
            stop = time.strftime("%H:%M", time.localtime(entry.stop_timestamp))
            lines.append(f"{start} – {stop}  {entry.title}")
        return "\n".join(lines)

    # ── Qt ───────────────────────────────────────────────────

    def sizeHint(self, option, index):
        if self._is_channel_row(index.data(Qt.UserRole)):
            # Minimale Breite: Zeile fuellt den Viewport; option.rect wuerde sich
            # sonst selbst festhalten und unter die Scrollbar ragen
            return QSize(1, CHANNEL_ROW_HEIGHT)
        return super().sizeHint(option, index)

    def paint(self, painter: QPainter, option, index):
        data = index.data(Qt.UserRole)
        if not self._is_channel_row(data):
            super().paint(painter, option, index)
            return

        r = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hovered = index.row() == self._hovered_row
        playing = self._is_playing(data)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        # Hintergrund + Markierungen
        # "Laeuft" hat Vorrang vor "ausgewaehlt": blau nur fuer einen anderen Sender
        if playing:
            painter.fillRect(r, QColor(232, 105, 26, 16))
        elif selected:
            painter.fillRect(r, QColor(0, 120, 212, 34))
        elif hovered:
            painter.fillRect(r, QColor(255, 255, 255, 8))
        if playing:
            painter.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(theme.LIVE))
        elif selected:
            painter.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(theme.ACCENT))
        painter.fillRect(QRect(r.left(), r.bottom(), r.width(), 1), QColor(255, 255, 255, 6))

        # Logo
        logo_rect = QRect(r.left() + _PAD_LEFT, r.top() + (r.height() - LOGO_SIZE) // 2,
                          LOGO_SIZE, LOGO_SIZE)
        icon = index.data(Qt.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, logo_rect, Qt.AlignCenter)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 10))
            painter.drawRoundedRect(QRectF(logo_rect), 8, 8)
            initials = "".join(w[0] for w in data.name.split()[:2] if w).upper()[:2]
            f = QFont(option.font)
            f.setPixelSize(13)
            f.setWeight(QFont.DemiBold)
            painter.setFont(f)
            painter.setPen(QColor(theme.TEXT_3))
            painter.drawText(logo_rect, Qt.AlignCenter, initials)

        # Catchup-Symbol nur bei Hover/Auswahl
        show_catchup = getattr(data, "tv_archive", False) and (hovered or selected)
        text_left = logo_rect.right() + 1 + _GAP
        text_right = r.right() - _PAD_RIGHT - (_CATCHUP_W if show_catchup else 0)
        text_w = max(10, text_right - text_left)

        if show_catchup:
            from ui_builder import _catchup_icon
            px = _catchup_icon()
            if not px.isNull():
                painter.setOpacity(0.8)
                painter.drawPixmap(r.right() - _PAD_RIGHT - px.width(),
                                   r.top() + (r.height() - px.height()) // 2, px)
                painter.setOpacity(1.0)

        # Texte
        entry = self._now_entry(data)
        name_font = channel_name_font(option.font)
        name_fm = QFontMetrics(name_font)
        sub_font = QFont(option.font)
        sub_font.setPixelSize(12)
        sub_fm = QFontMetrics(sub_font)

        text = index.data(Qt.DisplayRole) or data.name
        star = text.startswith(_STAR)
        if star:
            text = text[len(_STAR):]

        if entry:
            block_h = name_fm.height() + 2 + sub_fm.height() + 5 + 3
            top = r.top() + (r.height() - block_h) // 2
        else:
            top = r.top() + (r.height() - name_fm.height()) // 2

        x = text_left
        painter.setFont(name_font)
        if star:
            painter.setPen(QColor(theme.GOLD))
            painter.drawText(QRect(x, top, text_w, name_fm.height()), Qt.AlignLeft | Qt.AlignVCenter, "★")
            x += name_fm.horizontalAdvance("★ ")
        painter.setPen(QColor("#ffffff") if (selected or playing or hovered) else QColor(theme.TEXT_1))
        painter.drawText(QRect(x, top, text_right - x, name_fm.height()), Qt.AlignLeft | Qt.AlignVCenter,
                         name_fm.elidedText(text, Qt.ElideRight, text_right - x))

        if entry:
            y = top + name_fm.height() + 2
            painter.setFont(sub_font)
            painter.setPen(QColor(theme.TEXT_2))
            painter.drawText(QRect(text_left, y, text_w, sub_fm.height()), Qt.AlignLeft | Qt.AlignVCenter,
                             sub_fm.elidedText(entry.title, Qt.ElideRight, text_w))
            # Fortschritt der laufenden Sendung: neutral, orange nur beim
            # laufenden Sender (sonst verliert "orange = laeuft" seine Wirkung)
            dur = entry.stop_timestamp - entry.start_timestamp
            if dur > 0:
                frac = max(0.0, min(1.0, (time.time() - entry.start_timestamp) / dur))
                bar_y = y + sub_fm.height() + 5
                bar_w = text_w
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(255, 255, 255, 20))
                painter.drawRoundedRect(QRectF(text_left, bar_y, bar_w, 3), 1.5, 1.5)
                painter.setBrush(QColor(theme.LIVE) if playing else QColor(255, 255, 255, 97))
                painter.drawRoundedRect(QRectF(text_left, bar_y, bar_w * frac, 3), 1.5, 1.5)

        painter.restore()
