"""Law identity: is THIS cited law the same instrument as THAT document?

Small pure rules, shared by the evaluation tools (tools/stage_ledger.py,
tools/provision_scorecard.py). Each rule answers one narrow question and each carries the guard
that stops it from linking two different instruments, because a false match is worse than a
false miss: a miss shows up as a gap someone investigates, a false match silently counts a law
as found — and, on the output side, a row citing the parent Act as a HIT for its Rules.

The failure each rule exists for:

  · `fold_digits` / `years`      — Thai statutes write years in Thai digits under the Buddhist
                                   era ("พ.ศ. ๒๕๖๒"), the same statute is cited as "B.E.2562" or
                                   "2019". All three fold to one Gregorian year.
  · `norm_name` / `name_key`     — `linkage._norm` replaces every non-`\\w` char with a space,
                                   and Python's `\\w` excludes combining marks, so a Thai title
                                   lost its vowel and tone marks. This keeps them.
  · `expand_institutions`        — a regulator's own listing abbreviates its committee ("กมช.")
                                   where the citation writes the committee's full name.
  · `name_variants`              — a cited name written "English (native)" is two names; the
                                   combined string matches neither portal title cleanly and
                                   contains short titles it is not.
  · `instrument_kind` / `is_amending` + `names_match`
                                 — containment alone let "X Act" match "X Rules", "X Code of
                                   Practice", "X (Amendment) Act" and "Finance X Act"; a year on
                                   both sides that disagrees, a different instrument kind in the
                                   same script, an amending instrument against a principal one,
                                   or a short key covering too little of the long one, each
                                   blocks it.
  · `number_keys` / `numbers_match`
                                 — compound numbers ("77-FZ", "9/ABC.01/2021") carry the year
                                   next to them when one is written; equal numbers with
                                   different years are different laws.
  · `act_numbers`                — "Act 709" is an act number; "Act 2012" is a year.
  · `id_instrument_key`          — Indonesian instruments are identified by type + number +
                                   year, written "Government Regulation No. 7 of 2001" in
                                   English and "Peraturan Pemerintah (PP) Nomor 7 Tahun 2001" on
                                   the portal; the bare number alone recurs across types/years.
  · `title_head`                 — a document's own number is in the head of its title; a
                                   number in the subject part ("… amending Law No. 3 of 2001")
                                   is a REFERENCE to another law.
  · `url_identity_keys`          — `compare_to_key.url_keys` minus the two shapes that collide:
                                   a year read as a document id, and the bare path of a URL whose
                                   identity is in its query string.

Every example in tests/test_law_identity.py is invented; nothing here is copied from the
benchmark (it lives in a private repository).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

# ─────────────────────────── digits and years ───────────────────────────


def fold_digits(text: str) -> str:
    """Any Unicode decimal digit (Thai ๒, Devanagari २, full-width ２ …) → ASCII."""
    return "".join(str(unicodedata.decimal(c)) if not c.isascii()
                   and unicodedata.decimal(c, None) is not None else c for c in (text or ""))


#: Buddhist-era year behind its marker: Thai "พ.ศ." or Latin "B.E.".
_BE_YEAR = re.compile(r"(?:พ\s*\.?\s*ศ\s*\.?|\bB\s*\.?\s*E\s*\.?)\s*(25\d{2})", re.I)
_GREG_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def years(text: str) -> frozenset[int]:
    """Gregorian years written in `text`; Buddhist-era years (behind พ.ศ./B.E.) converted."""
    t = fold_digits(text)
    out = {int(y) - 543 for y in _BE_YEAR.findall(t)}
    out |= {int(y) for y in _GREG_YEAR.findall(_BE_YEAR.sub(" ", t))}
    return frozenset(out)


def years_compatible(a: frozenset[int], b: frozenset[int]) -> bool:
    """Two citations whose years are BOTH known and share none are different instruments."""
    return not a or not b or bool(a & b)


# ─────────────────────────── names ───────────────────────────
def _is_mark(c: str) -> bool:
    return unicodedata.category(c).startswith("M")


#: Thai typed two ways for one glyph: SARA E twice for SARA AE, NIKHAHIT + SARA AA for SARA AM.
_THAI_SPELLING = (("\u0e40\u0e40", "\u0e41"), ("\u0e4d\u0e32", "\u0e33"))


#: Institutions whose name an official listing writes as an abbreviation and a citation in full.
#: Institutional names only — never a law's name or number: this says that two spellings name one
#: body, nothing about which instruments exist. Add a row when a listing is seen to use one.
INSTITUTION_ABBREVIATIONS: dict[str, str] = {
    # Thailand
    "กมช": "คณะกรรมการการรักษาความมั่นคงปลอดภัยไซเบอร์แห่งชาติ",
    "สกมช": "สำนักงานคณะกรรมการการรักษาความมั่นคงปลอดภัยไซเบอร์แห่งชาติ",
    "กกม": "คณะกรรมการกำกับดูแลด้านความมั่นคงปลอดภัยไซเบอร์",
    "สคส": "สำนักงานคณะกรรมการคุ้มครองข้อมูลส่วนบุคคล",
    "กสทช": "คณะกรรมการกิจการกระจายเสียง กิจการโทรทัศน์ และกิจการโทรคมนาคมแห่งชาติ",
    "ธปท": "ธนาคารแห่งประเทศไทย",
    # India
    "IFSCA": "International Financial Services Centres Authority",
    "IRDAI": "Insurance Regulatory and Development Authority of India",
    "SEBI": "Securities and Exchange Board of India",
    "RBI": "Reserve Bank of India",
    # subjects a financial regulator's listing writes as letters
    "AML": "Anti Money Laundering",
    "CFT": "Counter Terrorist Financing",
    "KYC": "Know Your Customer",
    "COB": "on Conduct of Business",
}
#: Thai runs words together, so the abbreviation may be glued to the instrument word before it.
_ABBR_LEAD = ("ประกาศ", "ระเบียบ", "ข้อบังคับ", "คำสั่ง", "มติ", "ของ")


def _abbr_regex(table: dict[str, str]) -> re.Pattern:
    alts = "|".join(re.escape(a) for a in sorted(table, key=len, reverse=True))
    lead = "|".join(f"(?<={w})" for w in _ABBR_LEAD)
    # The full stop is part of the abbreviation. Without it the letters must stand alone, or a
    # word that merely begins with them would be rewritten.
    return re.compile(rf"(?:(?<![\u0e00-\u0e7fA-Za-z])|{lead})({alts})"
                      rf"(?:\.|(?![\u0e00-\u0e7fA-Za-z]))")


def expand_institutions(text: str, table: dict[str, str] | None = None) -> str:
    """`text` with each abbreviated institution written in full. "Full name (ABBR.)" — the way
    a title introduces its own abbreviation — loses the bracket instead of naming it twice."""
    table = INSTITUTION_ABBREVIATIONS if table is None else table
    if not table or not any(a in text for a in table):
        return text
    for abbr, full in table.items():
        text = re.sub(rf"({re.escape(full)})\s*[(（]\s*{re.escape(abbr)}\.?\s*[)）]", r"\1 ", text)
    return _abbr_regex(table).sub(lambda m: table[m.group(1)], text)


#: Which print of the text a listing offers ("– updated as on August 3, 2026", "as amended up to
#: …", "v6.0"): the name of the instrument ends before it.
_PRINT = re.compile(r"[\s,(\[–-]*\b(?:(?:as\s+)?(?:amended|updated)\s+(?:as\s+on|up\s*to|till)\b"
                    r".*$|v\d+(?:\.\d+)*\s*$)", re.I | re.S)
_LATIN_ACCENT = re.compile(r"[\u00c0-\u00f6\u00f8-\u00ff]")
#: "(Guidelines for Harbour Rules) Rules, 2011": a word a listing typed twice.
_TWICE = re.compile(r"\b([a-z]{4,}) \1\b")


def norm_name(text: str) -> str:
    """`linkage._norm`, made safe for combining marks and non-ASCII digits.

    Digits are folded and Buddhist-era years dropped first, then every char that is neither
    alphanumeric nor a combining mark becomes a space, then linkage's Malay→English phrases,
    year and noise-word rules apply unchanged — so on Latin text the result is `_norm`'s."""
    from .linkage import _MS_EN, _NOISE_RE, _YEAR_RE
    t = unicodedata.normalize("NFC", _PRINT.sub("", fold_digits(text)))
    t = _LATIN_ACCENT.sub(lambda m: unicodedata.normalize("NFD", m.group())[0], t)
    for typed, canon in _THAI_SPELLING:
        t = t.replace(typed, canon)
    t = _BE_YEAR.sub(" ", expand_institutions(t)).lower()
    t = "".join(c if (c.isalnum() or _is_mark(c) or c.isspace()) else " " for c in t)
    t = re.sub(r"\s+", " ", t)
    t = _TWICE.sub(r"\1", t)
    for rx, en in _MS_EN:
        t = rx.sub(en, t)
    t = _YEAR_RE.sub(" ", t)
    t = _NOISE_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def name_key(text: str) -> str:
    """`norm_name` without spaces: portal titles drop or add spaces between words."""
    return norm_name(text).replace(" ", "")


