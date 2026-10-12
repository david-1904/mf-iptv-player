"""
Kategorie-Panel: eigene Spalte (angedockt) oder Overlay ueber der Senderliste.

Ersetzt das fruehere Inline-Dropdown. Zeigt alle sichtbaren Kategorien mit
Anzahl, filterbar per Suchfeld. Welche Darstellung gilt, entscheidet
CategoriesMixin._update_category_panel_mode().
"""
from PySide6.QtWidgets import (
    QFrame, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QStyledItemDelegate, QStyle, QAbstractItemView,
)
from PySide6.QtCore import Qt, Signal, QSize, QRect
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter

from i18n import _tr
from layout_constants import HEADER_BAND_HEIGHT, HEADER_BAND_QSS

_ROLE_INDEX = Qt.UserRole        # Index in der Kategorie-Liste des Mixins
_ROLE_CAT_ID = Qt.UserRole + 1
_ROLE_COUNT = Qt.UserRole + 2

_ROW_HEIGHT = 36


class _CategoryDelegate(QStyledItemDelegate):
    """Zeile: Name links (elidiert), Anzahl rechts; Auswahl mit Akzentbalken."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hovered_row = -1

    def sizeHint(self, option, index):
        # Breite bewusst minimal: die Zeile fuellt ohnehin den Viewport. Eine aus
        # option.rect uebernommene Breite haelt sich sonst selbst fest und ragt
        # unter die Scrollbar, sobald diese erscheint.
        return QSize(1, _ROW_HEIGHT)

    def paint(self, painter: QPainter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        r = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hovered = index.row() == self.hovered_row

        if selected:
            painter.fillRect(r, QColor(0, 120, 212, 34))
            painter.fillRect(QRect(r.left(), r.top() + 6, 3, r.height() - 12), QColor("#0078d4"))
        elif hovered:
            painter.fillRect(r, QColor(255, 255, 255, 8))

        count = index.data(_ROLE_COUNT)
        count_text = str(count) if count is not None else ""

        cf = QFont(option.font)
        cf.setPixelSize(11)
        cfm = QFontMetrics(cf)
        count_w = cfm.horizontalAdvance(count_text) if count_text else 0

        left = r.left() + 16
        right = r.right() - 12
        name_rect = QRect(left, r.top(), right - left - (count_w + 10 if count_w else 0), r.height())

        nf = QFont(option.font)
        nf.setPixelSize(13)
        nf.setWeight(QFont.DemiBold if selected else QFont.Normal)
        painter.setFont(nf)
        painter.setPen(QColor("#ffffff") if selected else QColor("#d6d6e0"))
        name = QFontMetrics(nf).elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, name_rect.width())
        painter.drawText(name_rect, Qt.AlignVCenter | Qt.AlignLeft, name)

        if count_text:
            painter.setFont(cf)
            painter.setPen(QColor("#a6a6b8") if selected else QColor("#8a8aa0"))
            painter.drawText(QRect(right - count_w, r.top(), count_w, r.height()),
                             Qt.AlignVCenter | Qt.AlignRight, count_text)
        painter.restore()


class CategoryPanel(QFrame):
    """Kategorie-Liste mit Suche, Anzahl und 'Kategorien verwalten'."""

    category_chosen = Signal(int)     # Index in den Kategorie-Items des Mixins
    manage_requested = Signal()
    dock_toggle_requested = Signal()  # Andocken/Einklappen umschalten
    dismissed = Signal()              # Esc im Overlay

    def __init__(self, parent=None):
        super().__init__(parent)
        from ui_builder import _svg_icon

        self.setObjectName("categoryPanel")
        self._docked = False
        self._apply_frame_style()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Kopfzeile: Titel + Andocken/Einklappen (gleiche Hoehe wie die Koepfe
        # von Senderliste und Player -> durchgehende Leiste)
        head_w = QWidget()
        head_w.setObjectName("categoryPanelHead")
        head_w.setFixedHeight(HEADER_BAND_HEIGHT)
        head_w.setStyleSheet(f"#categoryPanelHead {{ {HEADER_BAND_QSS} }}")
        head = QHBoxLayout(head_w)
        head.setContentsMargins(16, 0, 6, 0)
        head.setSpacing(4)
        title = QLabel(_tr("Kategorien").upper())
        title.setStyleSheet("color: #8a8aa0; font-size: 11px; font-weight: 600; "
                            "letter-spacing: 1px; background: transparent; border: none;")
        head.addWidget(title)
        head.addStretch()
        self._dock_btn = QPushButton()
        self._dock_btn.setIcon(_svg_icon("panel-left.svg", 16))
        self._dock_btn.setIconSize(QSize(16, 16))
        self._dock_btn.setFixedSize(28, 28)
        self._dock_btn.setCursor(Qt.PointingHandCursor)
        self._dock_btn.setStyleSheet("""
            QPushButton { background: transparent; border: none; border-radius: 6px; }
            QPushButton:hover { background: rgba(255, 255, 255, 14); }
        """)
        self._dock_btn.clicked.connect(self.dock_toggle_requested)
        head.addWidget(self._dock_btn)
        lay.addWidget(head_w)

        # Suchfeld
        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr("Kategorie suchen…"))
        self.search.addAction(_svg_icon("search.svg", 14), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setStyleSheet("""
            QLineEdit {
                padding: 6px 6px;
                background: rgba(255, 255, 255, 8);
                border: 1px solid rgba(255, 255, 255, 10);
                border-radius: 8px;
                color: #ededf2;
                font-size: 13px;
            }
            QLineEdit:focus { border-color: #0078d4; }
        """)
        self.search.textChanged.connect(self._apply_filter)
        self.search.returnPressed.connect(self._choose_first_visible)
        self.search.installEventFilter(self)
        search_box = QHBoxLayout()
        search_box.setContentsMargins(12, 10, 12, 8)
        search_box.addWidget(self.search)
        lay.addLayout(search_box)

        # Liste
        self.list = QListWidget()
        self._delegate = _CategoryDelegate(self.list)
        self.list.setItemDelegate(self._delegate)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(18)
        self.list.setMouseTracking(True)
        self.list.viewport().installEventFilter(self)
        self.list.setStyleSheet("""
            QListWidget { background: transparent; border: none; outline: 0; }
            QScrollBar:vertical { background: transparent; width: 8px; }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 40); border-radius: 4px; min-height: 30px;
            }
            QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 80); }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        self.list.itemClicked.connect(self._on_item_activated)
        self.list.itemActivated.connect(self._on_item_activated)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(lambda _pos: self.manage_requested.emit())
        lay.addWidget(self.list, stretch=1)

        self._empty_label = QLabel(_tr("Keine Treffer"))
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setStyleSheet("color: #8a8aa0; font-size: 12px; padding: 16px; "
                                        "background: transparent; border: none;")
        self._empty_label.hide()
        lay.addWidget(self._empty_label)

        # Fusszeile
        manage = QPushButton(_tr("Kategorien verwalten"))
        manage.setCursor(Qt.PointingHandCursor)
        manage.setStyleSheet("""
            QPushButton {
                text-align: left; padding: 10px 16px; margin: 0;
                border: none; border-top: 1px solid rgba(255, 255, 255, 8); border-radius: 0;
                background: transparent; color: #8a8aa0; font-size: 12px;
            }
            QPushButton:hover { background: rgba(255, 255, 255, 6); color: #ededf2; }
        """)
        manage.clicked.connect(self.manage_requested)
        lay.addWidget(manage)

    # ── Darstellung ──────────────────────────────────────────

    def _apply_frame_style(self):
        # Angedockt: gleicher Untergrund wie die Senderliste, nur Trennlinie
        bg = "transparent" if self._docked else "#0e0e22"
        self.setStyleSheet(f"""
            #categoryPanel {{
                background: {bg};
                border: none;
                border-right: 1px solid rgba(255, 255, 255, 10);
            }}
        """)

    def set_docked(self, docked: bool):
        self._docked = docked
        self._apply_frame_style()
        self._dock_btn.setToolTip(_tr("Kategorien einklappen") if docked
                                  else _tr("Kategorien als Spalte anheften"))

    # ── Daten ────────────────────────────────────────────────

    def set_items(self, items: list[tuple[str, str]], current: int,
                  counts: dict[str, int] | None = None):
        """items: (Name, Kategorie-ID) in Anzeigereihenfolge."""
        self.list.clear()
        for i, (name, cat_id) in enumerate(items):
            it = QListWidgetItem(name)
            it.setData(_ROLE_INDEX, i)
            it.setData(_ROLE_CAT_ID, cat_id)
            if counts and cat_id in counts:
                it.setData(_ROLE_COUNT, counts[cat_id])
            it.setToolTip(name)
            self.list.addItem(it)
        self.set_current(current)
        self._apply_filter(self.search.text())

    def set_counts(self, counts: dict[str, int]):
        for i in range(self.list.count()):
            it = self.list.item(i)
            cat_id = it.data(_ROLE_CAT_ID)
            if cat_id in counts:
                it.setData(_ROLE_COUNT, counts[cat_id])

    def set_count(self, cat_id: str, count: int):
        self.set_counts({cat_id: count})

    def set_current(self, index: int):
        if 0 <= index < self.list.count():
            self.list.setCurrentRow(index)
            self.list.scrollToItem(self.list.item(index), QAbstractItemView.PositionAtCenter)
        else:
            self.list.clearSelection()

    # ── Interaktion ──────────────────────────────────────────

    def open_for_input(self):
        """Overlay geoeffnet: Suchfeld fokussieren, aktuelle Kategorie zeigen."""
        cur = self.list.currentItem()
        if cur and not cur.isHidden():
            self.list.scrollToItem(cur, QAbstractItemView.PositionAtCenter)
        self.search.setFocus()
        self.search.selectAll()

    def _apply_filter(self, text: str):
        needle = text.strip().lower()
        visible = 0
        for i in range(self.list.count()):
            it = self.list.item(i)
            hide = bool(needle) and needle not in it.text().lower()
            it.setHidden(hide)
            if not hide:
                visible += 1
        self._empty_label.setVisible(visible == 0 and self.list.count() > 0)

    def _choose_first_visible(self):
        cur = self.list.currentItem()
        if cur and not cur.isHidden() and not self.search.text().strip():
            self._on_item_activated(cur)
            return
        for i in range(self.list.count()):
            it = self.list.item(i)
            if not it.isHidden():
                self._on_item_activated(it)
                return

    def _on_item_activated(self, item: QListWidgetItem):
        self.list.setCurrentItem(item)
        self.category_chosen.emit(item.data(_ROLE_INDEX))

    def eventFilter(self, obj, event):
        et = event.type()
        lst = getattr(self, "list", None)
        if lst is None:  # Filter feuert schon waehrend des Aufbaus
            return super().eventFilter(obj, event)
        if obj is lst.viewport():
            if et == event.Type.MouseMove:
                item = self.list.itemAt(event.position().toPoint())
                row = self.list.row(item) if item else -1
                if row != self._delegate.hovered_row:
                    self._delegate.hovered_row = row
                    self.list.viewport().update()
            elif et == event.Type.Leave and self._delegate.hovered_row != -1:
                self._delegate.hovered_row = -1
                self.list.viewport().update()
        elif obj is self.search and et == event.Type.KeyPress:
            if event.key() in (Qt.Key_Down, Qt.Key_Up):
                # Pfeiltasten aus dem Suchfeld in die Liste weiterreichen
                self.list.setFocus()
                rows = [i for i in range(self.list.count()) if not self.list.item(i).isHidden()]
                cur = self.list.currentRow()
                if rows and cur not in rows:
                    self.list.setCurrentRow(rows[0])
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and not self._docked:
            self.dismissed.emit()
            return
        super().keyPressEvent(event)
