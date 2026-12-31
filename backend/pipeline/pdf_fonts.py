"""A PDF font whose table "character code -> letter" contradicts the font's own encoding.

A PDF may carry two tables for one font: the encoding it is drawn with, and `ToUnicode`, used only
when text is copied. Several Acts of the Malaysian portal, the Communications and Multimedia Act
1998 and its Commission Act among them, have a `ToUnicode` that sends BOTH "1" and "2" to one
hidden character and most capitals to small letters, while the encoding is right. The page prints
"16. (1) The Commission"; the text layer gave "16. (\\x18) the Commission". The splitter did not
see "(1)", so half the sections of the Commission Act were glued to the one before, and the
quotes held a hidden character. The two digits cannot be told apart afterwards: the repair has to
happen where the codes are still known (2027-01-01).
"""
from __future__ import annotations

_ALNUM = [c for c in range(0x30, 0x7B) if chr(c).isalnum()]
_STANDARD = {"WinAnsiEncoding", "MacRomanEncoding", "StandardEncoding"}


def wrong_codes(mapping: dict[int, str]) -> dict[int, str]:
    """{code: letter it stands for} for the entries of a `ToUnicode` table that are wrong.

    A subset font may number its glyphs freely and still name a standard encoding; there the table
    is right and the encoding is not. So the table is corrected only where it agrees with the
    encoding on most letters, and has sent a letter or digit to a hidden character or changed
    nothing but its case."""
    seen = [c for c in _ALNUM if c in mapping]
    same = sum(mapping[c].lower() == chr(c).lower() for c in seen)
    if len(seen) < 5 or same < 0.8 * len(seen):
        return {}
    return {c: chr(c) for c in seen if mapping[c] != chr(c)
            and (mapping[c].lower() == chr(c).lower() or all(ord(x) < 32 for x in mapping[c]))}


def _encoding_name(spec) -> str:
    from pdfminer.pdftypes import resolve1
    enc = resolve1((spec or {}).get("Encoding"))
    return getattr(enc, "name", "")


def repair(pdf) -> None:
    """Correct such fonts of an open pdfplumber document as they are loaded."""
    manager = getattr(pdf, "rsrcmgr", None)
    if manager is None:
        return
    load, done = manager.get_font, set()

    def get_font(objid, spec):
        font = load(objid, spec)
        table = getattr(getattr(font, "unicode_map", None), "cid2unichr", None)
        if table and id(font) not in done:
            done.add(id(font))
            if not font.is_multibyte() and _encoding_name(spec) in _STANDARD:
                table.update(wrong_codes(table))
        return font

    manager.get_font = get_font