_OPEN, _CLOSE = "《(（[", "》)）]"


def _bracket_spans(s: str) -> list[tuple[int, int]]:
    """(start, end) of every OUTERMOST bracketed segment, brackets included; nesting-aware, so
    "(… committee (abbr.) regarding …)" is one segment, not "(abbr.)"."""
    spans, depth, start = [], 0, 0
    for i, c in enumerate(s):
        if c in _OPEN:
            if depth == 0:
                start = i
            depth += 1
        elif c in _CLOSE and depth:
            depth -= 1
            if depth == 0:
                spans.append((start, i + 1))
    return spans


def _native_letters(s: str) -> int:
    return sum(1 for c in s if c.isalpha() and not c.isascii())


def _ascii_letters(s: str) -> int:
    return sum(1 for c in s if c.isalpha() and c.isascii())


def script_of(text: str) -> str:
    """'latin' or 'native' — which side of a bilingual citation a name is on."""
    return "latin" if _ascii_letters(text) >= _native_letters(text) else "native"


def name_variants(name: str) -> list[str]:
    """A name written "English (native)" / "English《native》" → [English, native].

    Only a bracketed segment in a non-Latin script is split off: "(Amendment)" stays part of
    the name it qualifies. A name without such a segment is returned unchanged."""
    name = (name or "").strip()
    spans = [(a, b) for a, b in _bracket_spans(name)
             if _native_letters(name[a + 1:b - 1]) >= 2
             and _native_letters(name[a + 1:b - 1]) > _ascii_letters(name[a + 1:b - 1])]
    if not spans:
        return [name] if name else []
    natives = [name[a + 1:b - 1].strip() for a, b in spans]
    rest, last = [], 0
    for a, b in spans:
        rest.append(name[last:a])
        last = b
    rest = re.sub(r"\s+", " ", " ".join(rest + [name[last:]])).strip()
    # Only a BILINGUAL citation is split. A native title quoting another title in brackets
    # ("关于修改《X法》的决定", the decision amending X) is one name, and X is not it.
    if _ascii_letters(rest) < 3 or script_of(rest) != "latin":
        return [name]
    return list(dict.fromkeys([rest] + natives))


