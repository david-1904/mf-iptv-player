"""
XMLTV EPG-Parser — lädt und parst externen EPG-Feed (XML oder .gz)
"""
import asyncio
import gzip
import io
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import aiohttp

from xtream_api import EpgEntry


# Kein Gesamt-Timeout: grosse Feeds brauchen bei langsamer Leitung laenger.
# Abbruch nur, wenn die Verbindung haengt.
_FETCH_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60)
# Einträge die mehr als 3 Stunden in der Vergangenheit enden werden verworfen
_PAST_CUTOFF_SECS = 3 * 3600


def _parse_xmltv_ts(ts_str: str) -> int:
    """Parst XMLTV-Zeitstempel '20240101120000 +0000' → Unix-Timestamp (int)."""
    ts_str = ts_str.strip()
    try:
        if " " in ts_str:
            dt = datetime.strptime(ts_str, "%Y%m%d%H%M%S %z")
        else:
            dt = datetime.strptime(ts_str, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return 0


def _decode_and_parse(url: str, raw: bytes) -> dict[str, list[EpgEntry]]:
    """Gzip erkennen und streamend parsen (laeuft im Worker-Thread)."""
    if url.split("?")[0].endswith(".gz") or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return _parse_xml(raw)


def _parse_xml(data: bytes) -> dict[str, list[EpgEntry]]:
    """iterparse + clear(): grosse Feeds landen nicht komplett als Baum im Speicher."""
    result: dict[str, list[EpgEntry]] = {}
    cutoff = time.time() - _PAST_CUTOFF_SECS
    for _event, el in ET.iterparse(io.BytesIO(data), events=("end",)):
        if el.tag != "programme":
            if el.tag == "channel":
                el.clear()
            continue
        ch_id = el.get("channel", "")
        start = _parse_xmltv_ts(el.get("start", ""))
        stop = _parse_xmltv_ts(el.get("stop", ""))
        if ch_id and start and stop and stop >= cutoff:
            title = el.findtext("title") or ""
            desc = el.findtext("desc") or ""
            result.setdefault(ch_id, []).append(
                EpgEntry(title=title, start_timestamp=start,
                         stop_timestamp=stop, description=desc)
            )
        el.clear()
    for entries in result.values():
        entries.sort(key=lambda e: e.start_timestamp)
    return result


class XmltvEpg:
    """Lädt und parst einen XMLTV-EPG-Feed. Lookup nach channel-id (tvg-id)."""

    def __init__(self):
        self._data: dict[str, list[EpgEntry]] = {}
        self.loaded: bool = False
        self.channel_count: int = 0

    async def fetch(self, url: str, progress=None) -> None:
        """Lädt den XMLTV-Feed von url und parst ihn. Wirft bei Fehler eine Exception.

        progress(geladen_bytes, gesamt_bytes_oder_0) wird waehrend des Downloads
        aufgerufen. Entpacken und Parsen laufen in einem Worker-Thread, damit die
        Oberflaeche bei grossen Feeds (Xtream xmltv.php: oft 20-100 MB) nicht haengt.
        """
        self.loaded = False
        self._data = {}

        chunks = []
        async with aiohttp.ClientSession(timeout=_FETCH_TIMEOUT) as session:
            async with session.get(url) as resp:
                resp.raise_for_status()
                # Bei komprimierter Antwort nennt Content-Length die gepackte Groesse
                total = 0 if resp.headers.get("Content-Encoding") else (resp.content_length or 0)
                done = 0
                async for chunk in resp.content.iter_chunked(256 * 1024):
                    chunks.append(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        raw = b"".join(chunks)
        del chunks

        loop = asyncio.get_running_loop()
        self._data = await loop.run_in_executor(None, _decode_and_parse, url, raw)
        self.channel_count = len(self._data)
        self.loaded = True

    def get_short_epg(self, channel_id: str, limit: int = 8) -> list[EpgEntry]:
        """Gibt bis zu `limit` Einträge ab dem aktuell laufenden zurück."""
        entries = self._data.get(channel_id, [])
        if not entries:
            return []
        now = time.time()
        # Suche den ersten Eintrag dessen stop noch in der Zukunft liegt
        start_idx = 0
        for i, e in enumerate(entries):
            if e.stop_timestamp > now:
                start_idx = i
                break
        return entries[start_idx: start_idx + limit]

    def get_full_epg(self, channel_id: str) -> list[EpgEntry]:
        """Gibt alle gespeicherten Einträge für diesen Kanal zurück."""
        return list(self._data.get(channel_id, []))
