"""
Kategorien & Navigation: Laden, Filtern, Sortieren, Verstecken
"""
import asyncio
import aiohttp

from PySide6.QtWidgets import (
    QListWidget, QListWidgetItem, QAbstractItemView,
    QScroller, QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QWidget, QCheckBox
)
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QIcon, QPixmap, QPainter, QFont, QFontMetrics, QColor

from xtream_api import LiveStream, VodStream, Series
from favorites_manager import Favorite
from i18n import _tr
from layout_constants import (
    LIVE_CHANNEL_AREA_MIN_WIDTH, LIVE_CHANNEL_AREA_CONTENT_MAX_WIDTH,
    GRID_MIN_CELL_WIDTH, GRID_TARGET_CELL_WIDTH, GRID_POSTER_ASPECT_RATIO,
    GRID_TITLE_AREA_HEIGHT, GRID_CELL_HORIZONTAL_PADDING,
    CATEGORY_PANEL_WIDTH, CATEGORY_PANEL_MAX_WIDTH, CATEGORY_PANEL_WIDTH_RATIO,
    CATEGORY_PANEL_OVERLAY_MAX_WIDTH,
    CATEGORY_PANEL_DOCK_MIN_WIDTH_LIVE, CATEGORY_PANEL_DOCK_MIN_WIDTH_GRID,
    CATEGORY_PANEL_DOCK_HYSTERESIS,
)
from channel_row_delegate import CHANNEL_ROW_CHROME_WIDTH, LOGO_SIZE, channel_name_font
import theme