# Instrument kinds. Latin patterns are tried on the name with bracketed segments removed
# ("IT (Intermediary Guidelines and Ethics Code) Rules" is RULES); the earliest match wins and
# ties go to the earlier pattern, so "Code of Practice" beats "Code".
_LATIN_KINDS = [
    ("code_of_practice", r"\bcode of (?:practice|conduct)\b|\bkod (?:tata )?amalan\b"),
    ("standard", r"\bstandards?\b|\bspecifications?\b"),
    ("guideline", r"\bguidelines?\b|\bguide\b|\bgaris panduan\b|\badvisory\b|\bhandbook\b"
                  r"|\bframework\b|\bimpact assessment\b"),
    ("policy", r"\bpolicy\b|\bstrateg(?:y|i)\b|\bplan\b|\bdoctrine\b|\bconcept\b"),
    ("licence", r"\blicen[cs]e\b|\bterms and conditions\b"),
    ("circular", r"\bcircular\b|\bsurat edaran\b|\bpekeliling\b"),
    ("direction", r"\bdirections?\b|\bdirectives?\b"),
    ("notification", r"\bnotifications?\b|\bnotice\b|\bannouncement\b"),
    ("rules", r"\brules\b"),
    ("regulation", r"\bregulations?\b|\bperaturan\b|\bmeasures\b"),
    ("order", r"\border\b|\bdecree\b|\bresolution\b|\bdecision\b|\bkeputusan\b"),
    ("act", r"\bacts?\b|\blaws?\b|\bcode\b|\bundang[- ]undang\b|\bakta\b|\bordinance\b"
            r"|\benactment\b|\bbill\b"),
]
_LATIN_KINDS_RE = [(k, re.compile(p, re.I)) for k, p in _LATIN_KINDS]
# Chinese titles end in their kind; 办法 must be tried before 法.
_ZH_KINDS = [("measures", ("办法",)), ("regulation", ("条例",)), ("provisions", ("规定",)),
             ("decision", ("决定",)), ("notice", ("通知", "公告")), ("opinion", ("意见",)),
             ("standard", ("规范", "标准", "规程")), ("plan", ("预案", "方案", "计划", "规划")),
             ("guideline", ("指引", "指南")), ("rules", ("细则", "规则")), ("act", ("法",))]
