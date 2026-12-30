"""
"Aktualisieren": laedt alle Listen des aktiven Accounts neu und zeigt in der
Sidebar, was gerade geladen wird (Schritte, Prozent, Datenmenge).

Laeuft im Hintergrund - die sichtbare Liste bleibt bedienbar und wird nur neu
aufgebaut, wenn sich ihr Inhalt tatsaechlich geaendert hat. Schlaegt ein
Schritt fehl, bleiben die bisherigen Daten dieses Bereichs erhalten.
"""
import asyncio
import time

import aiohttp
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QProgressBar, QVBoxLayout

import theme
from i18n import _tr
from m3u_provider import M3uProvider
from xmltv_epg import XmltvEpg
from xtream_api import dedupe_epg

_HIDE_AFTER_OK_MS = 8_000
_HIDE_AFTER_ERROR_MS = 20_000
_MAX_STEPS = 5
# Download fertig heisst noch nicht verarbeitet: Rest erst beim Abhaken
_DOWNLOAD_SHARE = 0.95


class _Aborted(Exception):
    """Account wurde waehrend der Aktualisierung gewechselt."""


class _EmptyResponse(Exception):
    """Server liefert nichts, obwohl vorher Daten da waren."""


class _NothingCurrent(Exception):
    """Programmdatei geladen, enthaelt aber keine laufenden/kommenden Sendungen."""


