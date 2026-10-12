"""
Zentrale Design-Tokens (Farben).

Jede Farbe der Oberflaeche ist hier genau einmal definiert. Python-Code
verwendet die Konstanten direkt (z.B. QColor(theme.LIVE)), Stylesheets
schreiben Platzhalter und laufen durch qss():

    widget.setStyleSheet(theme.qss("color: @text-2; background: @accent/40;"))

"@name" wird zur Farbe, "@name/40" zu rgba(r, g, b, 40) (Alpha 0-255 wie in Qt).
Unbekannte Namen bleiben unveraendert stehen.

Farbregeln: accent = Interaktion/Auswahl, live = laeuft gerade/Fortschritt,
danger = Aufnahme/Fehler/Loeschen, success = OK/aktiv, gold = Favorit/Bewertung.
"""
import re

# Akzent (Interaktion, Auswahl)
ACCENT = "#0078d4"
ACCENT_HOVER = "#1a8ae8"
ACCENT_PRESSED = "#006cc1"

# Laeuft gerade / Fortschritt
LIVE = "#e8691a"

# Aufnahme, Fehler, destruktive Aktionen
DANGER = "#e5484d"
DANGER_HOVER = "#ef6166"
DANGER_STRONG = "#c4383d"

# Erfolg / aktiv
SUCCESS = "#30a46c"
SUCCESS_HOVER = "#3cb87c"
SUCCESS_TEXT = "#6fcf97"

# Favorit
GOLD = "#f0c040"

# Text: primaer / sekundaer / tertiaer (Labels, Hinweise)
TEXT_1 = "#ededf2"
TEXT_2 = "#a6a6b8"
TEXT_3 = "#8a8aa0"

_TOKENS = {
    "accent": ACCENT,
    "accent-hover": ACCENT_HOVER,
    "accent-pressed": ACCENT_PRESSED,
    "live": LIVE,
    "danger": DANGER,
    "danger-hover": DANGER_HOVER,
    "danger-strong": DANGER_STRONG,
    "success": SUCCESS,
    "success-hover": SUCCESS_HOVER,
    "success-text": SUCCESS_TEXT,
    "gold": GOLD,
    "text-1": TEXT_1,
    "text-2": TEXT_2,
    "text-3": TEXT_3,
}

_PATTERN = re.compile(r"@([a-z][a-z0-9-]*[a-z0-9])(?:/(\d{1,3}))?")


def rgba(color: str, alpha: int) -> str:
    """'#rrggbb' + Alpha (0-255) -> 'rgba(r, g, b, a)'."""
    h = color.lstrip("#")
    return f"rgba({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)}, {alpha})"


def _sub(m: re.Match) -> str:
    color = _TOKENS.get(m.group(1))
    if color is None:
        return m.group(0)
    return rgba(color, int(m.group(2))) if m.group(2) else color


def qss(text: str) -> str:
    """Ersetzt @token und @token/alpha in Stylesheets bzw. Rich-Text."""
    return _PATTERN.sub(_sub, text)