# Thai and Russian titles begin with theirs.
_PREFIX_KINDS = [("act", ("พระราชบัญญัติ", "พระราชกำหนด", "ประมวลกฎหมาย", "федеральный закон",
                          "федеральный конституционный закон", "кодекс")),
                 ("order", ("พระราชกฤษฎีกา", "คำสั่ง", "постановление", "указ", "приказ",
                            "распоряжение")),
                 ("regulation", ("กฎกระทรวง", "ระเบียบ", "ข้อบังคับ")),
                 ("notification", ("ประกาศ",))]
_ZH_STRIP = re.compile(r"[（(][^）)]*[）)]|[\s《》〈〉“”\"']")
_HAN = re.compile(r"[\u4e00-\u9fff]")


def instrument_kind(name: str) -> str | None:
    """The kind of instrument a title names (act, rules, regulation, notification, code of
    practice, guideline, order …), or None when the title does not say."""
    t = unicodedata.normalize("NFC", (name or "").strip())
    if not t:
        return None
    if _HAN.search(t) and script_of(t) == "native":
        z = _ZH_STRIP.sub("", t)
        z = re.sub(r"修正案$|草案$", "", z)
        for kind, sufs in _ZH_KINDS:
            if z.endswith(sufs):
                return kind
        return None
    low = re.sub(r"\s+", " ", t.lower()).lstrip("\"'“«​\u200b ")
    for kind, pres in _PREFIX_KINDS:
        if low.replace(" ", "").startswith(tuple(p.replace(" ", "") for p in pres)):
            return kind
    if script_of(t) != "latin":
        return None
    flat = re.sub(r"\([^()]*\)", " ", low)
    best: tuple[int, int, str] | None = None
    for i, (kind, rx) in enumerate(_LATIN_KINDS_RE):
        m = rx.search(flat)
        if m and (best is None or (m.start(), i) < best[:2]):
            best = (m.start(), i, kind)
    return best[2] if best else None


_AMENDING = re.compile(r"\bamend(?:ment|ments|ing)?\b|\bpindaan\b|\bperubahan\b|修改|修正"
                       r"|แก้ไขเพิ่มเติม|внесении изменени|нэмэлт,? өөрчлөлт", re.I)


def is_amending(name: str) -> bool:
    """Does the title name an AMENDING instrument (as opposed to the principal one)?"""
    return bool(_AMENDING.search(name or ""))


@dataclass(frozen=True)
class NameKey:
    key: str
    years: frozenset
    kind: str | None
    amending: bool
    script: str


#: names shorter than this, once normalised, identify nothing
MIN_KEY = 4
#: containment counts only when the shorter key covers this share of the longer one —
#: "companies" inside "financecompanies" (0.56) is another Act; "incometax" inside
#: "incometax53" (0.82) is the same one with its act number written out.
MIN_COVER = 0.7


#: "Government of India, Ministry of Y, <name>": a citation may open with the bodies that issued
#: the instrument. Only a state and its ministry, spelled out and set off by a comma; a
#: regulator's name ("X Authority (Y) Regulations") is part of the instrument's own.
_ISSUER_LEAD = re.compile(
    r"^Government of [A-Z][\w ]{2,30},\s*(?:(?:Ministry|Department) of [^,()]{3,80}"
    r"(?:\s*\([A-Za-z]{2,10}\))?,\s*)?", re.I)


def without_issuer(name: str) -> str | None:
    """The name without the state and ministry written before it, or None when there is none, or
    when what is left is too short to name anything."""
    rest = _ISSUER_LEAD.sub("", name or "", count=1).strip()
    return rest if rest != (name or "").strip() and len(name_key(rest)) >= MIN_KEY else None


