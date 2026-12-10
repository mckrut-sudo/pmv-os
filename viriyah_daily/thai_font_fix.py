"""Repair Thai text extracted from Viriyah report PDFs.

The PDF embeds a subset of "Microsoft Sans Serif" whose ToUnicode map is
broken: Thai vowel and tone marks (ั ี ่ ้ ์ ...) are mapped to ordinary
consonants (ร ท น ต ...), so plain text extraction returns garbled names
such as "นาง อรทรย" instead of "นาง อรทัย".

The glyph shapes themselves are correct, so we identify each glyph by a hash
of its outline and look up the real character in ``glyph_map.json``. Because
the outlines come from the same font, the table keeps working when a new
report assigns different character codes.
"""

from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from io import BytesIO

from fontTools.ttLib import TTFont

import sys

# Inside the PyInstaller .exe, bundled data files live under sys._MEIPASS.
_BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
GLYPH_MAP_PATH = os.path.join(_BASE, "glyph_map.json")


def glyph_hash(font: TTFont, glyph_name: str) -> str:
    """Stable hash of a glyph's outline and advance width."""
    glyf = font["glyf"]
    g = glyf[glyph_name]
    coords, ends, flags = g.getCoordinates(glyf)
    adv = font["hmtx"][glyph_name][0]
    payload = json.dumps([list(map(list, coords)), list(ends), [f & 1 for f in flags], adv])
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def font_code_to_glyph(font: TTFont) -> dict[int, str]:
    """Map single-byte character codes to glyph names (symbol cmap at U+F0xx)."""
    out: dict[int, str] = {}
    for table in font["cmap"].tables:
        for code, name in table.cmap.items():
            out[code & 0xFF] = name
    return out


@lru_cache(maxsize=1)
def load_glyph_map() -> dict[str, str]:
    with open(GLYPH_MAP_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def build_code_map(font_bytes: bytes) -> dict[int, str]:
    """Return {char code: correct text} for every glyph we recognise."""
    font = TTFont(BytesIO(font_bytes))
    table = load_glyph_map()
    result = {}
    for code, name in font_code_to_glyph(font).items():
        h = glyph_hash(font, name)
        if h in table:
            result[code] = table[h]
    return result


_installed = False


def install() -> None:
    """Patch pdfminer so every char it reports uses the repaired text.

    Must be called before opening PDFs with pdfplumber/pdfminer.
    """
    global _installed
    if _installed:
        return
    import pdfminer.pdffont as pdffont
    from pdfminer.pdftypes import resolve1

    def make_patch(original):  # type: ignore[no-untyped-def]
        def to_unichr(self, cid):  # type: ignore[no-untyped-def]
            fix = getattr(self, "_thai_fix", None)
            if fix is None:
                fix = {}
                try:
                    descriptor = resolve1(getattr(self, "descriptor", None) or {})
                    stream = resolve1(descriptor.get("FontFile2")) if descriptor else None
                    if stream is not None:
                        fix = build_code_map(stream.get_data())
                except Exception:  # fall back to the PDF's own map
                    fix = {}
                self._thai_fix = fix
            if cid in fix:
                return fix[cid]
            return original(self, cid)

        return to_unichr

    # pdfminer defines to_unichr on several font classes; patch each one.
    for obj in list(vars(pdffont).values()):
        if isinstance(obj, type) and "to_unichr" in vars(obj):
            obj.to_unichr = make_patch(vars(obj)["to_unichr"])
    _installed = True


def normalise_thai(text: str) -> str:
    """Join split SARA AM (ํ + า -> ำ) and tidy spaces."""
    text = text.replace("ํา", "ำ")
    return " ".join(text.split())
