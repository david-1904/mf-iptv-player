"""
Serien-Details: Staffeln, Episoden, Cover-Laden
"""
import asyncio
import re

import aiohttp

from PySide6.QtCore import Qt, Slot, QSize
from PySide6.QtWidgets import (
    QListWidgetItem, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QSizePolicy
)

from xtream_api import Series
from vod_detail_mixin import _clean_title, _rounded_pixmap
from i18n import _tr
import theme

_EPISODE_PREFIX = re.compile(r"^.*?\bS\d+\s*E\d+\s*[-–:]?\s*", re.IGNORECASE)


def _episode_display_title(title: str) -> str:
    """Entfernt 'Serienname - S01E05 - ' vor dem eigentlichen Episodentitel."""
    stripped = _EPISODE_PREFIX.sub("", title, count=1).strip()
    return stripped or title


def _format_episode_duration(duration: str) -> str:
    """'00:45:04' -> '45 Min.', '01:05:00' -> '1 Std. 5 Min.'"""
    parts = duration.split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return duration
    h, m = int(parts[0]), int(parts[1])
    if h:
        return _tr("{} Std. {} Min.").format(h, m)
    return _tr("{} Min.").format(max(m, 1))


class SeriesDetailMixin:

    def _show_series_detail(self, series: Series):
        """Zeigt die Serien-Detailansicht an"""
        self._current_series = series
        if series.category_id:
            account = self.account_manager.get_selected()
            if account:
                self.session_manager.save_series(
                    account.name, series.series_id, series.name, series.cover, series.category_id
                )
        self.series_title_label.setText(_clean_title(series.name))
        self.series_plot_label.setPlainText(series.plot or "")
        self.series_subtitle_label.setText("")
        rating = series.rating if series.rating and series.rating not in ("0", "") else ""
        if rating:
            self.series_rating_label.setText(f"\u2605  {rating}")
            self.series_rating_label.show()
        else:
            self.series_rating_label.hide()
        self.series_cover_label.clear()
        self.series_cover_label.setText("\u25B6")
        self.series_hero.clear_backdrop()
        self.season_combo.clear()
        self.episode_list.clear()
        self._series_data = None
        self._series_trailer_url = ""
        self.btn_series_trailer.hide()

        # Volle Fensterbreite fuer Serien-Detail: Zustand speichern + Player ausblenden
        self._save_detail_layout()
        # Mini-Player schwebt ueber dem Inhalt und bleibt sichtbar
        if self.player_area.isVisible() and not self._pip_mode:
            self.player_area.hide()
        self.channel_area.show()
        self.channel_area.setMinimumWidth(0)
        self.channel_area.setMaximumWidth(16777215)

        self.channel_stack.setCurrentIndex(1)
        asyncio.ensure_future(self._load_series_detail(series))

    async def _load_series_detail(self, series: Series):
        """Laedt Serien-Details asynchron"""
        self._show_loading(_tr("Lade Serien-Informationen…"))
        try:
            data = await self.api.get_series_info_parsed(series.series_id)
            self._series_data = data

            # Info aktualisieren (API liefert oft ausfuehrlichere Daten)
            info = data.get("info", {})
            plot = info.get("plot", "") or series.plot or ""
            self.series_plot_label.setPlainText(plot)
            rating = str(info.get("rating", "")) or series.rating or ""
            if rating and rating not in ("0", ""):
                self.series_rating_label.setText(f"\u2605  {rating}")
                self.series_rating_label.show()
            else:
                self.series_rating_label.hide()

            # Subtitle: Jahr · Genre · Staffeln
            parts = []
            year = str(info.get("releaseDate", "") or info.get("release_date", "") or "")[:4]
            if year and year.isdigit():
                parts.append(year)
            genre = str(info.get("genre", "") or "").strip()
            if genre:
                parts.append(genre[:40])
            n_seasons = len(data["seasons"])
            if n_seasons:
                parts.append(_tr("{} Staffel").format(n_seasons) if n_seasons == 1 else _tr("{} Staffeln").format(n_seasons))
            self.series_subtitle_label.setText("  \u00b7  ".join(parts))

            # Staffeln eintragen
            self.season_combo.blockSignals(True)
            self.season_combo.clear()
            for s in data["seasons"]:
                self.season_combo.addItem(_tr("Staffel {}").format(s), s)
            self.season_combo.blockSignals(False)

            # Erste Staffel laden
            if data["seasons"]:
                self._populate_episodes(data["seasons"][0])

            n = len(data['seasons'])
            self._hide_loading((_tr("1 Staffel geladen") if n == 1 else _tr("{} Staffeln geladen").format(n)))

            # Trailer
            import urllib.parse
            trailer = info.get("youtube_trailer", "") or info.get("trailer", "")
            if trailer:
                if trailer.startswith("http"):
                    self._series_trailer_url = trailer
                else:
                    self._series_trailer_url = f"https://www.youtube.com/watch?v={trailer}"
            else:
                query = urllib.parse.quote_plus(f"{series.name} trailer")
                self._series_trailer_url = f"https://www.youtube.com/results?search_query={query}"
            self.btn_series_trailer.show()

            # Cover laden
            cover_url = info.get("cover", "") or series.cover
            if cover_url:
                asyncio.ensure_future(self._load_series_cover(cover_url))

            # Backdrop (Szenenbild) fuer den Hero-Hintergrund laden
            backdrop_url = self._extract_backdrop_url(info)
            if backdrop_url:
                asyncio.ensure_future(self._load_backdrop(backdrop_url, self.series_hero))

        except Exception as e:
            self._hide_loading(_tr("Fehler: {}").format(e))

    async def _load_series_cover(self, url: str):
        """Laedt das Serien-Cover asynchron"""
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            pixmap = await self._fetch_poster(session, url, 200, 300)
            if pixmap:
                self.series_cover_label.setPixmap(_rounded_pixmap(pixmap))
                self.series_cover_label.setText("")
                self._fade_in_widget(self.series_cover_label)

    @Slot(int)
    def _on_season_changed(self, index: int):
        """Aktualisiert die Episodenliste bei Staffelwechsel"""
        if index >= 0 and self._series_data:
            season = self.season_combo.itemData(index)
            if season is not None:
                self._populate_episodes(season)

    def _populate_episodes(self, season: int):
        """Fuellt die Episodenliste fuer eine Staffel"""
        self.episode_list.clear()
        if not self._series_data:
            return

        episodes = self._series_data["episodes"].get(season, [])

        # Gesehen-Status für alle Episoden voraufladen
        account = self.account_manager.get_selected()
        watched_ids = set()
        if account:
            for ep in episodes:
                pos, dur = self.history_manager.get_position(ep.id, "vod", account.name)
                if pos > 0 and dur > 0 and (pos / dur) >= 0.9:
                    watched_ids.add(ep.id)

        for ep in episodes:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, ep)

            is_watched = ep.id in watched_ids
            has_duration = bool(ep.duration)
            item.setSizeHint(QSize(0, 58 if has_duration else 46))

            card = QWidget()
            card.setStyleSheet("background: transparent;")
            card_layout = QHBoxLayout(card)
            card_layout.setContentsMargins(14, 0, 14, 0)
            card_layout.setSpacing(12)

            # Episode-Badge (grün wenn gesehen, blau sonst)
            badge = QLabel("✓" if is_watched else f"E{ep.episode_num:02d}")
            badge.setFixedSize(36, 22)
            badge.setAlignment(Qt.AlignCenter)
            if is_watched:
                badge.setStyleSheet(theme.qss("""
                    background-color: #0d2d0d;
                    color: @success;
                    border-radius: 4px;
                    font-size: 13px;
                    font-weight: bold;
                """))
            else:
                badge.setStyleSheet("""
                    background-color: #0a1e33;
                    color: #5a9fd4;
                    border-radius: 4px;
                    font-size: 11px;
                    font-weight: bold;
                """)
            card_layout.addWidget(badge, alignment=Qt.AlignVCenter)

            # Titel + Dauer untereinander
            text_col = QVBoxLayout()
            text_col.setSpacing(2)
            text_col.setContentsMargins(0, 0, 0, 0)

            title_color = "#666" if is_watched else theme.TEXT_1
            title_lbl = QLabel(_episode_display_title(ep.title))
            title_lbl.setStyleSheet(f"color: {title_color}; font-size: 13px; background: transparent;")
            title_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            text_col.addWidget(title_lbl)

            if has_duration:
                dur_lbl = QLabel(_format_episode_duration(ep.duration))
                dur_lbl.setStyleSheet(theme.qss("color: @text-3; font-size: 11px; background: transparent;"))
                text_col.addWidget(dur_lbl)

            card_layout.addLayout(text_col, stretch=1)

            self.episode_list.addItem(item)
            self.episode_list.setItemWidget(item, card)

        self.status_bar.showMessage(_tr("Staffel {}: {} Episoden").format(season, len(episodes)))

    @Slot(QListWidgetItem)
    def _on_episode_selected(self, item: QListWidgetItem):
        """Spielt eine Episode ab"""
        ep = item.data(Qt.UserRole)
        if not ep or not self.api:
            return
        url = self.api.creds.series_url(ep.id, ep.container_extension)
        title = f"{self._current_series.name} - S{ep.season:02d}E{ep.episode_num:02d} {ep.title}" if self._current_series else ep.title

        resume_pos = self._check_resume_position(ep.id, "vod")

        if self._pip_mode:
            self._exit_pip_mode()

        self._play_stream(url, title, "vod", ep.id,
                          container_extension=ep.container_extension,
                          start=resume_pos)

    def _play_series_trailer(self):
        """Oeffnet den Serien-Trailer im Browser"""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if self._series_trailer_url:
            QDesktopServices.openUrl(QUrl(self._series_trailer_url))

    def _series_back(self):
        """Zurueck zur Kanalliste"""
        self.channel_stack.setCurrentIndex(0)
        # Exakt gespeicherten Zustand wiederherstellen
        self._restore_detail_layout()