def name_keys(names, extra_years: frozenset = frozenset()) -> list[NameKey]:
    """Every usable NameKey of a citation. `extra_years` (the document's own year, from its
    number field) is attached to names that carry no year of their own."""
    out: dict[tuple, NameKey] = {}
    for n in names:
        vs = name_variants(n)
        for v in vs + [w for w in map(without_issuer, vs) if w]:
            k = name_key(v)
            if len(k) < MIN_KEY:
                continue
            nk = NameKey(k, years(v) or frozenset(extra_years), instrument_kind(v),
                         is_amending(v), script_of(v))
            out[(nk.key, nk.years, nk.kind, nk.amending)] = nk
    return list(out.values())


def names_compatible(a: NameKey, b: NameKey) -> bool:
    if not years_compatible(a.years, b.years):
        return False
    if a.script == b.script:
        if a.amending != b.amending:
            return False
        if a.kind and b.kind and a.kind != b.kind:
            return False
    return True


def names_match(a: NameKey, b: NameKey, min_cover: float = MIN_COVER) -> bool:
    """Same key, or one key containing the other with enough coverage — and compatible."""
    if a.key != b.key:
        short, long_ = sorted((a.key, b.key), key=len)
        if short not in long_ or len(short) < min_cover * len(long_):
            return False
    return names_compatible(a, b)


# ─────────────────────────── numbers ───────────────────────────
_CYR_SUFFIX = (("ФКЗ", "FKZ"), ("ФЗ", "FZ"))
#: a digit run joined to more characters by '-' or '/': "152-FZ", "11/POJK.03/2022", "395-1"
_NUM_TOKEN = re.compile(r"(?<![\w/])\d{1,5}(?:[-/][0-9A-Z][0-9A-Z.]*)+")
_DATE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}")
_BARE_INT = re.compile(r"^\d+$")
#: how far from a number its year may be written ("№ 5-FZ of 10 January 1996")
_YEAR_WINDOW = 30


def fold_number_text(s: str) -> str:
    t = fold_digits(s).upper()
    for cyr, lat in _CYR_SUFFIX:
        t = t.replace(cyr, lat)
    return t


def number_keys(text: str) -> set[tuple[str, int | None]]:
    """Compound instrument numbers in `text`, each with the year written next to it (None when
    no year is). Bare integers and dates never qualify."""
    t = fold_number_text(text)
    t_be = _BE_YEAR.sub(lambda m: " " * len(m.group(0)), t)
    ypos = [(m.start(), int(m.group(1))) for m in _GREG_YEAR.finditer(t_be)]
    ypos += [(m.start(), int(m.group(1)) - 543) for m in _BE_YEAR.finditer(t)]
    out: set[tuple[str, int | None]] = set()
    for m in _NUM_TOKEN.finditer(t):
        tok = m.group(0).rstrip(".")
        if _DATE.fullmatch(tok):
            continue
        inner = _GREG_YEAR.findall(tok)
        if inner:
            out.add((tok, int(inner[-1])))
            continue
        near = [(min(abs(p - m.start()), abs(p - m.end())), y) for p, y in ypos
                if not (m.start() <= p < m.end())]
        near = [x for x in near if x[0] <= _YEAR_WINDOW]
        out.add((tok, min(near)[1] if near else None))
    return out


def numbers_match(a, b) -> bool:
    """Equal numbers whose years, when both are written, agree."""
    return any(n1 == n2 and (y1 is None or y2 is None or y1 == y2)
               for n1, y1 in a for n2, y2 in b)


def plain_number(s: str) -> str | None:
    """A number field given whole ("A1727", "11/ABC.02/2020"): folded, or None when it is a
    bare integer, which identifies nothing on its own."""
    t = fold_number_text(s).strip()
    return None if not t or _BARE_INT.match(t) else t


_ACTNO = re.compile(r"\bact\s*([A-Z]?\d{1,4}[A-Z]?)\b", re.I)


def act_numbers(names) -> set[str]:
    """Malaysian-style act numbers ("Act 709", "Act A1727") — never a year ("Act 2012")."""
    out = set()
    for n in names:
        for m in _ACTNO.finditer(n or ""):
            v = m.group(1).upper()
            if not _GREG_YEAR.fullmatch(v):
                out.add(v)
    return out