class CategoriesMixin:

    def _save_detail_layout(self):
        """Speichert das aktuelle Player-/Spalten-Layout vor dem Oeffnen einer
        VOD-/Serien-Detailansicht, damit es exakt wiederhergestellt werden kann."""
        # Bei bereits offener Detailansicht nicht ueberschreiben, sonst ginge der
        # urspruengliche Layout-Zustand (z.B. Live-TV side-by-side) verloren.
        if getattr(self, "_detail_saved_layout", None):
            return
        self._detail_saved_layout = {
            "min": self.channel_area.minimumWidth(),
            "max": self.channel_area.maximumWidth(),
            "channel_visible": self.channel_area.isVisible(),
            "player_visible": self.player_area.isVisible(),
        }

    def _restore_detail_layout(self):
        """Stellt das vor einer Detailansicht gespeicherte Layout wieder her.
        No-op wenn keine Detailansicht offen war."""
        saved = getattr(self, "_detail_saved_layout", None)
        if not saved:
            return
        self._detail_saved_layout = None
        self.channel_area.setMinimumWidth(saved["min"])
        self.channel_area.setMaximumWidth(saved["max"])
        if saved["channel_visible"]:
            self.channel_area.show()
        else:
            self.channel_area.hide()
        if saved["player_visible"]:
            self.player_area.show()

    def _switch_mode(self, mode: str):
        if mode == "search" and self.current_mode != "search":
            self._last_mode_before_search = self.current_mode
        if mode != "search":
            # Fuer die Suche ggf. voruebergehend aufgeklappte Sidebar zurueck
            self._restore_sidebar_state()
        # Navigation aus den Einstellungen heraus: Hauptseite wieder nach vorn
        # (sonst wechselt der Modus nur unsichtbar im Hintergrund)
        if self.api is not None and self.content_stack.currentWidget() is not self.main_page:
            self.content_stack.setCurrentWidget(self.main_page)
        self.current_mode = mode
        # Session-Modus merken
        if mode in ("live", "vod", "series"):
            account = self.account_manager.get_selected()
            if account:
                self.session_manager.save_mode(account.name, mode)
        # Falls eine VOD/Serien-Detailansicht offen war und der Nutzer sie NICHT
        # ueber "Zurueck" verlaesst (sondern per Suche/Moduswechsel), das dort
        # ausgeblendete Player-/Spalten-Layout wiederherstellen. Sonst bleibt der
        # Player versteckt und die feste Spalte "schwebt" zentriert im Fenster.
        self._restore_detail_layout()
        # Detailpanel schliessen bei Moduswechsel
        self._hide_channel_detail()
        self.status_bar.clearMessage()
        self._update_live_idle_panel()

        # Buttons aktualisieren
        self.btn_live.setChecked(mode == "live")
        self.btn_vod.setChecked(mode == "vod")
        self.btn_series.setChecked(mode == "series")
        self.btn_favorites.setChecked(mode == "favorites")
        self.btn_history.setChecked(mode == "history")
        self.btn_recordings.setChecked(mode == "recordings")
        self.btn_epg_search.setChecked(mode == "epg_search")

        # Kategorie-Panel/-Kopf nur bei Live/VOD/Serien
        self._update_category_panel_mode()

        # Favoriten-Filter nur im Favoriten-Modus
        self.fav_filter_row.setVisible(mode == "favorites")

        # Such-Filter nur im Suchmodus
        self.search_filter_row.setVisible(mode == "search")
        if mode == "favorites":
            self._set_fav_filter(None)  # Filter zurücksetzen auf "Alle"

        # Sortierung nur bei VOD/Serien anzeigen
        self.sort_widget.setVisible(mode in ("vod", "series"))

        # Detail-Ansichten zuruecksetzen (außer im EPG-Suche-Modus)
        if mode != "epg_search":
            self.channel_stack.setCurrentIndex(0)
            # EPG-Suche verlassen: Breite zurücksetzen
            if self.current_mode == "epg_search":
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, self._refresh_player_layout)

        # Player-Layout anpassen wenn Player laeuft
        if self.player_area.isVisible() and not self._player_maximized:
            is_grid_mode = mode in ("vod", "series", "favorites", "history", "recordings")
            if is_grid_mode:
                # Grid-Modus: Kanalliste voll breit, Player als PiP
                self.channel_area.show()
                self.channel_area.setMinimumWidth(0)
                self.channel_area.setMaximumWidth(16777215)
                if not self._pip_mode:
                    self._enter_pip_mode()
            elif self._current_stream_type == "vod":
                # Film laeuft + Wechsel zu Live/etc: Kanalliste anzeigen, side-by-side
                self.channel_area.show()
                self.channel_area.setFixedWidth(self._live_channel_width())
                if self._pip_mode:
                    self._exit_pip_mode()
            else:
                # Live laeuft: normal side-by-side
                self.channel_area.show()
                if self._pip_mode:
                    self._exit_pip_mode()

        # Bei Wechsel zu Live: Hover-Overlay einblenden wenn Stream laeuft
        if mode == "live" and getattr(self, "_current_stream_type", None) == "live":
            from PySide6.QtCore import QTimer
            QTimer.singleShot(300, self._show_info_overlay_zap)

        if mode == "epg_search":
            self.channel_stack.setCurrentIndex(3)
            self.epg_panel.setVisible(False)
            # Breiter als normale Senderliste — Badges + Titel brauchen mehr Platz
            current_w = self.channel_area.width()
            self.channel_area.setFixedWidth(max(current_w, 420))
            self._epg_search_open()
        elif mode == "favorites":
            self._load_favorites()
        elif mode == "history":
            self._load_history()
        elif mode == "recordings":
            self._load_recordings()
        elif mode == "search":
            # Liste fuer Suchmodus vorbereiten
            QScroller.ungrabGesture(self.channel_list.viewport())
            self.channel_list.setViewMode(QListWidget.ListMode)
            self.channel_list.setIconSize(QSize(0, 0))
            self.channel_list.setGridSize(QSize())
            self.channel_list.setResizeMode(QListWidget.Fixed)
            self.channel_list.setWordWrap(True)
            self.channel_list.setSpacing(0)
            self.channel_list.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
            self._apply_channel_list_style(grid_mode=False)
            self.epg_panel.setVisible(False)
            self.channel_list.clear()
            self.status_bar.showMessage(_tr("Enter drücken zum Suchen"))
            # Aktiven Filter-Chip visuell korrekt rendern (ohne Suche neu zu triggern)
            fkey = getattr(self, "_search_filter", "all")
            for k, btn in getattr(self, "_search_filter_buttons", {}).items():
                btn.setProperty("active", "true" if k == fkey else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        else:
            # Sofort Loading-Zustand zeigen (nicht auf async warten)
            self.channel_list.clear()
            self.channel_list.hide()
            self.epg_panel.hide()
            self._loading_text.setText(_tr("Lade…"))
            self.channel_loading.show()
            asyncio.ensure_future(self._load_categories())

    async def _load_categories(self):
        if not self.api:
            return

        # Falls das Kategorie-Overlay offen war, schliessen
        self._close_category_list()

        self._show_loading(_tr("Lade Kategorien…"))

        try:
            if self.current_mode == "live":
                if not self.live_categories:
                    self.live_categories = await self.api.get_live_categories()
                categories = self.live_categories
            elif self.current_mode == "vod":
                if not self.vod_categories:
                    self.vod_categories = await self.api.get_vod_categories()
                categories = self.vod_categories
            else:
                if not self.series_categories:
                    self.series_categories = await self.api.get_series_categories()
                categories = self.series_categories

            # Versteckte Kategorien filtern + leere Namen ausfiltern
            account = self.account_manager.get_selected()
            account_name = account.name if account else ""
            visible_cats = self._visible_categories(categories)
            self._category_items = [(cat.category_name, cat.category_id) for cat in visible_cats]

            # Session-Restore: letzte Kategorie wiederfinden
            session = self.session_manager.get(account_name, self.current_mode)
            target_cat_idx = 0
            if session and visible_cats:
                saved_cat_id = session.get("category_id")
                for i, cat in enumerate(visible_cats):
                    if cat.category_id == saved_cat_id:
                        target_cat_idx = i
                        break

            self._current_category_index = target_cat_idx if visible_cats else -1
            self.category_panel.set_items(
                self._category_items, self._current_category_index,
                self._category_counts_for(self.current_mode))
            self._update_category_header()
            asyncio.ensure_future(self._load_category_counts(self.current_mode))

            if visible_cats:
                target_cat = visible_cats[target_cat_idx]
                await self._load_items(target_cat.category_id)
                if session:
                    self._restore_session_item(session)

            self._hide_loading()
            # Erststart/neuer Account: ohne wiederhergestellten Sender gehoert
            # rechts der Platzhalter hin, sonst laeuft die Liste ueber die volle Breite
            if self.current_mode == "live":
                self._update_live_idle_panel()
        except Exception as e:
            self._show_loading_error(str(e))

    def _visible_categories(self, categories) -> list:
        """Ohne ausgeblendete und namenlose Kategorien (aktueller Modus)."""
        account = self.account_manager.get_selected()
        account_name = account.name if account else ""
        return [
            cat for cat in categories
            if cat.category_name.strip()
            and not self.hidden_categories_manager.is_hidden(account_name, self.current_mode, cat.category_id)
        ]

    def _sort_items(self, items):
        """Sortiert VOD/Serien-Items nach aktueller Sortierauswahl"""
        sort_index = self.sort_combo.currentIndex()
        if sort_index == 0:  # Standard
            return items
        elif sort_index == 1:  # Zuletzt hinzugefuegt
            return sorted(items, key=lambda x: x.added or "", reverse=True)
        elif sort_index == 2:  # Bewertung (beste zuerst)
            def rating_key(x):
                try:
                    return float(x.rating) if x.rating else 0.0
                except ValueError:
                    return 0.0
            return sorted(items, key=rating_key, reverse=True)
        elif sort_index == 3:  # A - Z
            return sorted(items, key=lambda x: x.name.lower())
        elif sort_index == 4:  # Z - A
            return sorted(items, key=lambda x: x.name.lower(), reverse=True)
        return items

    def _on_sort_changed(self):
        """Sortierung geaendert - Kategorie neu laden"""
        self.app_settings.set("vod_sort_index", self.sort_combo.currentIndex())
        if self.current_mode not in ("vod", "series"):
            return
        if self._current_category_index < 0:
            return
        _, cat_id = self._category_items[self._current_category_index]
        asyncio.ensure_future(self._load_items(cat_id))

    # ── Kategorie-Panel ──────────────────────────────────────

    def _category_panel_dock_wanted(self) -> bool:
        mode = self.current_mode
        if mode not in ("live", "vod", "series"):
            return False
        # Rein nach verfuegbarer Breite (kein eigener Schalter). Eingeklappte
        # Sidebar macht die Hauptseite breiter und kann die Spalte so einblenden.
        min_w = CATEGORY_PANEL_DOCK_MIN_WIDTH_LIVE if mode == "live" else CATEGORY_PANEL_DOCK_MIN_WIDTH_GRID
        if self._category_panel_docked:
            min_w -= CATEGORY_PANEL_DOCK_HYSTERESIS  # nicht flackern beim Ziehen
        return self.main_page.width() >= min_w

    def _category_panel_width(self) -> int:
        """Breite der angedockten Spalte: waechst mit dem Fenster (240-300px)."""
        return max(CATEGORY_PANEL_WIDTH,
                   min(CATEGORY_PANEL_MAX_WIDTH, int(self.main_page.width() * CATEGORY_PANEL_WIDTH_RATIO)))

    def _category_panel_extra_width(self) -> int:
        """Zusatzbreite der Live-Senderspalte fuer das angedockte Panel."""
        if self._category_panel_docked and self.current_mode == "live":
            return self._category_panel_width()
        return 0

    def _update_category_panel_mode(self):
        """Andocken/Overlay je nach Modus, Fensterbreite und Nutzerwahl.
        Wird auch bei jedem Resize aufgerufen (Breiten skalieren mit)."""
        relevant = self.current_mode in ("live", "vod", "series")
        docked = relevant and self._category_panel_dock_wanted()
        panel = self.category_panel
        state_changed = docked != self._category_panel_docked
        width_changed = docked and panel.width() != self._category_panel_width()
        if state_changed:
            self._category_panel_docked = docked
            if docked:
                panel.setGraphicsEffect(None)
                panel.search.clear()
                self._channel_page_hbox.insertWidget(0, panel)
            else:
                self._channel_page_hbox.removeWidget(panel)
                from PySide6.QtWidgets import QGraphicsDropShadowEffect
                shadow = QGraphicsDropShadowEffect(panel)
                shadow.setBlurRadius(32)
                shadow.setOffset(6, 0)
                shadow.setColor(QColor(0, 0, 0, 170))
                panel.setGraphicsEffect(shadow)
            panel.set_docked(docked)
        if docked:
            panel.setFixedWidth(self._category_panel_width())
        # Live-Spalte: Panelbreite + mit dem Fenster wachsende Senderliste
        if (self.current_mode == "live" and self.channel_area.isVisible()
                and not self.channel_detail_panel.isVisible()
                and (self.player_area.isVisible() or self.live_idle_panel.isVisible())
                and not self._pip_mode):
            w = self._live_channel_width()
            if self.channel_area.width() != w:
                self.channel_area.setFixedWidth(w)
        if (state_changed or width_changed) and self.current_mode in ("vod", "series"):
            QTimer.singleShot(0, self._update_grid_size)
        panel.setVisible(docked)
        # Kopf der Senderspalte bleibt immer stehen (Teil der Kopfleiste);
        # angedockt ist er reine Anzeige, sonst oeffnet er das Overlay
        self.category_row.setVisible(relevant)
        btn = self.category_btn
        btn.setProperty("docked", "true" if docked else "false")
        btn.setCursor(Qt.ArrowCursor if docked else Qt.PointingHandCursor)
        btn.setIcon(QIcon() if docked else self._category_btn_icon())
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        self._update_category_header()

    def _category_btn_icon(self) -> QIcon:
        icon = getattr(self, "_category_btn_icon_cache", None)
        if icon is None:
            from ui_builder import _svg_icon
            icon = self._category_btn_icon_cache = _svg_icon("list.svg", 16, right_pad=8)
        return icon

    def _position_category_overlay(self):
        nav = self.channel_nav_widget
        w = min(CATEGORY_PANEL_OVERLAY_MAX_WIDTH, max(200, nav.width() - 48))
        self.category_panel.setFixedWidth(w)
        self.category_panel.setGeometry(nav.x(), nav.y(), w, nav.height())

    def _open_category_overlay(self):
        if self._category_panel_docked or not self._category_items:
            return
        self._position_category_overlay()
        self.category_panel.show()
        self.category_panel.raise_()
        self.category_panel.open_for_input()
        self._update_category_header()

    def _category_overlay_open(self) -> bool:
        return not self._category_panel_docked and self.category_panel.isVisible()

    def _toggle_category_list(self):
        """Kategorie-Kopf geklickt: Overlay auf/zu (angedockt: Suche fokussieren)."""
        if self._category_panel_docked:
            self.category_panel.open_for_input()
        elif self._category_overlay_open():
            self._close_category_list()
        else:
            self._open_category_overlay()

    def _close_category_list(self):
        """Schliesst das Kategorie-Overlay (angedockt bleibt es stehen)."""
        if self._category_overlay_open():
            self.category_panel.hide()
            self.category_panel.setFixedWidth(CATEGORY_PANEL_WIDTH)
            self.category_panel.search.clear()
            self.channel_list.setFocus()
        self._update_category_header()

    def _update_category_header(self):
        if 0 <= self._current_category_index < len(self._category_items):
            name, cat_id = self._category_items[self._current_category_index]
            count = (self._category_counts_for(self.current_mode) or {}).get(cat_id)
            text = f"{name}   ·   {count}" if count is not None else name
        elif self._category_items:
            text = _tr("Kategorie wählen")
        else:
            text = _tr("Keine Kategorien")
        self.category_btn.setText(text)

    def _on_category_chosen(self, index: int):
        """Kategorie im Panel gewaehlt."""
        if not (0 <= index < len(self._category_items)):
            return
        self._current_category_index = index
        _, cat_id = self._category_items[index]
        self._close_category_list()
        # Das Programm liegt ueber der Senderliste — neue Kategorie heisst: Liste zeigen
        self._hide_channel_detail()
        self._update_category_header()
        asyncio.ensure_future(self._load_items(cat_id))

    def _category_counts_for(self, mode: str) -> dict[str, int] | None:
        if getattr(self, "_category_counts_api", None) is not self.api:
            return None
        return getattr(self, "_category_counts", {}).get(mode)

    def _set_category_counts(self, api, mode: str, counts: dict[str, int]):
        if getattr(self, "_category_counts_api", None) is not api:
            self._category_counts_api = api
            self._category_counts = {}
        self._category_counts[mode] = counts

    async def _load_category_counts(self, mode: str):
        """Anzahl Eintraege je Kategorie (ein Aufruf ohne Kategorie-Filter)."""
        api = self.api
        if not api:
            return
        if getattr(self, "_category_counts_api", None) is not api:
            self._category_counts_api = api
            self._category_counts = {}
        if mode in self._category_counts or mode in getattr(self, "_category_counts_loading", set()):
            return
        self._category_counts_loading = getattr(self, "_category_counts_loading", set()) | {mode}
        try:
            if mode == "live":
                items = await api.get_live_streams()
            elif mode == "vod":
                items = await api.get_vod_streams()
            else:
                items = await api.get_series()
        except Exception:
            return
        finally:
            self._category_counts_loading.discard(mode)
        if self.api is not api:
            return
        counts: dict[str, int] = {}
        for it in items:
            counts[it.category_id] = counts.get(it.category_id, 0) + 1
        self._category_counts[mode] = counts
        if self.current_mode == mode:
            self.category_panel.set_counts(counts)
            self._update_category_header()

    def _show_hide_categories_dialog(self):
        """Zeigt Dialog zum Ausblenden von Kategorien (mit Checkboxen)"""
        self._show_manage_categories_dialog()

    def _show_hidden_categories_dialog(self):
        """Zeigt Dialog zum Verwalten ausgeblendeter Kategorien"""
        self._show_manage_categories_dialog()

    def _show_manage_categories_dialog(self):
        """Kombinierter Dialog: alle Kategorien mit Checkboxen (aktiviert = sichtbar)."""
        account = self.account_manager.get_selected()
        if not account:
            return

        hidden_entries = self.hidden_categories_manager.get_hidden(account.name, self.current_mode)
        hidden_ids = {e.category_id for e in hidden_entries}

        # Alle Kategorien: sichtbare + ausgeblendete
        all_cats: list[tuple[str, str, bool]] = []  # (name, cat_id, visible)
        for name, cat_id in self._category_items:
            all_cats.append((name, cat_id, True))
        for entry in hidden_entries:
            all_cats.append((entry.category_name or entry.category_id, entry.category_id, False))

        if not all_cats:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(_tr("Kategorien verwalten"))
        dialog.setMinimumSize(420, 480)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(12)

        label = QLabel(_tr("Aktivierte Kategorien werden in der Liste angezeigt."))
        label.setStyleSheet(theme.qss("color: @text-2; font-size: 12px;"))
        layout.addWidget(label)

        toggle_all_btn = QPushButton()
        toggle_all_btn.setStyleSheet(theme.qss("""
            QPushButton {
                background-color: rgba(255,255,255,8);
                border: 1px solid rgba(255,255,255,12);
                color: @text-1;
                padding: 6px 12px;
            }
            QPushButton:hover { background-color: rgba(255,255,255,14); }
        """))
        layout.addWidget(toggle_all_btn, alignment=Qt.AlignLeft)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_layout.setSpacing(4)

        checkboxes: list[tuple[QCheckBox, str, str]] = []  # (cb, cat_id, name)
        for name, cat_id, visible in all_cats:
            cb = QCheckBox(name)
            cb.setChecked(visible)
            scroll_layout.addWidget(cb)
            checkboxes.append((cb, cat_id, name))

        scroll_layout.addStretch()
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)

        def update_toggle_label():
            all_checked = all(cb.isChecked() for cb, _, _ in checkboxes)
            toggle_all_btn.setText(_tr("Alle abwählen") if all_checked else _tr("Alle auswählen"))

        def toggle_all():
            all_checked = all(cb.isChecked() for cb, _, _ in checkboxes)
            for cb, _, _ in checkboxes:
                cb.setChecked(not all_checked)
            update_toggle_label()

        for cb, _, _ in checkboxes:
            cb.toggled.connect(update_toggle_label)
        toggle_all_btn.clicked.connect(toggle_all)
        update_toggle_label()

        btn_layout = QHBoxLayout()
        apply_btn = QPushButton(_tr("Übernehmen"))
        cancel_btn = QPushButton(_tr("Abbrechen"))
        cancel_btn.setStyleSheet(theme.qss("""
            QPushButton {
                background-color: rgba(255,255,255,8);
                border: 1px solid rgba(255,255,255,12);
                color: @text-1;
            }
            QPushButton:hover { background-color: rgba(255,255,255,14); }
        """))
        btn_layout.addWidget(apply_btn)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

        def do_apply():
            changed = False
            for cb, cat_id, name in checkboxes:
                was_hidden = cat_id in hidden_ids
                should_hide = not cb.isChecked()
                if should_hide and not was_hidden:
                    self.hidden_categories_manager.hide(account.name, self.current_mode, cat_id, name)
                    changed = True
                elif not should_hide and was_hidden:
                    self.hidden_categories_manager.unhide(account.name, self.current_mode, cat_id)
                    changed = True
            dialog.accept()
            if changed:
                asyncio.ensure_future(self._load_categories())

        apply_btn.clicked.connect(do_apply)
        cancel_btn.clicked.connect(dialog.reject)
        dialog.exec()

    def _restore_session_item(self, session: dict):
        """Stellt das zuletzt geöffnete Item aus der Session wieder her"""
        mode = self.current_mode
        if mode not in ("live", "vod", "series"):
            return

        # Nicht aktivieren wenn bereits aktiv (z.B. nach manuellem Refresh)
        already_active = (
            (mode == "live" and self._current_playing_stream_id is not None) or
            (mode == "vod" and getattr(self, "_current_vod", None) is not None) or
            (mode == "series" and getattr(self, "_current_series", None) is not None)
        )

        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            data = item.data(Qt.UserRole)

            match = False
            if mode == "live" and isinstance(data, LiveStream):
                match = data.stream_id == session.get("stream_id")
            elif mode == "vod" and isinstance(data, VodStream):
                match = data.stream_id == session.get("stream_id")
            elif mode == "series" and isinstance(data, Series):
                match = data.series_id == session.get("series_id")

            if match:
                self.channel_list.setCurrentRow(i)
                self.channel_list.scrollToItem(item)
                if not already_active and mode == "live":
                    self._on_channel_selected(item)
                break

    def _get_item_rating(self, data) -> str:
        """Extrahiert die anzuzeigende Bewertung aus einem VOD/Serien-Item"""
        if not isinstance(data, (VodStream, Series)):
            return ""
        rating_str = data.rating
        if rating_str and rating_str not in ("0", "0.0", ""):
            try:
                val = float(rating_str)
                if val > 0:
                    return f"{val:.1f}"
            except (ValueError, TypeError):
                pass
        return ""

    def _draw_rating_badge(self, pixmap: QPixmap, rating: str) -> QPixmap:
        """Zeichnet einen kleinen farbigen Rating-Badge auf das Poster"""
        result = QPixmap(pixmap)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        font = QFont()
        font.setPointSize(max(7, min(10, result.height() // 22)))
        font.setBold(True)
        painter.setFont(font)

        fm = QFontMetrics(font)
        text = f"\u2605 {rating}"
        text_w = fm.horizontalAdvance(text)
        text_h = fm.height()
        padding = 3
        badge_w = text_w + padding * 2
        badge_h = text_h + padding * 2

        # Farbe je nach Bewertung
        try:
            val = float(rating)
            if val >= 7.0:
                color = QColor(46, 160, 67)   # Grün
            elif val >= 5.0:
                color = QColor(200, 140, 20)  # Orange
            else:
                color = QColor(200, 50, 50)   # Rot
        except Exception:
            color = QColor(80, 80, 80)

        # Badge zeichnen
        painter.setOpacity(0.85)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(4, 4, badge_w, badge_h, 3, 3)

        painter.setOpacity(1.0)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(4 + padding, 4 + padding + fm.ascent(), text)

        painter.end()
        return result

    async def _load_items(self, category_id: str):
        if not self.api:
            return

        self._show_loading(_tr("Lade Inhalte…"))
        self.channel_list.clear()

        # View-Modus je nach Kategorie umschalten
        is_grid = self.current_mode in ("vod", "series")
        # Scroller-Zustand immer zuerst aufraumen
        QScroller.ungrabGesture(self.channel_list.viewport())
        if is_grid:
            self.channel_list.setViewMode(QListWidget.IconMode)
            self.channel_list.setResizeMode(QListWidget.Adjust)
            self.channel_list.setWordWrap(True)
            self.channel_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            self.channel_list.verticalScrollBar().setSingleStep(60)
            self._update_grid_size()
            # Drag-to-Scroll im Grid-Modus
            QScroller.grabGesture(self.channel_list.viewport(), QScroller.LeftMouseButtonGesture)
        else:
            self.channel_list.setViewMode(QListWidget.ListMode)
            self.channel_list.setIconSize(QSize(LOGO_SIZE, LOGO_SIZE))
            self.channel_list.setGridSize(QSize())
            self.channel_list.setResizeMode(QListWidget.Fixed)
            self.channel_list.setWordWrap(False)
            self.channel_list.setSpacing(0)
            self.channel_list.setUniformItemSizes(False)
            self.channel_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            self.channel_list.verticalScrollBar().setSingleStep(29)
        self._apply_channel_list_style(grid_mode=is_grid)
        self.epg_panel.hide()

        try:
            if self.current_mode == "live":
                items = await self.api.get_live_streams(category_id)
                for item in items:
                    list_item = QListWidgetItem(item.name)
                    list_item.setData(Qt.UserRole, item)
                    list_item.setToolTip(item.name)
                    self.channel_list.addItem(list_item)
                # Spaltenbreite an laengsten Namen anpassen
                if items:
                    QTimer.singleShot(0, self._fit_live_channel_width)
                # Laufende Sendungen fuer die sichtbaren Zeilen nachladen
                QTimer.singleShot(0, self._schedule_row_epg)

            elif self.current_mode == "vod":
                items = await self.api.get_vod_streams(category_id)
                items = self._sort_items(items)
                cell_size = self.channel_list.gridSize()
                for item in items:
                    list_item = QListWidgetItem(item.name)
                    list_item.setData(Qt.UserRole, item)
                    if cell_size.isValid():
                        list_item.setSizeHint(cell_size)
                    if item.rating and item.rating not in ("0", ""):
                        list_item.setToolTip(_tr("Bewertung: {}").format(item.rating))
                    self.channel_list.addItem(list_item)

            else:  # series
                items = await self.api.get_series(category_id)
                items = self._sort_items(items)
                cell_size = self.channel_list.gridSize()
                for item in items:
                    list_item = QListWidgetItem(item.name)
                    list_item.setData(Qt.UserRole, item)
                    if cell_size.isValid():
                        list_item.setSizeHint(cell_size)
                    if item.rating and item.rating not in ("0", ""):
                        list_item.setToolTip(_tr("Bewertung: {}").format(item.rating))
                    self.channel_list.addItem(list_item)

            self._hide_loading(_tr("{} Einträge geladen").format(self.channel_list.count()))
            self.category_panel.set_count(category_id, self.channel_list.count())
            self.category_panel.set_current(self._current_category_index)
            self._update_category_header()
            self._update_current_list_item_display()

            # Ersten Live-Sender markieren + EPG vorladen (Detail-Panel bleibt zu)
            if self.current_mode == "live" and self.channel_list.count() > 0:
                self._initial_epg_loaded = True
                first_item = self.channel_list.item(0)
                # Keine kuenstliche (blaue) Auswahl: aktuell ist nur der laufende
                # Sender, sonst nichts. EPG des ersten Senders trotzdem vorladen.
                playing_row = self._row_of_playing_channel()
                if playing_row >= 0:
                    self.channel_list.setCurrentRow(playing_row)
                else:
                    self.channel_list.setCurrentRow(-1)
                if first_item:
                    data = first_item.data(Qt.UserRole)
                    if hasattr(data, 'stream_id'):
                        self._detail_stream_data = data
                        self._current_epg_stream_id = data.stream_id
                        self._current_epg_has_catchup = getattr(data, 'tv_archive', False)
                        self.epg_channel_name.setText(data.name)
                        asyncio.ensure_future(self._load_epg(data.stream_id))

            # Poster/Logos laden
            asyncio.ensure_future(self._load_item_posters())

        except Exception as e:
            self._show_loading_error(str(e))

    async def _load_item_posters(self):
        """Laedt Poster/Cover/Logos"""
        self._poster_load_generation += 1
        current_gen = self._poster_load_generation
        icon_size = self.channel_list.iconSize()
        sem = asyncio.Semaphore(8)

        items_to_load = []
        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            data = item.data(Qt.UserRole)
            url = ""
            if isinstance(data, LiveStream):
                url = data.stream_icon
            elif isinstance(data, VodStream):
                url = data.stream_icon
            elif isinstance(data, Series):
                url = data.cover
            elif isinstance(data, Favorite):
                url = data.icon
            if url:
                items_to_load.append((i, url, data))

        if not items_to_load:
            return

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async def load_one(index, url, data):
                async with sem:
                    if self._poster_load_generation != current_gen:
                        return
                    pixmap = await self._fetch_poster(session, url, icon_size.width(), icon_size.height())
                    if pixmap and self._poster_load_generation == current_gen:
                        rating = self._get_item_rating(data)
                        if rating:
                            pixmap = self._draw_rating_badge(pixmap, rating)
                        item = self.channel_list.item(index)
                        if item:
                            item.setIcon(QIcon(pixmap))

            await asyncio.gather(
                *[load_one(i, url, data) for i, url, data in items_to_load],
                return_exceptions=True
            )

    def _fit_live_channel_width(self):
        """Passt channel_area-Breite nach dem Rendern an den laengsten Sendernamen an."""
        if self.current_mode != "live":
            return

        fm = QFontMetrics(channel_name_font(self.channel_list.font()))
        max_w = max(
            (fm.horizontalAdvance(self.channel_list.item(i).text())
             for i in range(self.channel_list.count())
             if self.channel_list.item(i)),
            default=0
        )

        if max_w == 0:
            return

        # 1.1x Sicherheitsfaktor + Logo/Abstaende/Catchup + 10px Scrollbar
        self._live_channel_area_w = max(
            LIVE_CHANNEL_AREA_MIN_WIDTH,
            min(LIVE_CHANNEL_AREA_CONTENT_MAX_WIDTH, int(max_w * 1.1) + CHANNEL_ROW_CHROME_WIDTH + 10),
        )
        if self.channel_detail_panel.isVisible() or not self.channel_area.isVisible():
            return
        if self.player_area.isVisible() or self.live_idle_panel.isVisible():
            self.channel_area.setFixedWidth(self._live_channel_width())

    def _update_grid_size(self):
        """Berechnet Grid-Größe dynamisch basierend auf verfügbarer Breite."""
        is_fav_grid = (
            self.current_mode == "favorites"
            and getattr(self, "_current_fav_filter", None) in ("vod", "series")
        )
        if self.current_mode not in ("vod", "series") and not is_fav_grid:
            return
        # Qt reserviert im Icon-Modus beim Umbrechen immer PM_ScrollBarExtent (+1px)
        # fuer die Scrollbar - sonst passt die letzte Spalte nicht und es bleibt
        # rechts ein Streifen frei
        from PySide6.QtWidgets import QStyle
        vscroll = self.channel_list.verticalScrollBar()
        sb_w = self.channel_list.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, vscroll) + 1
        available = self.channel_list.viewport().width() - sb_w
        # Fallback wenn channel_list versteckt (Lade-Zustand): channel_area nutzen
        if available < 100:
            available = self.channel_area.width()
        if available < 100:
            return  # Noch nicht bereit
        # Spaltenzahl an einer Ziel-Zellbreite ausrichten statt fester Spalten-
        # obergrenze - sonst werden Poster auf Ultrawide-Fenstern riesig.
        cols = max(1, round(available / GRID_TARGET_CELL_WIDTH))
        while cols > 1 and available // cols < GRID_MIN_CELL_WIDTH:
            cols -= 1
        cell_w = available // cols
        poster_w = cell_w - GRID_CELL_HORIZONTAL_PADDING
        poster_h = int(poster_w * GRID_POSTER_ASPECT_RATIO)
        cell_h = poster_h + GRID_TITLE_AREA_HEIGHT
        old_icon_w = self.channel_list.iconSize().width()
        self.channel_list.setIconSize(QSize(poster_w, poster_h))
        self.channel_list.setGridSize(QSize(cell_w, cell_h))
        self.channel_list.setSpacing(0)
        self.channel_list.setUniformItemSizes(True)
        # SizeHint aller vorhandenen Items aktualisieren
        hint = QSize(cell_w, cell_h)
        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            if item:
                item.setSizeHint(hint)
        # Poster neu laden wenn sich Größe wesentlich geändert hat
        if abs(old_icon_w - poster_w) > 20 and self.channel_list.count() > 0:
            asyncio.ensure_future(self._load_item_posters())

    async def _fetch_poster(self, session: aiohttp.ClientSession, url: str, w: int, h: int) -> QPixmap | None:
        """Laedt ein Bild, skaliert und cached es"""
        cache_key = f"{url}_{w}x{h}"
        if cache_key in self._image_cache:
            return self._image_cache[cache_key]

        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    pixmap = QPixmap()
                    pixmap.loadFromData(data)
                    if not pixmap.isNull():
                        scaled = pixmap.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                        self._image_cache[cache_key] = scaled
                        return scaled
        except Exception:
            pass

        self._image_cache[cache_key] = None
        return None
