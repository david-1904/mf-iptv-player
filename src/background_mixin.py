"""
Hintergrund-Betrieb: Beim Schliessen mit geplanter/laufender Aufnahme fragen,
ob die App im Tray weiterlaufen soll, damit die Aufnahme klappt.
"""
from datetime import datetime, date, timedelta

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon, QMenu

from i18n import _tr


def _when(ts: float) -> str:
    """'heute 20:15', 'morgen 20:15', '14.12. 20:15'"""
    d = datetime.fromtimestamp(ts)
    clock = d.strftime("%H:%M")
    today = date.today()
    if d.date() == today:
        return _tr("heute {}").format(clock)
    if d.date() == today + timedelta(days=1):
        return _tr("morgen {}").format(clock)
    return d.strftime("%d.%m. ") + clock


class BackgroundMixin:
    _in_background = False
    _force_quit = False
    _tray = None

    # ── Was steht an? ─────────────────────────────────────────
    def _upcoming_recordings(self):
        """Geplante Aufnahmen, die noch kommen (abgelaufene Altlasten zaehlen nicht)."""
        now = datetime.now().timestamp()
        recs = [r for r in self.schedule_manager.get_all()
                if r.status == "pending" and r.end_timestamp > now]
        return sorted(recs, key=lambda r: r.start_timestamp)

    @staticmethod
    def _rec_title(rec) -> str:
        return rec.epg_title or rec.channel_name

    def _recording_close_info(self):
        """Text fuer die Nachfrage beim Schliessen, oder None wenn nichts ansteht."""
        if self.recorder.is_recording:
            return _tr("Gerade läuft eine Aufnahme: {}.").format(self.recorder.current_title)
        upcoming = self._upcoming_recordings()
        if not upcoming:
            return None
        nxt = upcoming[0]
        if len(upcoming) == 1:
            return _tr("Du hast eine Aufnahme geplant: {} ({}).").format(
                self._rec_title(nxt), _when(nxt.start_timestamp))
        return _tr("Du hast {} Aufnahmen geplant. Die nächste: {} ({}).").format(
            len(upcoming), self._rec_title(nxt), _when(nxt.start_timestamp))

    # ── Schliessen ────────────────────────────────────────────
    def _ask_background_on_close(self) -> str:
        """'quit', 'background' oder 'cancel'."""
        if self._force_quit:
            return "quit"
        info = self._recording_close_info()
        if not info:
            return "quit"
        tray_ok = QSystemTrayIcon.isSystemTrayAvailable()
        box = QMessageBox(self)
        box.setWindowTitle(_tr("Aufnahme geplant"))
        box.setText(info + "\n\n" + _tr("Soll die App im Hintergrund weiterlaufen?"))
        if tray_ok:
            box.setInformativeText(_tr(
                "Das Video stoppt, die App läuft unten im Tray weiter und nimmt auf. "
                "Ein Klick auf das Symbol öffnet sie wieder."))
        else:
            box.setInformativeText(_tr(
                "Das Video stoppt und die App wird minimiert. Beendest du sie, "
                "wird nicht aufgenommen."))
        bg = box.addButton(_tr("Im Hintergrund weiterlaufen"), QMessageBox.AcceptRole)
        quit_btn = box.addButton(_tr("Beenden"), QMessageBox.DestructiveRole)
        box.addButton(_tr("Abbrechen"), QMessageBox.RejectRole)
        box.setDefaultButton(bg)
        box.exec()
        clicked = box.clickedButton()
        if clicked is bg:
            return "background"
        if clicked is quit_btn:
            return "quit"
        return "cancel"

    def _enter_background(self):
        if self._current_stream_url:
            self._stop_playback(keep_recording=True)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.showMinimized()
            return
        self._in_background = True
        tray = self._ensure_tray()
        self._update_tray()
        tray.show()
        self.hide()
        tray.showMessage(
            _tr("Läuft im Hintergrund weiter"),
            _tr("Aufnahmen laufen weiter. Klicke auf das Symbol, um die App zu öffnen."),
            QSystemTrayIcon.Information, 6000)

    def _leave_background(self):
        self._in_background = False
        if self._tray is not None:
            self._tray.hide()
        self._bring_to_front()

    def _bring_to_front(self):
        """Fenster zeigen (auch wenn eine zweite Instanz gestartet wurde)."""
        if self._in_background:
            self._leave_background()
            return
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    # ── Tray ──────────────────────────────────────────────────
    def _ensure_tray(self) -> QSystemTrayIcon:
        if self._tray is not None:
            return self._tray
        icon = QApplication.windowIcon()
        tray = QSystemTrayIcon(icon if not icon.isNull() else self.windowIcon(), self)
        menu = QMenu(self)
        self._tray_status_action = menu.addAction("")
        self._tray_status_action.setEnabled(False)
        menu.addSeparator()
        menu.addAction(_tr("Öffnen"), self._leave_background)
        self._tray_stop_action = menu.addAction(_tr("Aufnahme stoppen"), self._tray_stop_recording)
        menu.addSeparator()
        menu.addAction(_tr("Beenden"), self._tray_quit)
        menu.aboutToShow.connect(self._update_tray)
        tray.setContextMenu(menu)
        self._tray_menu = menu
        tray.activated.connect(self._on_tray_activated)
        self._tray = tray
        return tray

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._leave_background()

    def _tray_status_text(self) -> str:
        if self.recorder.is_recording:
            return _tr("Nimmt auf: {}").format(self.recorder.current_title)
        upcoming = self._upcoming_recordings()
        if upcoming:
            nxt = upcoming[0]
            return _tr("Nächste Aufnahme: {} ({})").format(
                self._rec_title(nxt), _when(nxt.start_timestamp))
        return _tr("Keine Aufnahme geplant")

    def _update_tray(self):
        if self._tray is None:
            return
        status = self._tray_status_text()
        self._tray_status_action.setText(status)
        self._tray_stop_action.setVisible(self.recorder.is_recording)
        self._tray.setToolTip("MF IPTV Player\n" + status)

    def _tray_stop_recording(self):
        if not self.recorder.is_recording:
            return
        self.recorder.stop()
        changed = False
        for rec in self.schedule_manager.get_all():
            if rec.status == "recording":
                rec.status = "done"
                changed = True
        if changed:
            try:
                self.schedule_manager.save()
            except Exception:
                pass
        self._sync_record_buttons(False)
        self._update_tray()
        self._background_maybe_quit()

    def _tray_quit(self):
        if self.recorder.is_recording:
            answer = QMessageBox.question(
                None, _tr("Aufnahme läuft"),
                _tr("Gerade läuft eine Aufnahme. Trotzdem beenden? Die Aufnahme wird gestoppt."))
            if answer != QMessageBox.Yes:
                return
        self._quit_app()

    # ── Meldungen aus der Aufnahme-Steuerung ─────────────────
    def _schedule_notice(self, text: str):
        """Statuszeile im Fenster; im Hintergrund als Benachrichtigung am Tray."""
        self.status_bar.showMessage(text)
        if self._in_background and self._tray is not None:
            self._tray.showMessage("MF IPTV Player", text, QSystemTrayIcon.Information, 8000)
        self._update_tray()

    def _background_maybe_quit(self):
        """Im Hintergrund und nichts mehr zu tun → App beenden."""
        if not self._in_background or self.recorder.is_recording or self._upcoming_recordings():
            return
        if self._tray is not None:
            self._tray.showMessage(
                _tr("Alle Aufnahmen fertig"),
                _tr("Die App wurde beendet."),
                QSystemTrayIcon.Information, 5000)
        # Kurz warten, damit die Meldung noch erscheint
        QTimer.singleShot(4000, self._quit_if_still_idle)

    def _quit_if_still_idle(self):
        if self._in_background and not self.recorder.is_recording and not self._upcoming_recordings():
            self._quit_app()

    def _quit_app(self):
        self._force_quit = True
        self._shutdown()
        QApplication.quit()
