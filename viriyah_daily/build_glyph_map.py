"""Build glyph_map.json from a Viriyah report whose mark codes are known.

Developer tool, run once per new font variant:

    python build_glyph_map.py sample.pdf

In the reference report the PDF's ToUnicode map is right for every glyph that
has a width, and wrong for the zero-width Thai marks. The marks were
identified by reading the rendered page (code -> real mark) and are listed in
MARKS below. Existing entries in glyph_map.json are kept.
"""

import json
import sys

import pypdf
from fontTools.ttLib import TTFont
from io import BytesIO

from thai_font_fix import GLYPH_MAP_PATH, font_code_to_glyph, glyph_hash

# Codes of zero-width marks in the reference report (download.pdf, 10/12/2569).
MARKS = {
    38: "ั",   # ั
    80: "ื",   # ื
    60: "้",   # ้
    62: "ี",   # ี
    63: "่",   # ่
    78: "้",   # ้ (raised, above an upper vowel)
    45: "์",   # ์
    71: "ึ",   # ึ
    47: "ิ",   # ิ
    74: "ุ",   # ุ
    89: "ู",   # ู
    123: "์",  # ์ (raised)
    82: "ํ",   # ํ (first half of ำ)
    95: "่",   # ่ (lowered)
    94: "็",   # ็
}


def main(path: str) -> None:
    reader = pypdf.PdfReader(path)
    try:
        with open(GLYPH_MAP_PATH, encoding="utf-8") as fh:
            table = json.load(fh)
    except FileNotFoundError:
        table = {}

    done = set()
    for page in reader.pages:
        for font_ref in page["/Resources"]["/Font"].values():
            fobj = font_ref.get_object()
            key = getattr(font_ref, "idnum", id(fobj))
            if key in done:
                continue
            done.add(key)
            data = fobj["/FontDescriptor"].get_object()["/FontFile2"].get_object().get_data()
            font = TTFont(BytesIO(data))
            # ToUnicode text per code, as the PDF claims it
            from pdfminer.cmapdb import FileUnicodeMap, CMapParser
            tu = FileUnicodeMap()
            CMapParser(tu, BytesIO(fobj["/ToUnicode"].get_object().get_data())).run()
            for code, name in font_code_to_glyph(font).items():
                text = MARKS.get(code) or tu.cid2unichr.get(code)
                if text:
                    table[glyph_hash(font, name)] = text

    with open(GLYPH_MAP_PATH, "w", encoding="utf-8") as fh:
        json.dump(table, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print(f"{len(table)} glyphs in {GLYPH_MAP_PATH}")


if __name__ == "__main__":
    main(sys.argv[1])
