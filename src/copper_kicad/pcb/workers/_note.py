"""KiChow's own note in a board file, and how it survives a save.

The note is the board property ``COPPER_OUTLINE``: where the outline came from, the height limits of an enclosure, and
whether every part sits where KiChow put it (docs/BOARD_ELEGANCE.md, Provenance). Since KiCad 10.0.7
``pcbnew.SaveBoard`` and ``kicad-cli pcb drc --save-board`` first replace all properties of a board with the text
variables of its project (``BOARD::SynchronizeProperties``). That dropped the note at every save, and KiChow took its own
outline for one that the user drew. ``restore`` puts the line back into the saved text. Where KiCad writes it itself
(10.0.6) it changes nothing.

Used by both workers (inside KiCad's Python) and by ``pcb/board.py``. Stdlib only.
"""
import re

PROP = "COPPER_OUTLINE"
_LINE = re.compile(rb'^\t\(property "' + PROP.encode() + rb'" "((?:[^"\\]|\\.)*)"\)', re.M)
_SETUP = re.compile(rb'\n\t\(setup\b.*?\n\t\)', re.S)
_END = re.compile(rb'\r?\n\)\s*\Z')
_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r"}         # as KiCad's OUTPUTFORMATTER::Quotes writes them


def of_board(b):
    """The note of a loaded board, "" when it has none. Read it before SaveBoard: that empties it in memory too."""
    try:
        for k, v in dict(b.GetProperties()).items():      # keys come back as wxString objects
            if str(k) == PROP:
                return str(v)
    except Exception:  # noqa: BLE001
        pass
    return ""


def of_text(data):
    """The note in the bytes of a board file, "" when it has none."""
    m = _LINE.search(data)
    if not m:
        return ""
    back = {v[1]: k for k, v in _ESCAPES.items()}
    return re.sub(r"\\(.)", lambda e: back.get(e.group(1), e.group(1)), m.group(1).decode("utf-8", "replace"))


def restore(data, note):
    """The bytes of a saved board with ``note`` in them, at the place where KiCad writes board properties. ``data`` itself
    when there is nothing to change."""
    if not note:
        return data
    text = "".join(_ESCAPES.get(c, c) for c in note)
    line = b'\t(property "' + PROP.encode() + b'" "' + text.encode("utf-8") + b'")'
    m = _LINE.search(data)
    if m:       # written by KiCad: the same text, or an old one when the project has a text variable of this name
        return data if m.group(0) == line else data[:m.start()] + line + data[m.end():]
    m = _SETUP.search(data)
    end = None if m else _END.search(data)
    if not m and not end:
        return data
    at = m.end() if m else end.start()
    return data[:at] + (b"\r\n" if b"\r\n" in data[:200] else b"\n") + line + data[at:]


def save(pcbnew, b, path):
    """``SaveBoard`` that keeps the note. False when KiCad could not save."""
    note = of_board(b)
    if not pcbnew.SaveBoard(path, b, True):
        return False
    with open(path, "rb") as f:
        data = f.read()
    kept = restore(data, note)
    if kept is not data:
        with open(path, "wb") as f:
            f.write(kept)
    return True
