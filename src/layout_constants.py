"""
Zentrale Layout-Konstanten fuer groessenabhaengiges Sizing.

Werte, die vorher an mehreren Stellen unabhaengig als Magic Numbers
dupliziert waren, leben hier, damit Anpassungen fuer unterschiedliche
Bildschirmgroessen/DPI-Einstellungen nur an einer Stelle noetig sind.
"""

# Sidebar: aufgeklappt mit Text, eingeklappt nur Icons (Nutzerwahl, gespeichert)
SIDEBAR_WIDTH = 220
SIDEBAR_COLLAPSED_WIDTH = 64

# Gemeinsame Kopfleiste ueber Kategorie-Panel, Senderliste und Player
HEADER_BAND_HEIGHT = 40
HEADER_BAND_QSS = "background: rgba(8, 8, 20, 215); border: none; border-bottom: 1px solid rgba(255, 255, 255, 10);"

# Live-Kanalliste (neben dem Player im Live-Modus)
LIVE_CHANNEL_AREA_DEFAULT_WIDTH = 360        # Startwert, bevor Inhalt gemessen wurde
LIVE_CHANNEL_AREA_MIN_WIDTH = 300
LIVE_CHANNEL_AREA_MAX_WIDTH = 500            # Obergrenze bei gespeicherter Inhaltsbreite
LIVE_CHANNEL_AREA_CONTENT_MAX_WIDTH = 560    # Obergrenze bei automatischer Inhaltsmessung
LIVE_CHANNEL_AREA_WIDTH_RATIO = 0.19         # Breite Fenster: Liste waechst mit (Untergrenze)
LIVE_CHANNEL_AREA_RATIO_MAX_WIDTH = 440

# Kategorie-Panel: angedockte Spalte ab dieser Breite der Hauptseite (ohne Sidebar),
# darunter Overlay ueber der Senderliste
CATEGORY_PANEL_WIDTH = 240                  # Mindestbreite; waechst mit dem Fenster
CATEGORY_PANEL_MAX_WIDTH = 300
CATEGORY_PANEL_WIDTH_RATIO = 0.12           # Anteil an der Hauptseiten-Breite
CATEGORY_PANEL_OVERLAY_MAX_WIDTH = 320
CATEGORY_PANEL_DOCK_MIN_WIDTH_LIVE = 1400   # Live: Spalte + Senderliste + Player
CATEGORY_PANEL_DOCK_MIN_WIDTH_GRID = 900    # Filme/Serien: Spalte + Poster-Grid
CATEGORY_PANEL_DOCK_HYSTERESIS = 40         # Loesen erst 40px unter der Schwelle

# VOD/Serien-Grid
GRID_MIN_CELL_WIDTH = 180
GRID_TARGET_CELL_WIDTH = 210  # Spaltenzahl richtet sich danach -> gleich grosse Poster auf allen Breiten
GRID_POSTER_ASPECT_RATIO = 1.5
GRID_TITLE_AREA_HEIGHT = 48
GRID_CELL_HORIZONTAL_PADDING = 16

# Fullscreen-Steuerleiste
FULLSCREEN_CONTROLS_MIN_HEIGHT = 90
FULLSCREEN_CONTROLS_MAX_HEIGHT_RATIO = 0.45

# Info-Overlay (Senderlogo + JETZT/DANACH) - Logo skaliert mit der Player-Hoehe
INFO_OVERLAY_LOGO_MIN = 44
INFO_OVERLAY_LOGO_MAX = 120
INFO_OVERLAY_LOGO_HEIGHT_RATIO = 0.11
INFO_OVERLAY_TEXT_MIN_HEIGHT = 72   # Platz fuer Sendername + JETZT + DANACH
