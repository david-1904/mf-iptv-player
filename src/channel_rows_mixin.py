"""
Laufende Sendung in der Live-Senderliste: EPG fuer sichtbare Zeilen nachladen.

Nutzt denselben _epg_cache wie Info-Panel und Programm-Suche (Short-EPG).
Geladen wird nur, was im sichtbaren Bereich liegt (plus Puffer), gedrosselt
und mit Sperrzeit fuer Sender ohne Daten.
"""
import asyncio
import time

from PySide6.QtCore import Qt, QTimer, QPoint

from xtream_api import LiveStream
from channel_row_delegate import current_entry

_VISIBLE_BUFFER_ROWS = 8
_RETRY_EMPTY_AFTER_S = 600     # Sender ohne EPG fruehestens nach 10 Min. erneut fragen
_CONCURRENCY = 4


class ChannelRowsMixin:

    def _init_channel_rows(self):
        """Nach _setup_ui aufrufen."""
        self._row_epg_attempts: dict[int, float] = {}
        self._row_epg_inflight: set[int] = set()
        self._row_epg_sem = asyncio.Semaphore(_CONCURRENCY)

        self._row_epg_timer = QTimer(self)
        self._row_epg_timer.setSingleShot(True)
        self._row_epg_timer.setInterval(250)
        self._row_epg_timer.timeout.connect(self._load_visible_row_epg)
        self.channel_list.verticalScrollBar().valueChanged.connect(self._schedule_row_epg)

        # Fortschrittsbalken / Sendungswechsel minuetlich nachziehen
        self._row_repaint_timer = QTimer(self)
        self._row_repaint_timer.setInterval(60_000)
        self._row_repaint_timer.timeout.connect(self._on_row_minute_tick)
        self._row_repaint_timer.start()

    def _schedule_row_epg(self, *_):
        if self.current_mode == "live":
            self._row_epg_timer.start()

    def _on_row_minute_tick(self):
        if self.current_mode != "live" or not self.channel_list.isVisible():
            return
        self.channel_list.viewport().update()
        self._schedule_row_epg()

    def _visible_live_streams(self) -> list[LiveStream]:
        lw = self.channel_list
        count = lw.count()
        if count == 0:
            return []
        vp = lw.viewport()
        top_item = lw.itemAt(QPoint(4, 2))
        bottom_item = lw.itemAt(QPoint(4, vp.height() - 2))
        first = lw.row(top_item) if top_item else 0
        last = lw.row(bottom_item) if bottom_item else count - 1
        first = max(0, first - _VISIBLE_BUFFER_ROWS)
        last = min(count - 1, last + _VISIBLE_BUFFER_ROWS)
        out = []
        for i in range(first, last + 1):
            data = lw.item(i).data(Qt.UserRole)
            if isinstance(data, LiveStream):
                out.append(data)
        return out

    def _row_needs_epg(self, stream: LiveStream, now: float) -> bool:
        sid = stream.stream_id
        if sid in self._row_epg_inflight:
            return False
        entries = self._epg_cache.get(sid)
        if entries and current_entry(entries, now):
            return False
        last_try = self._row_epg_attempts.get(sid, 0)
        return now - last_try > (_RETRY_EMPTY_AFTER_S if entries is not None else 0)

    def _load_visible_row_epg(self):
        if self.current_mode != "live" or not self.api or not self.channel_list.isVisible():
            return
        now = time.time()
        todo = [s for s in self._visible_live_streams() if self._row_needs_epg(s, now)]
        if todo:
            asyncio.ensure_future(self._fetch_row_epg(todo))

    async def _fetch_row_epg(self, streams: list[LiveStream]):
        api = self.api
        cache = self._epg_cache
        from m3u_provider import M3uProvider
        is_m3u = isinstance(api, M3uProvider)

        def _external(stream):
            xmltv = getattr(self, "_xmltv_epg", None)
            tvg_id = stream.epg_channel_id or self._stream_epg_channel_map.get(stream.stream_id, "")
            if xmltv and xmltv.loaded and tvg_id:
                return xmltv.get_short_epg(tvg_id, limit=8) or []
            return []

        async def _one(stream):
            sid = stream.stream_id
            self._row_epg_inflight.add(sid)
            self._row_epg_attempts[sid] = time.time()
            try:
                async with self._row_epg_sem:
                    if self.api is not api or self.current_mode != "live":
                        return
                    entries = _external(stream) if is_m3u else []
                    failed = False
                    if not entries:
                        try:
                            entries = await api.get_short_epg(sid, limit=8)
                        except Exception:
                            entries, failed = [], True
                    if not entries and not is_m3u:
                        entries = _external(stream)
                # Account gewechselt? Dann gehoert das Ergebnis nicht in den neuen Cache.
                # Netzwerkfehler nicht als "kein EPG" cachen (Info-Panel soll neu laden).
                if self.api is api and self._epg_cache is cache:
                    if entries or (sid not in cache and not failed):
                        cache[sid] = entries
                    self.channel_list.viewport().update()
            finally:
                self._row_epg_inflight.discard(sid)

        await asyncio.gather(*[_one(s) for s in streams], return_exceptions=True)