_HEAD_SPLIT = re.compile(
    r"\s+[—–-]\s+|\s+(?:tentang|concerning|regarding|on|about|เรื่อง)\s+|[«\"“”‘]", re.I)


def title_head(title: str) -> str:
    """The part of a title that names the instrument itself, before its subject. Numbers in
    the subject ("… amending Law No. 3 of 2001") belong to OTHER laws."""
    return _HEAD_SPLIT.split(title or "", maxsplit=1)[0]


# ─────────────────────────── Indonesian instruments ───────────────────────────
# Kind of an Indonesian instrument, in Indonesian and in the English the citations use. Only
# the text BEFORE the number is searched, so a later "… implementing Law No. 3" cannot set it.
_ID_KINDS = [
    ("UUDRT", r"undang[- ]undang darurat"),
    ("PERPPU", r"\bperppu\b|peraturan pemerintah pengganti undang|government regulation in lieu"),
    ("POJK", r"peraturan (?:otoritas jasa keuangan|ojk)|\bpojk\b"
             r"|financial services? authority regulation"
             r"|regulation of (?:the )?financial services? authority"),
    ("SEOJK", r"surat edaran (?:otoritas jasa keuangan|ojk)|\bseojk\b"
              r"|financial services? authority circular"),
    ("PBI", r"peraturan bank indonesia|\bpbi\b|bank indonesia regulation"
            r"|regulation of bank indonesia"),
    ("BSSN", r"peraturan (?:badan siber dan sandi negara|bssn)|\bbssn regulation"
             r"|national cyber and (?:encryption|crypto) agency regulation"
             r"|regulation of the national cyber and (?:encryption|crypto) agency"),
    ("PP", r"peraturan pemerintah|\(pp\)|^pp\b|government regulation"
           r"|regulation of the government"),
    ("PERPRES", r"peraturan presiden|\bperpres\b|presidential regulation"
                r"|regulation of the president"),
    ("KEPPRES", r"keputusan presiden|\bkeppres\b|presidential decree"),
    ("PERMEN", r"peraturan menteri|\bpermen\w*|regulation of the minister"
               r"|minister(?: of [a-z ,]+?)? regulation|ministerial regulation"),
    ("UU", r"undang[- ]undang|\(uu\)|^uu\b|\blaws?\b"),
]
_ID_KINDS_RE = [(k, re.compile(p, re.I)) for k, p in _ID_KINDS]
# The issuing ministry of a ministerial regulation. Numbers restart per ministry and year, so a
# PERMEN key without its ministry would link two ministries' regulations.
_ID_MINISTRY = [
    ("DAGRI", r"dalam negeri|home affairs|permendagri"),
    ("KOMDIGI", r"komunikasi dan digital|communications? and digital|komdigi"),
    ("KOMINFO", r"komunikasi dan informatika|communications? and informat|kominfo"),
    ("KES", r"kesehatan|\bhealth\b|permenkes"),
    ("DAG", r"perdagangan|\btrade\b|permendag"),
    ("LU", r"luar negeri|foreign affairs|permenlu"),
    ("KEU", r"keuangan|\bfinance\b|\bpmk\b"),
]
_ID_MINISTRY_RE = [(k, re.compile(p, re.I)) for k, p in _ID_MINISTRY]
_ID_NO = re.compile(r"\b(?:no|nomor|number|nr)\b\.?\s*(\d{1,4}(?:\s*/\s*[\w.]+)*)", re.I)
_ID_YEAR_AFTER = re.compile(r"^\s*(?:,|/)?\s*(?:tahun|of|year)?\s*((?:19|20)\d{2})\b", re.I)
_TRAILING_YEAR = re.compile(r"((?:19|20)\d{2})\W*$")