class RefreshCard(QFrame):
    """Fortschrittskarte: Kopfzeile, Balken, eine Zeile je Schritt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("refreshCard")
        self.setStyleSheet(theme.qss("""
            #refreshCard {
                background: rgba(255, 255, 255, 8);
                border: 1px solid rgba(255, 255, 255, 12);
                border-radius: 8px;
                margin: 4px 8px;
            }
            #refreshCard QLabel { font-size: 12px; color: @text-3; background: transparent; }
            #refreshCard QLabel#refreshTitle { font-size: 13px; font-weight: 600; color: @text-1; }
            #refreshCard QLabel[state="active"] { color: @text-1; }
            #refreshCard QLabel[state="done"] { color: @text-2; }
            #refreshCard QLabel[state="failed"] { color: @danger-hover; }
            #refreshCard QProgressBar {
                background: rgba(255, 255, 255, 16); border: none; border-radius: 2px;
            }
            #refreshCard QProgressBar::chunk { background: @accent; border-radius: 2px; }
        """))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 12, 18, 12)
        lay.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("refreshTitle")
        lay.addWidget(self.title)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        lay.addWidget(self.bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        self._rows = []
        for row in range(_MAX_STEPS):
            labels = (QLabel(), QLabel(), QLabel())
            labels[0].setFixedWidth(12)
            labels[2].setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for col, lbl in enumerate(labels):
                grid.addWidget(lbl, row, col)
            self._rows.append(labels)
        self.hide()

    def render_steps(self, steps: list[dict]):
        marks = {"waiting": "·", "active": "›", "done": "✓", "failed": "!"}
        for i, labels in enumerate(self._rows):
            used = i < len(steps)
            for lbl in labels:
                lbl.setVisible(used)
            if not used:
                continue
            step = steps[i]
            for lbl, text in zip(labels, (marks[step["state"]], step["label"], step["detail"])):
                lbl.setText(text)
                if lbl.property("state") != step["state"]:
                    lbl.setProperty("state", step["state"])
                    lbl.style().unpolish(lbl)
                    lbl.style().polish(lbl)


class RefreshMixin:

    def _init_refresh(self):
        """Nach _setup_ui aufrufen."""
        self._refresh_running = False
        self._refresh_steps: list[dict] = []
        self._refresh_hide_timer = QTimer(self)
        self._refresh_hide_timer.setSingleShot(True)
        self._refresh_hide_timer.timeout.connect(self.refresh_card.hide)

    # ── Start ────────────────────────────────────────────────

    def _refresh_current(self):
        """Aktualisieren-Knopf: alle Listen des Accounts neu laden."""
        # Lokale Listen kosten nichts, die sind sofort aktuell
        if self.current_mode == "favorites":
            self._load_favorites()
        elif self.current_mode == "history":
            self._load_history()
        elif self.current_mode == "recordings":
            self._load_recordings()

        if self._refresh_running:
            return
        if not self.api:
            self.status_bar.showMessage(_tr("Kein aktiver Account"), 5000)
            return
        self._refresh_running = True
        task = asyncio.ensure_future(self._run_refresh())
        self._bg_tasks.append(task)
        task.add_done_callback(self._bg_tasks.remove)

    def _plan_refresh(self, account) -> list[dict]:
        if isinstance(self.api, M3uProvider):
            plan = [("m3u", _tr("Playlist"))]
        else:
            plan = [("live", _tr("Live TV")), ("vod", _tr("Filme")), ("series", _tr("Serien"))]
            # Der offene Bereich zuerst
            plan.sort(key=lambda p: p[0] != self.current_mode)
            plan.append(("guide", _tr("Programm")))
        if getattr(account, "epg_url", ""):
            plan.append(("epg", _tr("Externes EPG")))
        return [{"key": key, "label": label, "state": "waiting", "detail": "", "fraction": 0.0}
                for key, label in plan]

    async def _run_refresh(self):
        api = self.api
        account = self.account_manager.get_selected()
        self._refresh_hide_timer.stop()
        self._refresh_steps = steps = self._plan_refresh(account)
        # Server nennen die Groesse meist nicht vorab: letzte Groesse als Schaetzung
        all_sizes = dict(self.app_settings.get("refresh_sizes", {}) or {})
        account_name = account.name if account else ""
        sizes = dict(all_sizes.get(account_name, {}))
        self._render_refresh()
        self._show_refresh_card()
        try:
            for step in steps:
                step["state"] = "active"
                self._render_refresh()
                progress = self._make_refresh_progress(api, step, sizes)
                try:
                    if step["key"] == "epg":
                        count = await self._refresh_epg(api, account.epg_url, progress)
                    elif step["key"] == "guide":
                        count = await self._refresh_guide(api, progress)
                    elif step["key"] == "m3u":
                        count = await self._refresh_m3u(api, progress)
                    else:
                        count = await self._refresh_lists(api, step["key"], progress)
                    step["state"] = "done"
                    step["detail"] = self._format_number(count)
                    if step.get("bytes"):
                        sizes[step["key"]] = step["bytes"]
                except _Aborted:
                    raise
                except Exception as e:
                    self._check_refresh_api(api)
                    step["state"] = "failed"
                    step["detail"] = self._refresh_error_text(e)
                step["fraction"] = 1.0
                self._render_refresh()
            self._finish_refresh(steps)
            all_sizes[account_name] = sizes
            self.app_settings.set("refresh_sizes", all_sizes)
        except _Aborted:
            self.refresh_card.hide()
        finally:
            self._refresh_running = False
            self._set_refresh_button("")

    # ── Einzelne Schritte ────────────────────────────────────

    def _check_refresh_api(self, api):
        if self.api is not api:
            raise _Aborted()

    async def _refresh_lists(self, api, mode: str, progress) -> int:
        fetch_categories, fetch_items = {
            "live": (api.get_live_categories, api.get_live_streams),
            "vod": (api.get_vod_categories, api.get_vod_streams),
            "series": (api.get_series_categories, api.get_series),
        }[mode]
        categories = await fetch_categories()
        self._check_refresh_api(api)
        items = await fetch_items(progress=progress)
        self._check_refresh_api(api)
        # Abgelaufener Account/Serverfehler kommt oft als leere Antwort
        if (not categories and getattr(self, f"{mode}_categories")) or \
                (not items and self._category_counts_for(mode)):
            raise _EmptyResponse()
        self._store_refreshed(api, mode, categories, items)
        return len(items)

    async def _refresh_m3u(self, api, progress) -> int:
        await api.load(progress=progress)
        self._check_refresh_api(api)
        live, vod = await api.get_live_streams(), await api.get_vod_streams()
        # Kopien: der Provider leert seine Listen beim naechsten Laden selbst
        self._store_refreshed(api, "live", list(await api.get_live_categories()), live)
        self._store_refreshed(api, "vod", list(await api.get_vod_categories()), vod)
        return len(live) + len(vod)

    async def _refresh_guide(self, api, progress) -> int:
        """Programm des Anbieters fuer alle Sender (eine Datei). Ersetzt auch den
        gespeicherten Stand der Programm-Suche. Ergebnis: Sender mit Programm."""
        epg = XmltvEpg()
        await epg.fetch(api.creds.xmltv_url, progress=progress)
        self._check_refresh_api(api)
        cache, with_id, covered = {}, 0, 0
        streams = self._search_cache_live
        for i, stream in enumerate(streams):
            if i % 500 == 499:
                await asyncio.sleep(0)  # Oberflaeche nicht blockieren
                self._check_refresh_api(api)
            if not stream.epg_channel_id:
                continue
            with_id += 1
            entries = epg.get_short_epg(stream.epg_channel_id, limit=30)
            # get_short_epg liefert bei lauter vergangenen Sendungen die alten
            if entries and entries[-1].stop_timestamp > time.time():
                cache[stream.stream_id] = dedupe_epg(entries)
                covered += 1
        if not covered:
            raise _NothingCurrent()
        # Wie in der Programm-Suche: ist die Datei brauchbar, haben Sender ohne
        # Treffer kein EPG. Sonst fehlen sie im Cache und werden einzeln geladen.
        if covered / with_id >= 0.5:
            for stream in streams:
                cache.setdefault(stream.stream_id, [])
        self._epg_cache = cache
        self._epg_disk_cache_loaded = True  # alten Stand nicht mehr dazuladen
        self._epg_cache_save_to_disk()
        return covered

    async def _refresh_epg(self, api, url: str, progress) -> int:
        epg = XmltvEpg()  # alte Daten bleiben nutzbar, bis die neuen da sind
        await epg.fetch(url, progress=progress)
        self._check_refresh_api(api)
        if not epg.channel_count:
            raise _NothingCurrent()
        self._xmltv_epg = epg
        return epg.channel_count

    def _store_refreshed(self, api, mode: str, categories: list, items: list):
        """Neue Daten in alle Caches uebernehmen und Ansicht nachziehen."""
        setattr(self, f"{mode}_categories", categories)
        setattr(self, f"_search_cache_{mode}", items)
        counts: dict[str, int] = {}
        for it in items:
            counts[it.category_id] = counts.get(it.category_id, 0) + 1
        self._set_category_counts(api, mode, counts)
        self._apply_refreshed_view(mode, items)

    def _apply_refreshed_view(self, mode: str, items: list):
        if self.current_mode != mode:
            return
        # Erster Ladevorgang fehlgeschlagen oder noch offen: komplett aufbauen
        if not self._category_items or not self.channel_loading.isHidden():
            asyncio.ensure_future(self._load_categories())
            return

        old_id = None
        if 0 <= self._current_category_index < len(self._category_items):
            old_id = self._category_items[self._current_category_index][1]
        new_items = [
            (cat.category_name, cat.category_id)
            for cat in self._visible_categories(getattr(self, f"{mode}_categories"))
        ]
        ids = [cat_id for _, cat_id in new_items]
        index = ids.index(old_id) if old_id in ids else (0 if ids else -1)
        if new_items != self._category_items:
            self._category_items = new_items
            self._current_category_index = index
            self.category_panel.set_items(new_items, index, self._category_counts_for(mode))
        else:
            self.category_panel.set_counts(self._category_counts_for(mode))
        self._update_category_header()

        # Offenes Senderprogramm nicht unter den Fingern wegziehen
        if index < 0 or not self.channel_detail_panel.isHidden():
            return
        cat_id = ids[index]
        id_attr = "series_id" if mode == "series" else "stream_id"
        fresh = {getattr(it, id_attr): it for it in items if it.category_id == cat_id}
        shown = {}
        for i in range(self.channel_list.count()):
            data = self.channel_list.item(i).data(Qt.UserRole)
            shown[getattr(data, id_attr, None)] = data
        if fresh != shown:
            asyncio.ensure_future(self._reload_items_keep_scroll(cat_id))

    async def _reload_items_keep_scroll(self, cat_id: str):
        bar = self.channel_list.verticalScrollBar()
        pos = bar.value()
        await self._load_items(cat_id)
        QTimer.singleShot(0, lambda: bar.setValue(pos))

    def _finish_refresh(self, steps: list[dict]):
        failed = [s for s in steps if s["state"] == "failed"]
        ok = {s["key"] for s in steps if s["state"] == "done"}
        if "m3u" in ok or {"live", "vod", "series"} <= ok:
            self._search_cache_loaded = True

        # Kein Gesamtprogramm bekommen (oder M3U): Sender einzeln frisch laden. Die
        # Programm-Suche arbeitet direkt auf dem Cache, dort nicht dazwischenfunken.
        if ok and "guide" not in ok and self.current_mode != "epg_search":
            self._epg_cache = {}
        if ok:
            self._show_refreshed_epg()

        if not failed:
            title = _tr("Aktualisiert um {}").format(time.strftime("%H:%M"))
        elif ok:
            title = _tr("Teilweise aktualisiert")
        else:
            title = _tr("Aktualisierung fehlgeschlagen")
        self.refresh_card.title.setText(title)
        self.refresh_card.bar.hide()
        self.status_bar.showMessage(title, 8000)
        self._refresh_hide_timer.start(_HIDE_AFTER_ERROR_MS if failed else _HIDE_AFTER_OK_MS)

    def _show_refreshed_epg(self):
        """Senderzeilen, Player-Leiste und Info-Panel auf neuen Stand bringen."""
        self._row_epg_attempts.clear()
        self.channel_list.viewport().update()
        self._schedule_row_epg()
        # Offenes Senderprogramm zeigt mehr Tage als der Cache - stehen lassen
        if self._current_epg_stream_id is not None and self.channel_detail_panel.isHidden():
            asyncio.ensure_future(self._load_epg(self._current_epg_stream_id))

    # ── Anzeige ──────────────────────────────────────────────

    def _make_refresh_progress(self, api, step: dict, sizes: dict):
        estimate = sizes.get(step["key"], 0)

        def progress(done: int, total: int):
            self._check_refresh_api(api)
            step["bytes"] = done
            size = total or estimate
            step["fraction"] = min(done / size, 1.0) * _DOWNLOAD_SHARE if size else 0.0
            step["detail"] = f"{self._format_number(done / 1_000_000, 1)} MB"
            self._render_refresh()

        return progress

    def _render_refresh(self):
        steps = self._refresh_steps
        percent = int(100 * sum(s["fraction"] for s in steps) / len(steps))
        self.refresh_card.title.setText(_tr("Aktualisiere… {} %").format(percent))
        self.refresh_card.bar.setValue(percent)
        self.refresh_card.render_steps(steps)
        self._set_refresh_button(f"{percent} %")

    def _set_refresh_button(self, percent: str):
        """Prozent auch am Knopf - eingeklappt die einzige Anzeige."""
        text = _tr("Aktualisieren")
        self.btn_refresh.setText(percent if self._sidebar_collapsed else f"{text}  {percent}".rstrip())
        # Eingeklappt ist nur Platz fuer eins von beiden
        icon_width = (0 if percent else 16) if self._sidebar_collapsed else 22
        self.btn_refresh.setIconSize(QSize(icon_width, 16 if icon_width else 0))
        active = next((s["label"] for s in self._refresh_steps if s["state"] == "active"), "")
        if percent:
            self.btn_refresh.setToolTip(f"{text}: {active} · {percent}" if active else text)
        else:
            self.btn_refresh.setToolTip(text if self._sidebar_collapsed else "")

    def _show_refresh_card(self):
        self.refresh_card.bar.show()
        self.refresh_card.setVisible(self._refresh_card_fits())

    def _refresh_card_fits(self) -> bool:
        """Nur in der ausgeklappten Sidebar und nur, wenn darunter Platz ist."""
        if self._sidebar_collapsed:
            return False
        if not self.refresh_card.isHidden():
            return True
        needed = self.sidebar.layout().minimumSize().height() + self.refresh_card.sizeHint().height()
        return needed <= self.sidebar.height()

    def _format_number(self, value, decimals: int = 0) -> str:
        text = f"{value:,.{decimals}f}"
        if self.app_settings.get("language", "de") == "de":
            text = text.translate(str.maketrans(",.", ".,"))
        return text

    @staticmethod
    def _refresh_error_text(e: Exception) -> str:
        # Bewusst nicht str(e): enthaelt bei aiohttp die URL samt Zugangsdaten
        if isinstance(e, _EmptyResponse):
            return _tr("Keine Daten")
        if isinstance(e, _NothingCurrent):
            return _tr("Nichts Aktuelles")
        if isinstance(e, asyncio.TimeoutError):
            return _tr("Zeitüberschreitung")
        if isinstance(e, aiohttp.ClientResponseError):
            return _tr("Serverfehler {}").format(e.status)
        if isinstance(e, aiohttp.ClientError):
            return _tr("Keine Verbindung")
        return _tr("Fehler")