def id_instrument_key(text: str) -> str | None:
    """'PP:7:2001', 'PERMEN/KOMINFO:5:2020', 'PBI:12/3:2010' … for an Indonesian instrument
    named in either language; None unless kind, number and year are all certain."""
    t = re.sub(r"\s+", " ", fold_digits(text or "")).strip()
    m = _ID_NO.search(t)
    if not m:
        return None
    prefix = t[:m.start()]
    best = None
    for i, (kind, rx) in enumerate(_ID_KINDS_RE):
        k = rx.search(prefix)
        if k and (best is None or (k.start(), i) < best[:2]):
            best = (k.start(), i, kind)
    if not best:
        return None
    kind = best[2]
    ministry = ""
    if kind == "PERMEN":
        ministry = next((code for code, rx in _ID_MINISTRY_RE if rx.search(prefix)), "")
        if not ministry:
            return None
        kind = f"PERMEN/{ministry}"
    segs = [s.strip() for s in m.group(1).split("/")]
    lead = []
    for s in segs:
        if not s.isdigit() or (lead and _GREG_YEAR.fullmatch(s)):
            break
        lead.append(str(int(s)))
    year = next((int(s) for s in reversed(segs) if _GREG_YEAR.fullmatch(s)), None)
    if year is None:
        after = _ID_YEAR_AFTER.match(t[m.end():])
        if after:
            year = int(after.group(1))
    if year is None:
        tail = _TRAILING_YEAR.search(t)
        year = int(tail.group(1)) if tail else None
    if not lead or year is None:
        return None
    return f"{kind}:{'/'.join(lead)}:{year}"


# ─────────────────────────── URLs ───────────────────────────
_ARCHIVE = re.compile(r"^https?://web\.archive\.org/web/\d+[a-z_]*/(https?://.+)$", re.I)
#: a folder named by date ("202409", "20240917") — shared by everything published that month
_DATE_SEG = re.compile(r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-3]\d)?")
#: query parameters that never identify a document
_NOISE_PARAMS = re.compile(r"^(?:utm_\w*|fbclid|gclid|download|ref|lang)$", re.I)


def url_identity_keys(url: str) -> set[str]:
    """Comparable forms of a document URL, stricter than `compare_to_key.url_keys`.

    · literal host+path, or host+path?query when the query carries the identity — the bare
      path of "…/detail?lawId=7" is every law's path, so it is NOT emitted then;
      tracking parameters (utm_*, download …) are dropped before deciding;
    · host#id, where id is the LAST purely-numeric path segment (3+ digits), else the
      longest purely-numeric query value — never a year ("/uploads/2024/08/…"), never a run
      of digits inside a token ("CPC2010", "C2021A00098": the run number restarts every
      year), and never a repository prefix shared by every document ("/handle/123456789/42"
      takes 42)."""
    u = (url or "").strip()
    if not u:
        return set()
    m = _ARCHIVE.match(u)
    if m:
        u = m.group(1)
    s = urlsplit(u)
    host = s.netloc.lower().removeprefix("www.")
    path = unquote(s.path).lower().rstrip("/")
    params = [p.split("=", 1) + [""] for p in s.query.split("&") if p]
    params = [(k, v) for k, v, *_ in params if not _NOISE_PARAMS.match(k)]
    query = "&".join(f"{k}={v}" if v else k for k, v in params).lower()
    out = {f"{host}{path}?{query}" if query else f"{host}{path}"}
    segs = [x for x in path.split("/") if x.isdigit() and len(x) >= 3
            and not _GREG_YEAR.fullmatch(x) and not _DATE_SEG.fullmatch(x)]
    vals = [v for _, v in params if v.isdigit() and len(v) >= 2 and not _GREG_YEAR.fullmatch(v)]
    ident = segs[-1] if segs else (max(vals, key=len) if vals else None)
    if ident:
        out.add(f"{host}#{int(ident)}")
    return out


_SLUG_EXT = re.compile(r"\.(?:html?|php|aspx?|pdf|docx?)$", re.I)


def url_slug_name(url: str) -> str | None:
    """The title a portal writes into its URL ("/code-of-practice-for-the-x-sector/") as a
    name, or None. Only a wordy last segment qualifies — at least four tokens, most of them
    words — so ids, dates and "uu-no-5-tahun-2001"-style number slugs give nothing."""
    u = (url or "").strip()
    m = _ARCHIVE.match(u)
    if m:
        u = m.group(1)
    segs = [s for s in unquote(urlsplit(u).path).split("/") if s]
    if not segs:
        return None
    toks = [t for t in re.split(r"[-_+\s]+", _SLUG_EXT.sub("", segs[-1])) if t]
    words = [t for t in toks if any(c.isalpha() for c in t) and not any(c.isdigit() for c in t)]
    if len(words) < 4 or len(words) < 0.75 * len(toks):
        return None
    return " ".join(toks)
