"""ZONE 2b — provision extraction.

Splits a document's raw text into Provisions keyed by article/section markers,
preserving VERBATIM wording and recording character spans into the raw text so
any snippet can later be re-verified against source. The law name is derived from
the document title; amendment dates flow from discovery metadata.

Regex covers the common Commonwealth/ASEAN drafting conventions:
  Section 26.  |  Art. 13  |  Article 13  |  Regulation 4  |  Clause 8  |  § 12
"""
from __future__ import annotations

import re

from ..rdtii import document_family
from ..schemas import DiscoveredDoc, Economy, OCRMetrics, Provision
from . import (annex_outline, clause_outline, flattened_numbers, page_frame, paragraph_outline,
               thai_outline, lao_outline)

HEADING_MARK = "\x1e"   # font-detected heading sentinel emitted by ocr._pdf_text_layer
PAGE_MARK = "\x0c"      # page sentinel emitted by ocr._join_pages, as "\x0c<page>\x0c"
PAGE_MARK_RE = re.compile(r"\x0c(\d+)\x0c")

# Provision-boundary markers, line-anchored so cross-references mid-sentence ("apart from",
# "under section 26") never match. Covers the drafting conventions across SG/AU/MY and the
# Finals economies: keyword forms (Section/Article/Regulation/Paragraph/Clause/Rule/By-law/
# Schedule/Part/Division), the Privacy-Act "Australian Privacy Principle N" (APP), and bare
# numbered clauses ("26. Foo"). Part/Division/Schedule REQUIRE a following number so the
# words alone ("Part from", "Schedule of fees") don't trigger.
SECTION_RE = re.compile(
    r"(?im)^[ \t]*(?:"
    r"\x1e[ \t]*(\d{1,3}[A-Za-z]{0,2})\b"                        # group 1: FONT-marked heading number ("77 Requirement…")
    r"|("                                                         # group 2: keyword / numbered markers
    r"(?:australian\s+privacy\s+principle|app)\s*\d+[A-Za-z]?"   #   APP 8 / Australian Privacy Principle 8
    r"|(?:section|sec\.?|s\.)\s*\d+[A-Za-z]{0,2}"                #   Section 26 / Sec. 12B / S. 13
    r"|(?:article|art\.?)\s*\d+[A-Za-z]{0,2}"                    #   Article 13
    r"|(?:regulation|reg\.?)\s*\d+[A-Za-z]{0,2}"
    r"|(?:paragraph|para\.?)\s*\d+[A-Za-z]{0,2}"
    r"|(?:clause|cl\.?)\s*\d+[A-Za-z]{0,2}"
    r"|(?:rule)\s*\d+[A-Za-z]{0,2}"
    r"|(?:by[- ]?law)\s*\d+[A-Za-z]{0,2}"
    r"|(?:schedule|sch\.?)\s+(?!(?<=\n)\d+[A-Za-z]{0,2}\.[ \t]*\S)\d+[A-Za-z]{0,2}"   # Schedule 3; not the heading "Schedule" over "7. (1) …"
    r"|(?:part|division)\s+\d+[A-Za-z]{0,2}(?=\s|$)"             #   Part 5 / Division 2 (needs a number)
    r"|(?:principle)\s+\d+[A-Za-z]?"                             #   Principle 8
    r"|§\s*\d+[A-Za-z]{0,2}"
    r"|\d{1,4}[A-Za-z]{0,2}\.\s*[‐-―]?\s*\(\d+[A-Za-z]?\)"       #   SG "11.—(1)" / MY "20. (1)" section body
    r"|\d+[A-Za-z]{0,2}\.\s+(?=[A-Z])"                           #   "26.  Foo" bare numbered clause
    r")"
    r")"
)

# On a font-marked PDF the markers already pin every numbered section, so we add ONLY the
# structural dividers the number-markers can't see (Schedule/Part/Division) and skip the
# Section/bare-number regex — which on those PDFs only re-matches running headers
# ("Section 77A" page tops) and list items, doubling the count. NOTE: the APP keyword is
# deliberately NOT here — in AU the real "Australian Privacy Principle N—…" headings are
# font-marked (so _MARK_RE catches them, relabelled to "APP N" in extract_provisions), while
# the keyword form ONLY ever appears as a cross-reference ("…Australian Privacy Principle 8.3
# prescribing a country") or a page running-header — both of which it would wrongly split on.
_MARK_RE = re.compile(r"(?im)^[ \t]*\x1e[ \t]*(\d{1,4}[A-Za-z]{0,3}(?:\.\d{1,3}[A-Za-z]{0,2})?)(?![\w.])")
#: Heading numbers only Australia writes: "1041E", "1317AAA", "477.1" (see `ocr._HEADING_NUM_RE`).
_AU_ONLY_MARK_RE = re.compile(r"(?m)^\x1e(?=\s*(?:\d{4}|\d{1,3}[A-Za-z]{3}|\d{1,3}[A-Za-z]{0,3}\.\d))")
_STRUCT_RE = re.compile(
    r"(?im)^[ \t]*("
    r"(?:schedule|sch\.?)\s+\d+[A-Za-z]{0,2}"
    r"|(?:part|division)\s+\d+[A-Za-z]{0,2}(?=\s|$)"
    r")")
# AU structural headings carry an em-dash + Title ("Schedule 1—Australian Privacy Principles",
# "Part 1—Preliminary"); the inline CROSS-REFERENCES that would otherwise match ("set out in
# Schedule 2 to the…", "Part IIIA of the Act", "My Health Record … Part 5") have no em-dash, so
# requiring it skips them — the same cross-ref trap as the APP keyword. Without this, a stray
# "Schedule N"/"Part N" reference becomes a boundary and mis-scopes the sections that follow.
_STRUCT_RE_AU = re.compile(
    r"(?im)^[ \t]*((?:schedule|part|division)\s+\d+[A-Za-z]?)\s*[—–]\s*(?=[A-Z])")
# Chinese statutes number articles as 第<numeral>条, with the numeral written in Han digits
# (第四十条) far more often than Arabic (第40条); chapters use 章 and are the structural divider.
# Line-anchored, because 第X条 also appears mid-sentence as a cross-reference ("依照本法第四十条
# 的规定"), which is exactly the trap the Latin patterns above guard against.
# Spaces are permitted BETWEEN the characters because PDF text extraction routinely inserts
# them into CJK runs: the Hainan Informatisation Regulations extract as "第 一 条", and the
# unspaced pattern found 3 headings in a 56-article statute — a 95% loss that nothing reports.
# The separator class is [ \t　] and deliberately NOT \s: \s matches a newline, which would
# let a "heading" straddle two lines and swallow unrelated text.
_STRUCT_RE_CN = re.compile(
    r"(?m)^[ \t　]*(第[ \t　]*(?:[一二三四五六七八九十百千零〇两0-9][ \t　]*){1,8}[条章节])")
# The ARTICLE pattern — 条 only. Used for provision boundaries, where a chapter heading is
# not a provision. `_STRUCT_RE_CN` above keeps 章 and 节 because ocr.py uses it to ask a
# different question: does this document look structured at all?
_ARTICLE_RE_CN = re.compile(
    r"(?m)^[ 	　]*(第[ 	　]*(?:[一二三四五六七八九十百千零〇两 0-9][ 	　]*){1,8}条)")

# Mongolian statutes head each article "<n> дүгээр зүйл." (ordinal suffix varies with vowel
# harmony: дүгээр/дугаар, and дэх/дахь for some drafting). The 14.1 / 20.1.5 forms below it are
# CLAUSES inside the article — splitting on those would shatter one article into a dozen
# fragments and destroy the verbatim context the grader needs.
# The ordinal is written in DIGITS in modern drafting ("14 дүгээр зүйл") and SPELLED OUT in
# older instruments ("Хоёрдугаар зүйл" = article 2, "Гучингуравдугаар зүйл" = article 33 —
# both from the Constitution, which is cited by operative laws and so reaches extraction).
# A digits-only pattern found nothing in those and the whole instrument collapsed into one
# block, with no error: the quiet failure this economy specialises in. Mongolian builds the
# ordinal as a compound, so up to two Cyrillic words are allowed before the suffix ("Арван
# нэгдүгээр" = eleventh); a single \w+ would miss it.
# The trailing lookahead rejects the GENITIVE/DATIVE forms "зүйлийн" and "зүйлд", which is how
# a cross-reference reads ("…хуулийн 9 дүгээр зүйлийн 1 дэх хэсэг"). Those DO start a line in
# a preamble, so without it the recital that cites another Act becomes an article boundary —
# the same cross-reference trap the Latin and Han patterns above guard against.
_STRUCT_RE_MN = re.compile(
    r"(?im)^[ 	]*("
    r"(?:\d{1,3}|(?:[А-ЯӨҮЁа-яөүё]+[ 	]+){0,1}[А-ЯӨҮЁа-яөүё]+)"
    r"[ 	]*(?:д[үу]г[эа]{0,2}р|дэх|дахь)[ 	]+з[үу]йл)(?![а-яөүё])")
# Mongolian SUBORDINATE legislation numbers its clauses "1.1.", "2.3." at the head of a
# line, with no зүйл anywhere. "2016.05.12" is a date and "125-131" a cross-reference, and
# both start lines in these documents, so the trailing dot is required and the second group
# stays at two digits.
#
# THREE digits on the left, not two, because a ministerial rule numbers its clauses from the
# rule's own number rather than from one: Civil Aviation Rule 191 (lawId=205434) heads its
# clauses "191.1.", "191.3.". At `\d{1,2}` that document matched NOTHING and arrived as a
# single 5,244-character block; at `\d{1,3}` it yields 14. The guards do not depend on the
# width: "2016.05.12" still fails because `\d{1,3}` cannot reach a dot from "2016" by any
# backtracking, and "2.1.1." still fails on the lookahead.
#
# The space after that dot is OPTIONAL, and this was measured, not guessed. legalinfo.mn's
# Word export runs the number straight into the text — "1.1.Энэхүү журмын", no space —
# so `[ 	]+` matched nothing at all. The document it failed on is the Minister of Digital
# Development order A/90 (lawId=16760452348261), which is the panel's OWN citation for
# Mongolia's 6.3: 3,755 characters of clean clause-numbered text that yielded ZERO
# provisions and reached the grader as a single "(document)" block. With the space optional
# the same file yields 9. Nothing raised either way — the run just reported no evidence.
#
# Making it optional costs nothing on the guards, because they are carried by the line
# anchor and the lookahead, not by the space: "2016.05.12" fails (the left group cannot reach
# a dot from "2016"), "125-131" fails (no dot), and the sub-clause "2.1.1." fails because the
# lookahead after "2.1." sees a digit — which is what keeps 2.1 whole instead of shattering
# it into 2.1.1, 2.1.2, …
_CLAUSE_RE_MN = re.compile(r"(?m)^[ 	]*(\d{1,3}\.\d{1,2})\.[ 	]*(?=[^\d])")

# A Mongolian RESOLUTION (тогтоол) numbers its operative points at ONE level — "1.", "2.",
# "3." — and that is the whole document: a recital naming the enabling provision, then the
# points, then the signatures.
#
# Nothing matched them. They carry no зүйл, so _STRUCT_RE_MN finds nothing; they carry no
# "N.N.", so _CLAUSE_RE_MN finds nothing; SECTION_RE below is English. Every Government and
# CRC resolution therefore arrived as ONE provision — fourteen of the twenty-two documents in
# a Mongolia pillar-6 run, including "ҮНДЭСНИЙ СТРАТЕГИ БАТЛАХ ТУХАЙ (Кибер аюулгүй байдал)".
# These are exactly the instruments the panel's own key cites for Mongolia's 6.3, and a
# resolution that reaches the grader whole is a resolution whose operative point cannot be
# quoted or cited.
#
# The pattern is deliberately the LAST thing tried, because a bare "N." is the weakest
# structural claim in this file and inside a law it would be a list item. It is only reached
# when the two law-shaped patterns have already found nothing.
#
# Guards, all carried by the anchor and the lookahead: "1996 оны 4 дүгээр" has no dot after
# the digits; "2016.05.12" is rejected because the lookahead after "2016." — unreachable
# anyway at two digits — would see a digit; "Дугаар 15" is not at the line start; and a bare
# number alone on its own line fails because `\s` is excluded, so a numbered heading with its
# text on the next line is not mistaken for a clause.
_RESOLUTION_RE_MN = re.compile(r"(?m)^[ 	]*(\d{1,2})\.[ 	]*(?=[^\d\s])")

#: A resolution is normally three to five points, and two is an ordinary short one, so the
#: floor is lower than the three the law-shaped patterns use. A single match is not structure
#: — it is one numbered line in an appendix — and leaves the document whole.
_RESOLUTION_MIN = 2

# Trailing site furniture, for the LAST provision only. Every other provision ends where the
# next one begins; the last one runs to the end of the text, so whatever the page puts after
# the law lands inside it — in the Verbatim Snippet column, which is supposed to be the
# statute's own words. PIPL article 74 came out as "this Law takes effect on 1 November 2021"
# followed by a close button, a WeChat link, a back-to-top link and a CMS build stamp.
# `ocr._html_to_text` removes what it can identify structurally; this catches the rest, which
# arrives as bare links with no class on them.
# ── article headings for the civil-law economies on the panel's list ────────────────────
#
# Four drafting traditions, one shape: a keyword and a number at the head of a line. Each was
# written against a real document fetched on 2026-08-30, and the counts below are from those
# files — the ratio is the whole reason every pattern is line-anchored.
#
#   ID  UU 27/2022 (peraturan.bpk.go.id)   "Pasal"   39 occurrences, 24 at line start
#   TH  krisdika.go.th computer-crime act  "มาตรา"   76 occurrences, 18 at line start
#   RU  pravo.gov.ru IPS body              "Статья"   4 occurrences,  4 at line start
#   TL  Jornal da República série 1 no.36  "Artigo"   8 headings, plus lowercase cross-refs
#
# The occurrences that are NOT at a line start are cross-references — "Mengingat Pasal 5",
# "ตามมาตรา ๗", "alínea d) do artigo 116º" — and splitting on them would shatter every article
# into fragments, which is the same trap the Latin and Han patterns above already guard.
#
# Case matters for Portuguese and only for Portuguese: the heading is "Artigo", the
# cross-reference is "artigo", and both occur at the start of a wrapped line in a two-column
# gazette. So these are NOT compiled with re.I.
#
# Numerals are the other per-language detail. Thai statutes number in Thai digits (๑, ๑๐) and
# occasionally Arabic; an article inserted by amendment is "มาตรา ๗/๑". Indonesian carries a
# letter suffix ("Pasal 28J"). Portuguese writes the ordinal indicator, with or without the
# dot before it ("Artigo 1º", "Artigo 2.º", "Artigo 11.º-A"), and U+00BA is a distinct
# character from the degree sign U+00B0 an OCR pass may emit — both are accepted, because
# rejecting the mis-read one would lose the article rather than flag it.
# Same-line space only between "Pasal" and its number: with \s the catchword "Pasal" ending one
# page took the NEXT page's number ("Pasal\n\n\x0c53") and PP 71/2019 grew a second "Pasal 53".
# The text layer of these gazettes misreads digits as letters ("Pasal 7O", "Pasal 2l"); those
# are accepted after a first real digit and repaired in the LABEL only (`_id_label`).
# A heading alone on its line may have a space inside its number ("Pasal 4 1", Perpres 28/2021,
# whose article 41 was filed as a second "Pasal 4").
_ARTICLE_RE_ID = re.compile(
    r"(?m)^[ \t]*(Pasal[ \t]+(?:\d[ \t]\d(?=[ \t]*$)|\d[\dOl]{0,2}[A-Z]{0,2}\b))")
# What follows the number ON THE SAME LINE tells a heading from a cross-reference wrapped onto
# a new line — "…sebagaimana dimaksud dalam ⏎ Pasal 3 wajib ditempatkan…" split Permenkominfo
# 20/2016 art. 17(1) in two and filed its data-centre rule under a "Pasal 3". Measured
# 2026-09-26 over 44 BPK documents: 3,638 headings stand alone on their line; 458 lines carry
# text after the number, and every one continues lower-case or with a comma.
_NOT_A_HEADING_ID = re.compile(r"[ \t]*[a-z,;]")


# The same heading as a poor text layer writes it, alone on its line: "Pasal22", "Pasa1 3", "PasalT2"
# (72), "Pasal lO" (10), "Pasa1 2 1 1" (211), or the number on the line below ("Pasal ⏎ 1") or above
# ("6l ⏎ Pasal"). Thirteen of the 82 instruments of the 2026-12-24 run lost 196 articles to these. A
# reading this free is only ever accepted where it fills a gap in the numbering — `_headings_id`.
_DIGITLIKE_ID = r"[0-9OolIiL|TS](?:[ \t]?[0-9OolIiL|TS]){0,3}"
# The word itself is misread too ("Pasd 257", "Pasa] 487", "Pavl247", "pasal 52": the Election Act's
# scan, 2026-12-27), and marks may stand where the number was ("315 ⏎ Pasal . :").
_PASAL_LOOSE_ID = r"(?:[Pp]as[ae][l1Iit|J7\]]|Pas[dt]|Pasp'l|Pavl)"
_LOOSE_RE_ID = re.compile(
    rf"(?m)^[ \t]*(?:(?P<above>{_DIGITLIKE_ID})[ \t]*\n[ \t]*{_PASAL_LOOSE_ID}[ \t]*(?:[^\w\s(]{{1,3}}[ \t]*){{0,2}}[a-z]?[^\w\s(]?(?=[ \t]*$)|"
    rf"(?P<stain>[.,'`][ \t]*)?{_PASAL_LOOSE_ID}[ \t]*(?P<below>\n[ \t]*)?(?P<num>{_DIGITLIKE_ID})(?P<suf>[A-H]?)"
    rf"(?P<dots>[ \t]*[.…'][ \t.…]*)?$)")
_READ_DIGITS_ID = str.maketrans("OolIiL|TS", "001111175")
# "… sebagaimana dimaksud dalam ⏎ Pasal 64 ⏎ ." — the text layer gives the cited article a line of its
# own. The line ABOVE tells: a heading never follows a preposition or a conjunction.
_CITED_ABOVE_ID = re.compile(
    r"(?i)(?:\b(?:dalam|dimaksud|pada|dan|atau|dengan|dari|oleh|ke|menurut|berdasarkan|ketentuan|"
    r"melanggar|jo\.?|juncto)|,)[ \t]*$")


def _headings_id(text: str) -> list[tuple]:
    """Article headings in document order: every well-printed one that is not a cross-reference,
    and a misread one where the number it can be read as is missing between its neighbours."""
    def cited(pos: int) -> bool:
        above = PAGE_MARK_RE.sub("", text[max(0, pos - 300):pos]).rstrip()
        return bool(_CITED_ABOVE_ID.search(above[-60:]))

    def number(label: str) -> int:
        return int(re.search(r"\d+", label).group())

    at: dict[int, list] = {}
    for m in _ARTICLE_RE_ID.finditer(text):
        if not _NOT_A_HEADING_ID.match(text, m.end()) and not cited(m.start()):
            at[m.start()] = [(m.start(), m.end(), _id_label(m.group(1).strip()), False), None]
    strict = sorted((pos, number(b[0][2])) for pos, b in at.items())
    for m in _LOOSE_RE_ID.finditer(text):
        if cited(m.start()):
            continue
        n = int(re.sub(r"[ \t]", "", m.group("above") or m.group("num")).translate(_READ_DIGITS_ID))
        # one full stop ends a sentence; dots in a row are the page's catchword
        only_next = bool((m.group("above") and n < 100) or m.group("below") or m.group("stain")
                         or (m.group("dots") or "").strip() == ".")
        end = m.end() if m.group("above") or not m.group("dots") else m.start("dots")
        at.setdefault(m.start(), [None, None])[1] = (
            (m.start(), end, f"Pasal {n}{m.group('suf') or ''}", False), n, only_next)
    out, prev = [], 0
    for pos in sorted(at):
        sure, loose = at[pos]
        above = next((n for p, n in strict if p > pos and n > prev), None)
        if loose:
            b, n, only_next = loose
            fits = prev < n < (above or prev + 6) and (n == prev + 1 or not only_next)
            if n == 1 and re.search(r"\bdiubah\b", text[b[1]:b[1] + 400]):
                fits = False                       # "Pasal I" of an amending instrument, not article 1
            if fits and not (sure and prev <= number(sure[2]) < (above or prev + 6)):
                out.append(b)
                prev = n
                continue
        if sure:
            out.append(sure)
            prev = number(sure[2])
    return _unreadable_id(text, out, cited, number)


# A heading whose number the text layer lost altogether: "Pasal", "Pasal :", "Pasal ''", "Pasat j".
_NO_NUMBER_ID = re.compile(r"(?m)^[ \t]*Pasa[l1Iit|J][ \t]*(?:[^\w\s]{1,3}|[a-z])?[ \t]*$")


def _unreadable_id(text: str, heads: list[tuple], cited, number) -> list[tuple]:
    """`heads` with the headings that kept no number, where the numbers around leave one reading:
    one such heading between articles 45 and 47 is article 46, two between 45 and 48 are 46 and
    47. Any other count is left alone. The Election Act's scan has 73 articles that ran on inside
    the one before (2026-12-27)."""
    def catchword(m) -> bool:                      # the next page's first word, at a page's foot
        after = text[m.end():m.end() + 40].lstrip(" \t\r\n")
        return bool(PAGE_MARK_RE.match(after)) or after.startswith("\x0c")

    taken = {b[0] for b in heads}
    bare = [m for m in _NO_NUMBER_ID.finditer(text)
            if m.start() not in taken and not cited(m.start()) and not catchword(m)]
    added = []
    for left, right in zip(heads, heads[1:]):
        lo, hi = number(left[2]), number(right[2])
        between = [m for m in bare if left[1] <= m.start() and m.end() <= right[0]]
        if 0 < hi - lo - 1 == len(between) <= 3:
            added += [(m.start(), m.end(), f"Pasal {lo + 1 + k}", False)
                      for k, m in enumerate(between)]
    return sorted(heads + added)


def _id_label(raw: str) -> str:
    """'Pasal 7O' → 'Pasal 70', 'Pasal 2l' → 'Pasal 21'. No real suffix is O or l."""
    raw = re.sub(r"(?<=\d)[ \t]+(?=\d)", "", raw)
    return re.sub(r"(?<=\d)[Ol]", lambda c: "0" if c.group() == "O" else "1", raw)


# An annex (LAMPIRAN) follows the signatures and is part of the instrument, but it carries no
# "Pasal": before this it ran inside the LAST article, and Permen Komdigi 15/2025's 240,000
# characters of licensing standards were cited as "Pasal 8 (part 6 of 13)" — the 3-month
# usage-record retention duty it imposes on each telecoms licence came out five times under
# one article that says nothing of the kind (2026-09-27). Its heading is "LAMPIRAN [I, II …]"
# on its own line with the instrument's title block right under it — which is what separates
# it from a form inside an annex headed "LAMPIRAN KASUS POSISI PERKARA".
_ANNEX_HEAD_ID = re.compile(
    r"(?m)^[ \t]*LAMPIR[ ]?AN[ \t]*([IVX]{1,5})?(?:"
    r"[ \t]*\n(?:[^\n]*\n){0,2}?[ \t]*(?:PERATURAN|KEPUTUSAN|SALINAN)\b"
    r"|[ \t]+PERATURAN[^\n]*\n(?:[^\n]*\n){0,2}?[ \t]*NOMOR\b"       # on one line, words fused
    r"|[ \t]*\n[^\n]*REPUBLIK INDONESIA[ \t]*\n[ \t]*NOMOR\b)")       # the ministry's name cut short
_ANNEX_PART_ID = re.compile(
    r"(?m)^[ \t]*(?:(?P<sec>[A-Z])|(?P<num>\d{1,3}))\.[ \t]+[A-Z][A-Z0-9 ,/()&.\-]{7,}$")


# A long annex is a manual with chapters: "BAB II", or "II. ANALISIS …", or "B. TUJUAN". The text layer
# may fuse "BABI" and may put the title on the next line.
_ANNEX_LEVELS_ID = (
    ("BAB ", re.compile(r"(?m)^[ \t\"']*BAB[ \t]*([IVXL]+)\b[^\n]*$")),
    ("", re.compile(r"(?m)^[ \t]*([IVXL]+)\.[ \t]+[A-Z][^\n]*$")),
    ("", re.compile(r"(?m)^[ \t]*([A-Z])\.[ \t]*(?:\n[ \t]*)?[A-Z][^\n]*$")),
)
#: An annex shorter than this is read whole.
_ANNEX_LONG_ID = 5000


def _roman(s: str) -> int:
    v = [{"I": 1, "V": 5, "X": 10, "L": 50}[c] for c in s]
    return sum(-a if a < b else a for a, b in zip(v, v[1:] + [0]))


def _annex_chapters_id(text: str, start: int, end: int, name: str, levels=_ANNEX_LEVELS_ID) -> list[tuple]:
    """[(position, "Lampiran, BAB II")] of a long annex's chapters, by the first level that counts
    from its beginning; a chapter still too long for one unit is cut at the level below."""
    if end - start < _ANNEX_LONG_ID:
        return []
    for k, (word, rx) in enumerate(levels):
        run: list[tuple[int, str, int]] = []
        for m in rx.finditer(text, start, end):
            n = ord(m.group(1)) - 64 if rx is _ANNEX_LEVELS_ID[2][1] else _roman(m.group(1))
            if n - (run[-1][2] if run else 0) == 1 or (run and word and n - run[-1][2] == 2):
                run.append((m.start(), m.group(1), n))
        # a contents list, or the skeleton of a report form, has its headings line under line,
        # and one that starts near the end belongs to a form at the back.
        if (len(run) < 2 or (end - run[0][0]) / len(run) < 800
                or run[0][0] - start > (end - start) / 3):
            continue
        out: list[tuple] = []
        for i, (pos, n, _) in enumerate(run):
            stop = run[i + 1][0] if i + 1 < len(run) else end
            label = f"{name}{'.' if ', ' in name else ', '}{word}{n}"
            out.append((pos, pos, label, False))
            if stop - pos > MAX_SNIPPET:
                out += _annex_chapters_id(text, pos + 1, stop, label, levels[k + 1:])
        return out
    return []


def _annexes_id(text: str, out: list[tuple]) -> list[tuple]:
    """Article boundaries up to the first annex, then one boundary per annex entry."""
    heads = list(_ANNEX_HEAD_ID.finditer(text))
    if not heads:
        return out
    keep = [b for b in out if b[0] < heads[0].start()]
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        name = f"Lampiran {h.group(1) or ''}".rstrip()
        keep.append((h.start(), h.start(), name, False))
        sec, entries = "", []
        for m in _ANNEX_PART_ID.finditer(text, h.end(), end):
            if m.group("sec"):
                sec = m.group("sec")
                continue
            n = m.group("num")
            entries.append((m.start(), m.start(), f"{name}, {sec + '.' if sec else 'angka '}{n}", False))
        chapters = _annex_chapters_id(text, h.end(), end, name) if len(entries) < 3 else []
        names = {c[2] for c in chapters}
        keep += sorted([*chapters, *(e for e in entries if not chapters
                                     or e[2].rpartition(".")[0] in names)])
    return keep


def _drop_catchwords_id(out: list[tuple]) -> list[tuple]:
    """The gazette ends a page with a catchword naming the next page's first article ("Pasal 17
    . . ."), so that article is found twice within a page header's distance. Keep the real
    heading. A lone catchword stays: when the real heading is misread (PP 71/2019 art. 27 on
    2026-09-26) it is the only correct boundary left."""
    keep = []
    for i, b in enumerate(out):
        nxt = out[i + 1] if i + 1 < len(out) else None
        if nxt and nxt[2] == b[2] and nxt[0] - b[0] < 400:
            continue
        keep.append(b)
    return keep


# The official elucidation ("PENJELASAN ATAS UNDANG-UNDANG …") follows the signatures and
# numbers its notes "Pasal 1 Cukup jelas." again. It explains; it does not bind, and inside
# the last article it made PP 82/2012 "Pasal 90" — its commencement clause — a 6.3 answer
# because the general elucidation mentions data centres. Some gazettes letter-space the
# heading; UU 27/2022's text layer lost it entirely, and there "I. UMUM" (general part) and
# "II. PASAL DEMI PASAL" (article by article) are what is left to find it by.
_ELUCIDATION_ID = re.compile(
    r"(?m)^[ \t]*P[ \t]*E[ \t]*N[ \t]*J[ \t]*E[ \t]*L[ \t]*A[ \t]*S[ \t]*A[ \t]*N[ \t]*\n[ \t]*ATAS\b")
_ELUCIDATION_GENERAL_ID = re.compile(r"(?m)^[ \t]*I\.?[ \t]*UMUM[ \t]*$")
_ELUCIDATION_ARTICLES_ID = re.compile(r"(?m)^[ \t]*(?:II\.?[ \t]*)?PASAL[ \t]*DEMI[ \t]*PASAL[ \t]*$")


def _elucidation_start_id(text: str) -> int | None:
    """Where the elucidation begins, looking only past the first 30% (the body comes first)."""
    floor = int(len(text) * 0.3)
    art = _ELUCIDATION_ARTICLES_ID.search(text, floor)
    hits = [m.start() for m in (_ELUCIDATION_ID.search(text, floor), art) if m]
    if art:
        gen = _ELUCIDATION_GENERAL_ID.search(text, floor, art.start())
        if gen:
            hits.append(gen.start())
    return min(hits) if hits else None
# "Статья 10.2-1" is its own article (149-FZ inserts them); without the "-1" it was labelled
# "Статья 10.2" and 149-FZ carried duplicate 10.2 / 15.x labels (measured 2026-09-26).
# Up to six figures: where a page lost the superscript, 389.36 reads "38936" (`flattened_numbers`).
_ARTICLE_RE_RU = re.compile(r"(?m)^[ \t]*(Статья\s+\d{1,6}(?:\.\d{1,2}(?:-\d{1,2})?)?)")
# ทวิ / ตรี / จัตวา … are Thai bis / ter / quater: "มาตรา ๗ ทวิ" is a different article from
# "มาตรา ๗", and without the suffix both were labelled "มาตรา ๗" (measured 2026-09-26: 3 shared
# labels in the District Courts Act, 2 in the Revenue Code).
_ARTICLE_RE_TH = re.compile(
    r"(?m)^[ \t]*(มาตรา[ \t]*[๐-๙\d]{1,4}(?:/[๐-๙\d]{1,3})?"
    r"(?:[ \t]*(?:ทวิ|ตรี|จัตวา|เบญจ|ฉ|สัตต|อัฏฐ|นว|ทศ)(?![ก-๛]))?)")
_ARTICLE_RE_TL = re.compile(r"(?m)^[ \t]*(Artigo\s+\d{1,3}\.?[º°]?(?:-[A-Z])?)")

# ── subordinate instruments: points, not articles ─────────────────────────────────────────
# Only a STATUTE numbers "มาตรา N" / "Статья N". The instruments made under one number their
# operative units differently, and until 2026-09-26 every one of them reached the grader as a
# single "(document)" or as "(passage k of N)" blocks — measured in that day's runs: Thailand's
# National Cybersecurity Committee notifications (the answer key's 7.2 citations, 39,754 chars,
# 18 "ข้อ" clauses) and a Bank of Thailand IT-outsourcing notice; Russia's Government
# resolutions on cross-border transfer (Nos. 6 and 24 of 2023 — 6.4 evidence) and its FSB and
# ministry orders.
#
# THAILAND. A notification (ประกาศ) or regulation (ระเบียบ) numbers its clauses "ข้อ ๑". The
# digit is REQUIRED — "ข้อมูล" (data) also opens with ข้อ and starts many a line.
_CLAUSE_RE_TH = re.compile(
    r"(?m)^[ \t]*(ข้อ[ \t]*([๐-๙\d]{1,3})(?:/[๐-๙\d]{1,3})?"
    r"(?:[ \t]*(?:ทวิ|ตรี|จัตวา)(?![ก-๛]))?)(?=\.?[ \t]|$)")
# A page read by OCR loses the space after the number ("ข้อ๗ให้สำนักงาน…"): the same clause, with a
# letter that can begin a Thai word directly behind it. "ด" before a digit is a misread "๑"
# ("ข้อ ด๓"). See `_clauses_th` for when it is used.
_CLAUSE_RE_TH_OCR = re.compile(
    r"(?m)^[ \t]*(ข้อ[ \t]*((?:ด(?=[๐-๙\d]))?[๐-๙\d]{1,3})(?:/[๐-๙\d]{1,3})?"
    r"(?:[ \t]*(?:ทวิ|ตรี|จัตวา)(?![ก-๛]))?)(?=[ \t]|$|[ก-ฮเ-ไ\"“(])")
# law.go.th's `content_all` has no line breaks at all, so a notice kept only as that text shows
# its numbering INLINE: "1. เหตุผลในการออกประกาศ … 2. อำนาจตามกฎหมาย …". Taken only as an
# unbroken run 1, 2, 3 … (see _in_sequence), so a year, a decimal or a nested list is not.
_INLINE_ITEM_TH = re.compile(r"(?<![\d๐-๙./])([๐-๙\d]{1,2})\.[ \t]+(?=\S)")
# RUSSIA. A resolution (постановление) or order (приказ) numbers its operative points "1.",
# "2." at line start, sub-points "1.1." inside them; the instrument it approves — Правила,
# Порядок, Положение … — follows as an annex whose points restart at 1. "1." followed by a
# digit is a sub-point and is not a boundary.
# [^\S\n], not [ \t]: pravo.gov.ru puts a NO-BREAK SPACE after the point number
# ("1.\xa0Утвердить"), and a pattern allowing only space and tab found no point at all in the
# Government's cross-border-transfer resolutions.
_POINT_RE_RU = re.compile(r"(?m)^[^\S\n]*(\d{1,3})\.(?!\d)(?=[^\S\n]*\S)")
_ANNEX_RE_RU = re.compile(r"(?m)^[^\S\n]*(?:(УТВЕРЖДЕН[АЫО]?|Приложение)[^\S\n]*$|"
                          r"(Приложение[^\S\n]*№[^\S\n]*\d+)\b)")
_ANNEX_TITLE_RE_RU = re.compile(
    r"(?m)^[ \t]*(ПРАВИЛА|ПОРЯДОК|ПОЛОЖЕНИЕ|ТРЕБОВАНИЯ|ПЕРЕЧЕНЬ|РЕГЛАМЕНТ|МЕТОДИКА|СОСТАВ|"
    r"Правила|Порядок|Положение|Требования|Перечень|Регламент|Методика|Технические условия)\b")
_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_TO_THAI_DIGITS = str.maketrans("0123456789ด", "๐๑๒๓๔๕๖๗๘๙๑")
# A notification's annex restarts its clause numbering at ข้อ ๑ under a heading of its own.
# Without scoping, the last body clause swallowed the whole annex: the Cybersecurity
# Committee's threat-levels notification became ข้อ ๑–๔ plus a "ข้อ ๕" of 20,000 characters.
_ANNEX_HEAD_TH = re.compile(r"(ภาคผนวก|เอกสารแนบท้าย|บัญชีท้าย|แนบท้าย)")


# "ประกาศ ณ วันที่ …" and a signature close a notification. What follows is its attachment, which opens
# on a page of its own under "ภาคผนวก ก", "เอกสารแนบ ๒ ท้ายประกาศ …" or its own title.
_CLOSING_TH = re.compile(r"(?m)^[ \t]*ประกาศ[ \t]*ณ[ \t]*วันที่[^\n]*\n")
_ATTACHED_TH = re.compile(r"(?m)^[ \t]*((?:ภาคผนวก|เอกสารแนบ)(?:[ \t]+(?:[ก-ฮ]|[๐-๙\d]{1,2})(?=[ \t.\n]))?)"
                          r"[ \t.]*(?:(?:แนบ)?ท้าย[^\n]*)?$")
_ATTACHED_MIN_TH = 1000


def _attachments_th(text: str, clauses: list[tuple]) -> list[tuple]:
    """The clauses, plus the attachment that used to run on inside the last of them: one boundary per
    attachment heading, and the attachment's own outline where it has one."""
    out = list(clauses)
    for i, c in enumerate(clauses):
        end = clauses[i + 1][0] if i + 1 < len(clauses) else len(text)
        closing = _CLOSING_TH.search(text, c[0], end)
        if not closing:
            continue
        gap = re.compile(r"\n[ \t]*\n|\x0c").search(text, closing.end(), min(end, closing.end() + 400))
        if not gap or end - gap.end() < _ATTACHED_MIN_TH:
            continue
        start = gap.start()
        heads = [(m.start(), m.group(1).strip()) for m in _ATTACHED_TH.finditer(text, start, end)]
        heads = [h for k, h in enumerate(heads) if h[1] not in {n for _, n in heads[:k]}]
        if not heads or heads[0][0] - start > 100:
            taken = any(n == "ภาคผนวก" for _, n in heads)
            heads.insert(0, (start, "เอกสารแนบท้าย" if taken else "ภาคผนวก"))
        for k, (pos, name) in enumerate(heads):
            stop = heads[k + 1][0] if k + 1 < len(heads) else end
            out.append((pos, pos, name, False))
            own = thai_outline.split(text[pos:stop]) or []
            if any("." in label for _, label in own):
                out += [(pos + p, pos + p, f"{name}, {label.rpartition(', ')[2]}", False)
                        for p, label in own if p]
    return sorted(out, key=lambda b: b[0])


def _clauses_th(text: str) -> list[tuple]:
    """ข้อ clauses in 1, 2, 3 … runs; a run that restarts at ๑ after a real run is an annex,
    labelled with the annex heading found just before it ("ภาคผนวก, ข้อ ๑").

    The cross-border transfer notice of 2023, read by OCR, writes "ข้อ๑", "ข้อ 3ใน": the strict
    form found none of its 14 clauses. The looser one is used only where it finds a longer run."""
    strict = _clause_run_th(text, _CLAUSE_RE_TH)
    loose = _clause_run_th(text, _CLAUSE_RE_TH_OCR, gaps=True)
    if len(loose) < len(strict) + 2:
        return strict
    # the citation is written the way the notice prints it, whatever the reader did to the digits
    return [(a, b, re.sub(r"ข้อ[ \t]*([๐-๙\d/ด]+)",
                          lambda m: "ข้อ " + m.group(1).translate(_TO_THAI_DIGITS), label), c)
            for a, b, label, c in loose]


def _clause_run_th(text: str, pattern: re.Pattern, gaps: bool = False) -> list[tuple]:
    """`gaps`: the reader may lose a whole line, clause ๒ with it. One number may then be passed
    over, and only when it is nowhere later in the text (else this is a wrapped reference)."""
    out, want, scope = [], 1, None
    found = [(m, int(m.group(2).replace("ด", "๑").translate(_THAI_DIGITS)))
             for m in pattern.finditer(text)]
    for i, (m, n) in enumerate(found):
        if gaps and out and n == want + 1 and all(k != want for _, k in found[i:]):
            want = n
        if n == 1 and want > 3:
            h = None
            for h in _ANNEX_HEAD_TH.finditer(text, max(0, m.start() - 600), m.start()):
                pass
            scope, want = (h.group(1) if h else "ภาคผนวก"), 1
        if n == want:
            label = m.group(1).strip()
            out.append((m.start(), m.end(), f"{scope}, {label}" if scope else label, False))
            want += 1
    return out


def _in_sequence(matches, number_of) -> list:
    """The matches that form an unbroken 1, 2, 3 … run, in order. A number that is not the
    next one expected is skipped rather than accepted, so a year, a cross-reference ("see 5.")
    or a nested list cannot start or break the count."""
    out, want = [], 1
    for m in matches:
        try:
            n = int(number_of(m).translate(_THAI_DIGITS))
        except ValueError:
            continue
        if n == want:
            out.append(m)
            want += 1
    return out


def _points_ru(text: str) -> list[tuple]:
    """Resolution/order points, each labelled with the scope it belongs to: "Пункт 2" in the
    resolution itself, "Правила, пункт 3" or "Приложение № 1, пункт 3" inside an annex — the
    way a Russian citation reads ("пункт 3 Правил"). Boundaries START at the marker, so the
    snippet keeps its own "3." (end == start)."""
    scopes = [(0, None)]
    for m in _ANNEX_RE_RU.finditer(text):
        head = (m.group(1) or m.group(2) or "").strip()
        name = (re.sub(r"\s+", " ", head)
                if head.startswith("Приложение") and "№" in head else None)
        t = _ANNEX_TITLE_RE_RU.search(text, m.end(), m.end() + 800)
        if t and not name:
            name = t.group(1).capitalize()
        scopes.append((m.start(), name or "Приложение"))
    out = []
    for i, (s0, name) in enumerate(scopes):
        s1 = scopes[i + 1][0] if i + 1 < len(scopes) else len(text)
        want, restarts = 1, 0
        for m in _POINT_RE_RU.finditer(text, s0, s1):
            n = int(m.group(1))
            if n == 1 and want > 3:
                # Numbering restarted inside one scope: an annex whose heading we did not
                # recognise. Continuing the count would label ITS point 3 as the order's
                # point 3 — the failure seen on FSB order No. 553 before its "Приложение
                # №\xa01" heading was matched — so open an unnamed annex scope instead.
                restarts += 1
                name, want = ("Приложение" if not name else f"{name}, приложение"), 1
            if n != want:
                continue
            label = f"{name}, пункт {n}" if name else f"Пункт {n}"
            out.append((m.start(), m.start(), label, False))
            want += 1
    return out

#: economy → its article pattern. Membership of this table is what routes an economy down the
#: civil-law branch in `_boundaries`, so adding a language is one line plus its evidence above.
ARTICLE_PATTERNS = {
    Economy.ID: _ARTICLE_RE_ID,
    Economy.RU: _ARTICLE_RE_RU,
    Economy.TH: _ARTICLE_RE_TH,
    Economy.TL: _ARTICLE_RE_TL,
}

_CMS_LINE = re.compile(
    r"publishdate|produced\s+by|版权所有|ICP备|公网安备|承办|技术支持|主办单位", re.I)
#: A line that ends a sentence is content. Chinese and Japanese full stops are included,
#: because the Latin "." never ends a Han-script sentence.
_SENTENCE_END = re.compile(r"[.。．!?！？;；:：]\s*$")


#: Characters that carry a syllable or a word on their own — Han, kana, Thai, Lao, Khmer,
#: Myanmar. Twenty characters of these is a complete legal sentence; twenty characters of
#: Latin is "Privacy Act 1988 2".
_DENSE_SCRIPT = re.compile(r"[぀-ヿ㐀-䶿一-鿿฀-໿"
                           r"ក-៿က-႟]")


def _min_provision_chars(body: str) -> int:
    """How short a provision may be before it is treated as a heading stub.

    A single threshold was a Latin assumption. PIPL article 74 reads
    「本法自2021年11月1日起施行。」 — seventeen characters, a complete and operative provision —
    and the twenty-character floor deleted it. Meanwhile twenty Latin characters really is a
    running header. The floor now depends on which script the body is written in.
    """
    sample = body[:120]
    dense = len(_DENSE_SCRIPT.findall(sample))
    return 8 if dense >= max(len(sample) * 0.3, 4) else 20


def _trim_trailing_furniture(body: str) -> str:
    """Drop trailing lines that are site chrome rather than law.

    Conservative by construction: it stops at the first line from the bottom that reads like
    prose, so it can only ever eat the tail. A line is furniture when it carries no sentence
    terminator and is short enough not to be a clause, or when it is a CMS stamp.
    """
    lines = body.rstrip().split("\n")
    while lines:
        last = lines[-1].strip()
        if not last:
            lines.pop()
            continue
        if _is_furniture_line(last):
            lines.pop()
            continue
        break
    out = "\n".join(lines).strip()
    # Never return nothing. The docstring above used to claim this "can only ever eat the tail"
    # — true for a multi-line page, false for a body that is ONE line, where the tail is
    # everything. India Code publishes a section as a single line, and section 3 of the
    # Information Technology Act vanished entirely: no provision, no error, no log.
    return out or body.strip()


#: A CMS stamp is a SHORT line. The length bound is not cosmetic: `produced by` is in the list
#: to catch a "Produced by …" footer, and it was matched with `.search` against the whole line,
#: so it fired inside statutory prose — "the hash result produced by the algorithm" (IT Act
#: s.3), "have been produced by a computer" (s.43) — and took the provision with it.
_FURNITURE_MAX = 120


def _is_furniture_line(line: str) -> bool:
    """True for a trailing line that is site chrome rather than law."""
    if len(line) > _FURNITURE_MAX:
        return False                      # too long to be a footer, whatever it contains
    return bool(_CMS_LINE.search(line)
                or (len(line) <= 40 and not _SENTENCE_END.search(line)))


_APP_HEADING_RE = re.compile(
    r"^\s*(?:\d{1,3}[A-Za-z]{0,2}\s+)?Australian Privacy Principle\s+(\d+[A-Za-z]?)\b", re.I)
_DOTTED_TOC_RE = re.compile(r"(?m)^.*\.{4,}.*$")        # a table-of-contents dotted-leader line

# AU consolidated PDFs print page furniture BETWEEN and WITHIN provisions that is not law text
# and slips past the repeated-line stripper because the page number varies each page:
#   • a short-title footer ± page number — "356 Privacy Act 1988", "My Health Records Act 2012 89"
#   • a page-top header naming the current section/structural unit in WORD form — "Section 77A",
#     "Schedule 1 Australian Privacy Principles". The REAL headings are font-marked (sections) or
#     carry an em-dash (Schedule/Part), so these word forms are only running headers — note the
#     structural pattern deliberately stops before an em-dash so it never eats a real heading.
_AU_FURNITURE = [
    re.compile(r"(?im)^[ \t]*\d{0,4}[ \t]*[A-Z][A-Za-z ]+? Act (?:19|20)\d{2}[ \t]*\d{0,4}[ \t]*$"),
    # "Section 77A" / "Section 30CB" (two-letter suffix) / "Clause 8" page-top headers
    re.compile(r"(?im)^[ \t]*(?:Section|Clause)\s+\d+[A-Za-z]{0,2}[ \t]*$"),
    # left-aligned page header: "Division 3A …", "Schedule 1 Australian Privacy Principles"
    re.compile(r"(?im)^[ \t]*(?:Schedule|Part|Division)\s+\d+[A-Za-z]{0,2}(?:\s+[A-Z][^\n—–]*)?[ \t]*$"),
    # right-aligned page header: the unit TITLE then the marker last — "Assessments by, or at the
    # direction of, the Commissioner Division 3A". A Title-case line with NO em-dash (so the real
    # "Division 3A—Title" heading is untouched) and the marker as the final token (so a sentence
    # ending in "… Division 3A." keeps its full stop and is not matched).
    re.compile(r"(?im)^(?![ \t]*[(\d])[ \t]*[A-Z][^\n—–]{2,110}?[ \t](?:Division|Part)[ \t]+\d{1,3}[A-Za-z]{0,2}[ \t]*$"),
]


def _strip_au_chrome(text: str) -> str:
    for rx in _AU_FURNITURE:
        text = rx.sub("", text)
    return text


# On text that carries page sentinels the furniture is found by POSITION instead: AU prints its
# running header as the first lines of the page — the unit titles, left- or right-aligned and
# often wrapped, then "Section 77A" — and nothing of the kind mid-page.
#
# Until 2026-12-22 a line-frequency filter did this job: any line occurring four times or more in
# the document was deleted after its first occurrence. A statute repeats itself. Over the 22
# Australian documents of the 2026-09-30 run it deleted "and" 639 times and "or" 297, "(1) A
# person commits an offence if:" 153, "Penalty: Imprisonment for 10 years." 68, "following:" 66 —
# operative words, taken out of the Verbatim Snippet column without a trace. Two of three
# Australian provisions could not be found word for word in the text they came from.
_AU_UNIT = r"(?:Chapter|Part|Division|Subdivision|Schedule)[ \t]+[0-9IVXLCA-Z][0-9A-Za-z.\-]*"
_AU_UNIT_LEFT = re.compile(rf"^({_AU_UNIT})(?:[ \t]+(\S.*))?$")
_AU_UNIT_RIGHT = re.compile(rf"^(\S.*?)[ \t]+({_AU_UNIT})$")
_AU_UNIT_HEADING = re.compile(rf"(?m)^[ \t]*({_AU_UNIT})[ \t]*[—–][ \t]*(\S[^\n]*)$")
_AU_SECTION_LINE = re.compile(r"^(?:Section|Clause)[ \t]+\d+[0-9A-Za-z.\-]*$")
_AU_FOOTER = re.compile(r"^(?:\d{1,4}[ \t]+[A-Z][^\n]{3,90}? Act (?:19|20)\d{2}"
                        r"|[A-Z][^\n]{3,90}? Act (?:19|20)\d{2}[ \t]+(?:\d{1,4}|[ivxl]{1,7}))$")
_AU_ENDNOTES = re.compile(r"^Endnotes?\b")


def _pages(text: str) -> list[str]:
    """[text before the first page, "\\x0c1\\x0c…", "\\x0c2\\x0c…", …]; "".join() gives `text` back."""
    cuts = [0] + [m.start() for m in PAGE_MARK_RE.finditer(text)] + [len(text)]
    return [text[a:b] for a, b in zip(cuts, cuts[1:])]


def _au_header_lines(lines: list[str], titles: dict[str, set[str]]) -> int:
    """How many of a page's opening lines are its running header."""
    for k, line in enumerate(lines[:10]):
        if _AU_SECTION_LINE.match(line):
            above = lines[:k]
            if not above:
                return 1
            if (all(len(x) <= 110 and x[-1] not in ".;:," and "—" not in x for x in above)
                    and any(_AU_UNIT_LEFT.match(x) or _AU_UNIT_RIGHT.match(x) for x in above)):
                return k + 1
            break
    # No section line: a page that opens a Part, a Schedule, a table. A unit line counts only
    # when its title is that unit's own title elsewhere in the document ("Part 5.3—Terrorism"),
    # so "Division 3 of Part 2 applies" at the top of a page stays where it is.
    n = 0
    while n < len(lines):
        for width in (1, 2, 3):
            joined = " ".join(lines[n:n + width])
            left, right = _AU_UNIT_LEFT.match(joined), _AU_UNIT_RIGHT.match(joined)
            pair = ((left.group(1), left.group(2)) if left and left.group(2) else None,
                    (right.group(2), right.group(1)) if right else None)
            if any(p and any(t.startswith(p[1].lower()) for t in titles.get(p[0], ()))
                   for p in pair):
                n += width
                break
        else:
            break
    return n


def _strip_au_page_furniture(text: str) -> str:
    """Drop running headers and footers at page edges, and the endnotes. Everything between a
    page's header and its footer is kept byte for byte."""
    titles: dict[str, set[str]] = {}
    for m in _AU_UNIT_HEADING.finditer(text):
        titles.setdefault(m.group(1), set()).add(m.group(2).strip().lower())
    pages = _pages(text)
    seen_rows: set[str] = set()
    out: list[str] = []
    for i, page in enumerate(pages):
        lines = page.split("\n")
        body = [j for j, l in enumerate(lines) if l.strip() and PAGE_MARK not in l]
        clean = [lines[j].strip() for j in body]
        if (i > len(pages) // 2 and len(clean) > 1 and clean[0] == "Endnotes"
                and _AU_ENDNOTES.match(clean[1])):
            break                                  # legislation and amendment history: not law text
        drop = _au_header_lines(clean, titles)
        # A table that runs over the page repeats its caption and column heads under the header.
        for j in range(drop, min(drop + 3, len(clean))):
            if " ... " in clean[j] and len(clean[j]) <= 160 and clean[j] in seen_rows:
                drop = j + 1
        seen_rows |= {c for c in clean if " ... " in c and len(c) <= 160}
        gone = set(body[:drop])
        for j in body[max(drop, len(body) - 3):]:
            if _AU_FOOTER.match(lines[j].strip()):
                gone.add(j)
        out.append("\n".join(l for j, l in enumerate(lines) if j not in gone))
    return "".join(out)


def _strip_repeated_page_banner(text: str) -> str:
    """Malaysian codes and guidelines: a banner opening or closing four pages or more ("PDP Code
    Of Practice - For Licensees Under The Communications And Multimedia Act 1998"). ocr.py removes
    the ones that are short and on a quarter of the pages; the rest landed inside the clause that
    a page breaks."""
    from collections import Counter
    pages = _pages(text)
    if len(pages) < 5:
        return text

    def edges(page: str) -> list[tuple[int, str]]:
        lines = page.split("\n")
        body = [j for j, l in enumerate(lines) if l.strip() and PAGE_MARK not in l]
        return [(j, re.sub(r"\d+", "#", lines[j].replace(HEADING_MARK, "")).strip())
                for j in dict.fromkeys(body[:1] + body[-1:])]

    for _ in range(3):                             # a two-line banner shows one line at a time
        counts = Counter(t for p in pages for t in {t for _j, t in edges(p)})
        banner = {t for t, c in counts.items()
                  if c >= 4 and len(t) >= 20 and t[-1] not in ".;:," and t[0] != "#"}
        if not banner:
            break
        for i, p in enumerate(pages):
            gone = {j for j, t in edges(p) if t in banner}
            if gone:
                pages[i] = "\n".join(l for j, l in enumerate(p.split("\n")) if j not in gone)
    return "".join(pages)


def _strip_au_table_continuation(text: str) -> str:
    """When a table spans a page, AU repeats its caption + column-header row at the top of the
    next page ("Permitted CRB disclosures" / "Item  If the disclosure is to … the condition or
    conditions are …"). Keep the FIRST occurrence (the real table header, part of the verbatim
    provision) and drop later repeats — plus the caption line directly above a repeat. A
    column-header row is recognised by its ' … ' (space-ellipsis) column gaps, which body
    prose effectively never has."""
    lines = text.split("\n")
    seen: set[str] = set()
    drop: set[int] = set()
    for i, ln in enumerate(lines):
        n = ln.strip()
        if " ... " in n and len(n) <= 160:             # a table column-header row
            if n in seen:
                drop.add(i)
                j = i - 1
                while j >= 0 and not lines[j].strip():  # skip blanks up to the repeated caption
                    j -= 1
                if j >= 0:
                    drop.add(j)
            else:
                seen.add(n)
    if not drop:
        return text
    return "\n".join(l for k, l in enumerate(lines) if k not in drop)

# SG/MY drafting: a section is NUMBERED at the margin — "11.—(1)" (SG em-dash), "20. (1)" (MY
# space-paren), "26. Foo" (bare). The "Section/Regulation/Paragraph/Article N" keyword forms in
# these statutes are ALWAYS cross-references to the parent Act ("…under section 28 of the Act"),
# so treating them as boundaries shreds a provision into cross-ref fragments. This profile keeps
# the numbered + structural (Part/Division/Schedule/APP) markers and DROPS the keyword forms.
_NUMBERED_RE = re.compile(
    r"(?im)^[ \t]*("
    r"(?:australian\s+privacy\s+principle|app)\s*\d+[A-Za-z]?"
    r"|(?:schedule|sch\.?)\s+(?!(?<=\n)\d+[A-Za-z]{0,2}\.[ \t]*\S)\d+[A-Za-z]{0,2}"
    r"|(?:part|division)\s+\d+[A-Za-z]{0,2}(?=\s|$)"
    r"|(?:principle)\s+\d+[A-Za-z]?"
    r"|\d{1,4}[A-Za-z]{0,2}\.\s*[‐-―]?\s*\(\d+[A-Za-z]?\)"       # "11.—(1)" / "20. (1)"
    r"|\d+[A-Za-z]{0,2}\.\s+(?=[A-Z])"                           # "26. Foo" bare numbered clause
    r")")

# "Accounting Standards Committee under ⏎ Part 3 of the Accounting Standards Act 2007": a wrapped
# cross-reference opens its line with the same words as a heading. In the 2026-12-23 Singapore run it
# cut sections short in 10 of 29 Acts (62 false units); Companies Act s 4 kept 964 characters of its
# definitions and the rest was "Part 3" and "Division 2". What follows the number tells: a heading
# has nothing there, or a dash and its title. Singapore sets a Part heading in capitals and a
# Division heading with a dash, so there a sentence-case one that continues an open line is cited too.
_UNIT_WORD_RE = re.compile(r"(?i)(?:part|division|sch(?:edule)?\b\.?)")


def _is_cited_unit(text: str, m: re.Match, economy) -> bool:
    """A Part, Division or Schedule that a sentence refers to, not one that starts here."""
    label = m.group(1)
    if not _UNIT_WORD_RE.match(label):
        return False
    eol = text.find("\n", m.end())
    rest = text[m.end():eol if eol >= 0 else len(text)].strip()
    if rest[:1].islower() or rest[:1] in tuple(",;.)"):
        return True
    if economy != Economy.SG or label[:4].isupper() or rest[:1] in tuple("—–-‑"):
        return False
    above = PAGE_MARK_RE.sub("", text[max(0, m.start() - 300):m.start()]).rstrip()
    return bool(above) and above[-1] not in ".;:])”—" and not above.rsplit("\n", 1)[-1].isupper()


# A reprint outside the official gazette may head every section "Section 129. Transfer of personal data
# to places outside Malaysia" (a Malaysian university's copy of the Personal Data Protection Act: 146
# sections came out as 11 blocks). Taken only as one long rising run that outnumbers the margin form,
# so a wrapped "Section 5. The …" in an Act drafted the usual way still cuts nothing.
_WORDED_HEADING_RE = re.compile(r"(?m)^[ \t]*(Section[ \t]+(\d{1,3})[A-Z]{0,2})\.[ \t]+(?=[A-Z][^\n]{2,120}$)")
_WORDED_MIN = 10


def _worded_sections(text: str, numbered: int) -> list[tuple]:
    found = list(_WORDED_HEADING_RE.finditer(text))
    if len(found) < _WORDED_MIN or len(found) <= 2 * numbered:
        return []
    run, last = [], 0
    for m in found:
        n = int(m.group(2))
        if last <= n <= last + 5:
            run.append((m.start(), m.end(), m.group(1), False))
            last = n
    return run if len(run) >= max(_WORDED_MIN, 0.9 * len(found)) else []


# India prints an amended instrument with the amendment's footnote mark and bracket on the face of the
# text: "43[32. Doing of act …", "9. 33[***] The certificate …", "26. 77[(1) The governing board …".
# Sixteen rules and regulations of the 2026-12-24 run lost those regulations into the one before.
# The mark stays in the snippet (it is on the page) and out of the label.
_NOTE_IN = r"(?:\d{0,3}\[[ \t]*)"
_NUMBERED_RE_IN = re.compile(
    rf"(?im)^[ \t]*{_NOTE_IN}*("
    r"(?:schedule|sch\.?)[ \t]+\d+[A-Za-z]{0,2}"
    r"|(?:part|division)[ \t]+\d+[A-Za-z]{0,2}(?=\s|$)"
    r"|(?:principle)[ \t]+\d+[A-Za-z]?"
    rf"|\d{{1,4}}[A-Za-z]{{0,2}}\.(?=\s*(?:[‐-―]?\s*\(\d+[A-Za-z]?\)|{_NOTE_IN}+[A-Z(*]))"
    r"|\d+[A-Za-z]{0,2}\.(?=\s+[A-Z])"
    r")")

# A guideline heading: "N Title" on its own line (no dot after the number, no sentence end),
# CONFIRMED by the next line opening paragraph "N.1" — the pair, not the heading alone, is the
# signal, because a bare "3 months" can start a wrapped line anywhere. A page sentinel may sit
# between the two. Reached only when the statute patterns found fewer than three boundaries.
_GUIDE_HEADING_RE = re.compile(
    r"(?m)^[ \t]*(\d{1,2})[ \t]+[A-Z][^\n]{2,100}$"
    r"(?=\n(?:[ \t]*\x0c\d+\x0c[ \t]*\n)?[ \t]*\1\.1(?!\d))")

MAX_SNIPPET = 20000  # the template asks for the FULL, exact provision text — quote the
                     # whole section; only a pathological multi-page section is capped here.

#: Size of one passage when a long document has no article marker to split on. Big enough to
#: hold a whole clause in context, small enough for the grader to read closely.
PASSAGE_CHARS = 4000
_PASSAGE_BREAKS = (r"\n\s*\n", r"\n", r"(?<=[.;:。；！？])\s", r"\s")


def _passages(body: str, size: int = PASSAGE_CHARS) -> list[tuple[int, int]]:
    """Spans of about `size` characters, each ending at the strongest break available.

    Preference runs paragraph > line > sentence > any whitespace, searched in the back half of
    each window so a passage is never cut short to a sliver. Text with no whitespace at all
    (possible in Chinese) is cut at `size` exactly.
    """
    spans, a, n = [], 0, len(body)
    while a < n:
        b = min(a + size, n)
        if b < n:
            window = body[a + size // 2:b]
            cut = None
            for rx in _PASSAGE_BREAKS:
                hits = [m.end() for m in re.finditer(rx, window)]
                if hits:
                    cut = a + size // 2 + hits[-1]
                    break
            b = cut or b
        spans.append((a, b))
        a = b
    return spans


# ── SG SSO page chrome ───────────────────────────────────────────────────────
# Consolidated SSO PDFs print running headers/footers BETWEEN provisions that are NOT part of
# the law text: the consolidation stamp and the statute number (± page number). Left in, they pollute every verbatim snippet
# ("S 63/2021\n(4) This Part…") and split sections at the wrong place. Worse, these footers are
# BOLD, so ocr.py marks them with HEADING_MARK — and the page numbers in "1 S 63/2021" then
# masquerade as font-marked section headings (labels 1,3,5,…), forcing the marked path so the
# REAL sections are never found. So the leading mark is consumed here too, clearing the page
# furniture AND its spurious marks; the doc then falls back to the regex path correctly.
_M = r"[ \t]*\x1e?[ \t]*"                                                   # optional leading heading-mark
_SG_CHROME = [
    re.compile(rf"(?im)^{_M}Informal Consolidation\b.*$"),
    re.compile(rf"(?im)^{_M}S\s*\d+/\d+(?:\s+\d+)?[ \t]*$"),                # "S 63/2021" / "S 63/2021 14"
    re.compile(rf"(?im)^{_M}\d+\s+S\s*\d+/\d+[ \t]*$"),                     # "14 S 63/2021"
]
# The amendment notes SSO prints on the face of a section ("[40/2020]", "[S 734/2021 wef …]") are
# NOT in this list any more (2026-12-22). They stand inside the section, not at the page edge, and
# removing them cut the quote in pieces: 1,497 of 4,686 provisions of the 2026-09-30 Singapore run
# could not be found in the document they quote. Only the stray bold mark before one is dropped,
# with every other mark, in `_prepare`.

# SSO subsidiary-legislation "Published" snapshot pages (…/SL-Supp/S519-2018/Published) render
# a print-selection checkbox tree before the real text: "Select the provisions you wish to
# print…", Select All/Clear All/Print buttons, then a Table of Contents whose entries are bare
# section TITLES with no body ("Part 2 PROVIDING INFORMATION TO COMMISSIONER", "3 Information
# to ascertain…"). The Part/Division-style entries pass the structural boundary regex with
# nothing but a title as their "body" — one bogus provision per Part/Division, its "verbatim
# snippet" just the next few TOC labels or trailing page chrome. Drop the whole preamble up to
# the citation line ("No. S 519…") that starts the REAL instrument text — the same anchor SG
# law-name recovery already relies on for these documents (see _BOILERPLATE_RE below).
_SSO_PRINT_WIDGET_RE = re.compile(r"Select the provisions you wish to print", re.I)
_SSO_CITATION_NO_RE = re.compile(r"(?m)^No\.\s*S\s*\d+", re.I)


def _strip_sso_print_tree(text: str) -> str:
    widget = _SSO_PRINT_WIDGET_RE.search(text)
    if not widget:
        return text
    real_start = _SSO_CITATION_NO_RE.search(text, widget.end())
    if not real_start:
        return text
    return text[:widget.start()] + "\n" + text[real_start.start():]


def _strip_page_chrome(text: str, economy) -> str:
    if economy != Economy.SG:                      # the patterns are SSO-specific
        return text
    text = _strip_sso_print_tree(text)              # print-selection checkbox TOC, if present
    for rx in _SG_CHROME:
        text = rx.sub("", text)
    return text


# SG SSO *Act* (vs subsidiary-legislation) PDFs print a footer where the short title WRAPS across
# the page bottom with a page number + revised-edition tag — pdfplumber renders it as e.g.
#   Personal Data Protection
#   33 Act 2012 2020 Ed.
# Anchor on the edition tag ("… 2020 Ed.") and drop that line + the title-fragment line above it.
_SG_EDITION_RE = re.compile(r"\b(?:19|20)\d{2}\s+Ed\.\s*$")


def _strip_sg_act_footer(text: str, law_name: str) -> str:
    title_words = set(re.findall(r"[a-z]+", (law_name or "").lower()))
    lines = text.split("\n")
    drop: set[int] = set()
    for i, ln in enumerate(lines):
        if not _SG_EDITION_RE.search(ln):
            continue
        drop.add(i)                                # the "… 2020 Ed." footer line
        j = i - 1
        while j >= 0 and not lines[j].strip():
            j -= 1
        if j >= 0 and title_words:                 # the wrapped title fragment directly above
            w = set(re.findall(r"[a-z]+", lines[j].lower()))
            if w and w <= title_words and not re.search(r"[.;:]$", lines[j].strip()):
                drop.add(j)
    if not drop:
        return text
    return "\n".join(l for k, l in enumerate(lines) if k not in drop)


# ── "Arrangement of Sections/Provisions" table of contents ───────────────────
# Statute PDFs open with a TOC whose entries ("199. Accounting records…", "11. Legally
# enforceable obligations") have no dotted leaders, so the bare-number rule would turn each
# into a bogus provision. The real body begins at the FIRST of: the enacting formula, a
# section opening with a subsection ("N.—(1)" / "N. (1)"), or a font-marked heading.
_SECTION_BODY_RE = re.compile(r"(?m)^\s*\d{1,4}[A-Za-z]{0,2}\.\s*[‐-―]?\s*\(\d")
# At the head of its line, naming what is arranged. Matched as "arrangement of" anywhere, it also
# hit "a financial hardship arrangement of that kind" (AU Privacy Act s 6QA) and "agreement or
# arrangement of a kind referred to" (AU AML/CTF Act s 37B), and everything from there to the next
# heading was deleted. Any case: Malaysia's small-caps text layer reads "aRRanGement of seCtions".
_ARRANGEMENT_HDR_RE = re.compile(
    rf"(?im)^[ \t{HEADING_MARK}]*(?:SUSUNAN[ \t]+(?:SEKSYEN|PERATURAN|PERENGGAN)|"   # Malay Acts
    r"ARRANGEMENT[ \t]+OF[ \t]+(?:SECTIONS?|PROVISIONS?|CLAUSES?|ARTICLES?|"
    r"REGULATIONS?|RULES?|PARAGRAPHS?|BY-?LAWS?|PARTS?|CHAPTERS?|ORDERS?))\b")
_SECTION_ONE_RE = re.compile(r"(?m)^[ \t]*(1)\.[ \t]+(?=\S)")
_NAMES_ITSELF_RE = re.compile(r"\b(?:This|These)\s+[^.;]{0,60}?(?:\bis\s+the\b|\bare\s+the\b|"
                              r"\bmay\s+be\s+(?:cited|called)\b)")
_ENACTING_RE = re.compile(r"\b(?:DIPERBUAT oleh|ENACTED by|Be it enacted|enacts as follows|hereby enact)", re.I)


def _strip_arrangement_toc(text: str) -> str:
    hdr = _ARRANGEMENT_HDR_RE.search(text)
    if not hdr:
        return text
    cands = []
    enact = _ENACTING_RE.search(text, hdr.end())
    if enact:
        cands.append(enact.start())
    body = _SECTION_BODY_RE.search(text, hdr.end())
    if body:
        cands.append(body.start())
    mark = text.find(HEADING_MARK, hdr.end())
    if mark >= 0:
        cands.append(mark)
    if not cands:
        return text
    # A section 1 of one sentence ("1. This Act is the Telecommunications Act 1999.") carries no
    # "(1)", and neither may section 2: the cut then ran on to the first section that does and took
    # them with the contents. Measured 2026-12-25 on Singapore: 24 of 29 Acts lost section 1 and eleven
    # of those more, the Telecommunications Act its whole section of definitions. The contents list
    # has its own "1." first; the second one, naming the instrument, is the law.
    ones = list(_SECTION_ONE_RE.finditer(text, hdr.end(), min(cands)))
    titled = next((m for m in ones[1:] if _NAMES_ITSELF_RE.search(text, m.start(), m.start() + 300)),
                  None)
    start = _heading_start(text, titled.start(1)) if titled else min(cands)
    return text[:hdr.start()] + "\n" + text[start:]


# ── "Table of Contents" with page numbers (guidelines, codes of practice) ───────────────────
# A regulator's guideline or code of practice opens with a table of contents whose entries
# are numbered exactly like the body — "5. Expertise and Qualifications of Data Protection
# Officer 6", "10. RIGHTS OF DATA SUBJECT 53." — so the bare-number rule made each ENTRY a
# provision. Measured on the 2026-09-25 Malaysia run: the DPO guideline's "Section 6" was the
# 67-character TOC line "6. Matters Relating to the Appointment of Data Protection Officer 8",
# and its last entry "16. Record Keeping 19" ran on through the whole body as one
# 20,000-character "Section 16"; the water-sector code's "Section 10" was its TOC sub-list.
# `_strip_arrangement_toc` does not see these: there is no "ARRANGEMENT OF" and no enacting
# formula. What they do have is the page number that ends every entry, and a body that opens
# by repeating the first entry as a heading — which is where the real text starts.
_CONTENTS_HDR_RE = re.compile(
    r"(?im)^[ \t]*(?:table\s+of\s+contents?|contents|isi\s+kandungan|senarai\s+kandungan|"
    r"kandungan)[ \t]*$")
#: An entry: a title with letters, then (optional dot leaders) a page number at line end.
_TOC_ENTRY_RE = re.compile(
    r"^[ \t]*(?P<title>\S.*?[A-Za-z][^\n]*?)[ \t]*(?:[.…·_ ]{2,}[ \t]*|[ \t]+)(?P<page>\d{1,4})\.?[ \t]*$")
#: The first TOC line that must also head the body. Numbered, lettered-part or appendix only:
#: a bare word ("Introduction") repeats in running text too often to anchor on.
_TOC_ANCHORABLE_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3})*\.?|part\s+\w+\b|bahagian\s+\w+\b)",
                                re.I)
_TOC_MIN_ENTRIES = 3                  # fewer than this is a numbered list, not a TOC
_TOC_WINDOW = 250                     # lines after the heading the entries must fall within


def _toc_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _strip_contents_toc(text: str) -> str:
    """Drop a page-numbered table of contents, keeping everything else byte-identical.

    Three conditions, all required, so a statute cannot trip it: (1) a CONTENTS / TABLE OF
    CONTENTS / ISI KANDUNGAN heading on a line of its own, in the first half of the text;
    (2) at least three entry lines ending in a page number before the body starts; (3) the
    first NUMBERED/PART entry reappears within 250 lines as a line WITHOUT a page number —
    the body's real heading. The cut runs from the heading to that reappearance; anything
    ambiguous (a numbered line ahead of the first page-numbered one) leaves the text alone.
    Page sentinels inside the cut are kept so every later page citation still counts from the
    document's real first page.
    """
    hdr = _CONTENTS_HDR_RE.search(text)
    if not hdr or hdr.start() > len(text) // 2:
        return text
    lines = text[hdr.end():].split("\n")
    offs, pos = [], hdr.end()
    for ln in lines:
        offs.append(pos)
        pos += len(ln) + 1
    entries = 0
    want = None                       # the first numbered/PART entry, normalised
    body = None
    for i, ln in enumerate(lines[:_TOC_WINDOW]):
        clean = PAGE_MARK_RE.sub("", ln.replace(HEADING_MARK, "")).strip()
        if not clean:
            continue
        m = _TOC_ENTRY_RE.match(clean)
        is_entry = bool(m and len(clean) <= 150
                        and not re.search(r"[;:,]\s*\d{1,4}\.?$", clean))
        if want is None:
            if is_entry and _TOC_ANCHORABLE_RE.match(m.group("title")):
                want = _toc_norm(m.group("title"))
                entries += 1
            elif _TOC_ANCHORABLE_RE.match(clean) and not is_entry:
                # A numbered line before the first page-numbered one: an entry whose page
                # number wrapped onto the next line. Anchoring on the entry AFTER it would cut
                # the body's first section away with the TOC, so leave the text alone.
                return text
            elif is_entry:
                entries += 1
            continue
        if is_entry:
            entries += 1
            continue
        # The body opens by repeating the first entry as a heading, without its page number.
        # A prefix match, because the heading may carry a gloss the entry dropped
        # ('1. PURPOSE AND SCOPE OF THIS CODE OF PRACTICE ("Code")').
        if _toc_norm(clean).startswith(want):
            body = i
            break
    if body is None or entries < _TOC_MIN_ENTRIES:
        return text
    # A handbook's module heading stands above the first entry's heading; it is the body's.
    for i in range(body - 1, max(-1, body - 8), -1):
        if re.match(r"[ \t]*MODULE[ \t]+NO\.?[ \t]*\d", lines[i]) and not _TOC_ENTRY_RE.match(lines[i]):
            body = i
            break
    cut_start, cut_end = hdr.start(), offs[body]
    kept_marks = "".join(m.group(0) for m in PAGE_MARK_RE.finditer(text, cut_start, cut_end))
    return text[:cut_start] + kept_marks + "\n" + text[cut_end:]


# A marginal section heading (SG sentence-case "Legally enforceable obligations") sits on the
# line directly above the numbered body "11.—(1)". It belongs to THIS section, so the snippet
# should begin there — not leak into the previous section's tail (and the previous section
# should END before it).
def _is_marginal_heading(line: str) -> bool:
    line = line.strip()
    if not (3 <= len(line) <= 80):
        return False
    if line[-1] in ".;:,":                         # a sentence/clause end is body, not a heading
        return False
    if re.match(r"^[\d(\[]", line):                # numbered / subsection / annotation line
        return False
    return bool(line[0].isupper() and re.search(r"[A-Za-z]", line))


def _heading_start(text: str, marker_start: int) -> int:
    """Start of the marginal heading line directly above a numbered marker, else the marker's
    own line start (so the 'N.—(1)' marker is kept in the body either way)."""
    ls = text.rfind("\n", 0, marker_start) + 1
    prev_end = ls - 1
    if prev_end <= 0:
        return ls
    prev_start = text.rfind("\n", 0, prev_end) + 1
    if _is_marginal_heading(text[prev_start:prev_end]):
        return prev_start
    return ls


# A plausible law-title line: a law-type keyword, short, not a sentence. Used to recover
# the real name when the discovery title is a generic portal label (MY's portal-wide
# "Malaysia Federal Legislation" <title>, or a "[PDF] … - lom.agc.gov.my" search title).
_LAW_TYPE_RE = re.compile(
    r"\b(act|akta|ordinance|enactment|regulations?|rules|by[- ]?laws?|code|decree|order|"
    r"guidelines?)\b",
    re.I)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

# MY's PDP Department issues subsidiary "Guidelines" (not gazetted Acts/Regulations) whose
# cover page states "<SUBJECT> GUIDELINES NO.: <N>/<YYYY>" on one line and the guideline's
# actual TOPIC on the line(s) immediately below (e.g. "CROSS BORDER PERSONAL DATA TRANSFER").
# Recover the topic as the operative name and keep the reference number attached in a sane
# grammatical position — never stranded alone at the front, which is what a mangled search-
# engine title otherwise does (e.g. a bare "3/2025 CROSS BORDER PERSONAL DATA TRANSFER").
_GUIDELINE_HEADER_RE = re.compile(r"^(.+?)\s+GUIDELINES?\s+NO\.?:?\s*([A-Za-z0-9/.\-]+)\s*$", re.I)
_GUIDELINE_META_RE = re.compile(r"^(?:version\b|date of issuance\b)", re.I)


def _recover_guideline_name(lines: list[str]) -> str | None:
    for i, l in enumerate(lines):
        m = _GUIDELINE_HEADER_RE.match(l)
        if not m:
            continue
        prefix, num = m.group(1).strip(), m.group(2).strip()
        topic = []
        for n in lines[i + 1:i + 6]:
            if not n:                                    # PDF cover pages space the topic out
                continue                                  # with a blank line — skip, don't stop
            if _GUIDELINE_META_RE.match(n) or _CITATION_RE.match(n) or _BOILERPLATE_RE.match(n):
                break
            if _is_title_line(n):
                topic.append(n)
            else:
                break
        if topic:
            return re.sub(r"\s+", " ", f"{prefix} Guidelines No. {num} — {' '.join(topic)}").strip()
    return None

# Gazette/statute headers list the instrument's title as the UPPERCASE block immediately
# before an "ARRANGEMENT OF SECTIONS/REGULATIONS" table of contents. The parent Act and a
# "(Act 26 of 2012)" citation appear separately, so the citation acts as a separator that
# isolates a subsidiary instrument's own name from its parent Act's.
_ANCHOR_RE = re.compile(r"^\s*ARRANGEMENT OF\b", re.I)
# A statute CITATION in parens — "(Act 26 of 2012)", "(Cap. 50)", "(No. S 64)". Must contain a
# digit or "Cap"; a parenthetical that is part of the TITLE ("(Notification of Data Breaches)")
# has neither, so it is NOT treated as a citation and stays part of the recovered name.
_CITATION_RE = re.compile(r"^\([^)]*(?:\d|\bcap\b)[^)]*\)\.?$", re.I)
# A line opening with a structural-division word + number ("Part 1 AMENDMENTS TO ACTIVE
# MOBILITY ACT 2017", "Division 3", "Schedule 2") is a heading INSIDE a document, never the
# document's own name — so it must not be recovered as the law name even though it carries a
# law-type word ("ACT") and a year. (Real instrument names don't begin "Part 1 …".)
_STRUCT_TITLE_RE = re.compile(r"^(?:part|division|schedule|chapter)\s+[\dIVXLC]+\b", re.I)
_BOILERPLATE_RE = re.compile(
    r"^(no\.|first published|informal consolidation|reprint|revised edition|"
    r".*gazette|s\s*\d+\s*/|cap\.?\s|chapter\b|p\.?u\.?|\d)", re.I)


_TITLE_CONNECTORS = {"and", "the", "for", "of", "to", "by", "in", "on", "under", "with", "a", "an"}


def _is_title_line(line: str) -> bool:
    """A heading line: ALL-CAPS, or Title Case (most significant words Capitalised). Accepts
    both because SSO consolidated PDFs print the instrument name in Title Case ("Cybersecurity
    Act 2018") while as-made gazettes print it ALL-CAPS — and rejects running prose.

    A clause/sentence colon or semicolon (e.g. the enactment formula "…assented to by the
    President on 2 March 2018:") is never part of a law title, so it disqualifies the line."""
    if re.search(r"[:;]", line):
        return False
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'.-]*", line) if len(w) >= 2]
    if not words:
        return False
    capish = sum(1 for w in words if w[0].isupper() or w.lower() in _TITLE_CONNECTORS)
    return capish / len(words) >= 0.8


def _recover_law_name(text: str) -> str | None:
    """Best-effort law name from a document's header region.

    Primary: the UPPERCASE title block directly above an "ARRANGEMENT OF …" table of
    contents — joined across wrapped lines (e.g. "PERSONAL DATA PROTECTION" + "REGULATIONS
    2021"), stopping at the citation/boilerplate that separates it from the parent Act.
    Fallback (no such anchor): the best title-like line carrying a law-type word + year.
    Returns None when nothing convincing is found so the caller keeps the discovery title."""
    lines = [ln.strip() for ln in text[:8000].splitlines()[:80]]

    # Subsidiary "Guidelines" cover page (MY PDP Department) — checked first: it has neither
    # an "ARRANGEMENT OF" anchor nor an "Act NNNN" header, and its own pattern is unambiguous.
    guideline = _recover_guideline_name(lines)
    if guideline:
        return guideline

    anchor = next((i for i, l in enumerate(lines) if _ANCHOR_RE.match(l)), None)
    if anchor is not None:
        # Find the instrument-name line directly above the anchor, skipping the blank /
        # citation / boilerplate lines ("(No. 9 of 2018)", "2020 Ed.", "Informal
        # Consolidation") that sit between the name and the table of contents.
        j = anchor - 1
        while j >= 0:
            l = lines[j]
            if not l or _CITATION_RE.match(l) or _BOILERPLATE_RE.match(l):
                j -= 1
                continue
            break
        if j >= 0 and _is_title_line(lines[j]) and not _STRUCT_TITLE_RE.match(lines[j]):
            block = [lines[j]]
            # The name may wrap: a line that STARTS with a bare instrument-type word
            # ("REGULATIONS 2021") needs its subject prefix ("PERSONAL DATA PROTECTION")
            # from the line above. A line that starts with a subject ("Cybersecurity Act
            # 2018", "PERSONAL DATA PROTECTION ACT 2010") is already complete — don't reach
            # up into the jurisdiction/number header ("LAWS OF MALAYSIA", "Act 709").
            k = j - 1
            while k >= 0:
                # Keep reaching up while the assembled name is still INCOMPLETE:
                #   • it opens on a bare instrument-type word ("REGULATIONS 2021") and needs
                #     its subject ("PERSONAL DATA PROTECTION");
                #   • it opens on a parenthetical qualifier ("(CONFISCATION OF BENEFITS)");
                #   • it carries an UNMATCHED closing paren — the opening "(" wrapped to a line
                #     above;
                #   • it opens on a conjunction. No statute is named "And Other Serious
                #     Crimes …"; that is the middle of a title, not the start of one.
                #
                # Tested on the ASSEMBLED head, not on `block[0]`. A three-line title defeats
                # the per-line test: ACCOUNTANTS (PREVENTION OF MONEY LAUNDERING, / TERRORISM
                # FINANCING AND PROLIFERATION / FINANCING) RULES 2023 stops after two lines
                # because the middle line has no bracket of its own — while the name so far
                # still has one open. The Law Name column then read "TERRORISM FINANCING AND
                # PROLIFERATION FINANCING) RULES 2023", which begins mid-word and closes a
                # bracket it never opened.
                head = " ".join(block)
                if not (re.match(r"^(regulations?|rules|order|by[- ]?laws?|act|akta|code)\b",
                                 head, re.I)
                        or re.match(r"^(and|or)\b", head, re.I)
                        or head.startswith("(")
                        or head.count(")") > head.count("(")):
                    break
                prev = lines[k]
                if prev and not _CITATION_RE.match(prev) and not _BOILERPLATE_RE.match(prev) \
                        and _is_title_line(prev):
                    block.insert(0, prev)
                    k -= 1
                else:
                    break
            name = re.sub(r"\s+", " ", " ".join(block)).strip()
            if _LAW_TYPE_RE.search(name):
                return name

    # Short amendment acts (MY) have no "ARRANGEMENT OF" — the name is the title block
    # directly BELOW a "LAWS OF MALAYSIA / Act A1727" header (the act-number line, NOT a
    # year line like "ACT 2024"). Collect the wrapped name lines after it.
    for i, l in enumerate(lines):
        m = re.match(r"^(?:act|akta)\s+([A-Za-z]?\d+[A-Za-z]?)$", l, re.I)
        if not m or _YEAR_RE.fullmatch(m.group(1)):
            continue
        block = []
        for n in lines[i + 1:i + 5]:
            if not n or _CITATION_RE.match(n) or _BOILERPLATE_RE.match(n) or _ANCHOR_RE.match(n):
                break
            if _is_title_line(n):
                block.append(n)
            else:
                break
        name = re.sub(r"\s+", " ", " ".join(block)).strip()
        if _LAW_TYPE_RE.search(name):
            return name

    # Fallback: score individual title-like lines (skip bare citations).
    best, best_score = None, 0.0
    for raw in lines[:60]:
        line = raw.strip()
        if not (6 <= len(line) <= 90) or not _LAW_TYPE_RE.search(line):
            continue
        if _CITATION_RE.match(line) or _STRUCT_TITLE_RE.match(line):
            continue
        letters = [c for c in line if c.isalpha()]
        if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.3:
            continue
        words = [w for w in re.findall(r"[A-Za-z]+", line) if len(w) >= 2]
        if len(words) < 2:
            continue
        score = (1.0 if _YEAR_RE.search(line) else 0.0) + 0.15 * min(len(words), 8)
        if score > best_score:
            best, best_score = line, score
    # Last resort: the instrument's own short-title clause, wherever it sits in the document.
    # Everything above reads the HEADER region, and a Gazette of India notification defeats
    # that completely — pages 1-23 are the Hindi text, so the English name first appears on
    # page 23 and the Law Name column came out as the PDF's filename, a 32-character hash.
    return best or _recover_short_title(text)


#: "These rules may be called the Digital Personal Data Protection Rules, 2025."
#: "This Act may be cited as the Personal Data Protection Act 2010."
#: Every instrument in the Commonwealth drafting tradition names ITSELF in section 1, which
#: makes this the most reliable name in the document and the only one that survives a cover
#: page in another language. Kept as a fallback rather than the primary rule because the
#: header-region paths above are already measured against SG/MY/AU, and this must not move a
#: name those runs already get right.
#: The capture ENDS AT THE YEAR, non-greedily, because a short title always does. That is what
#: bounds the name — the clause runs on ("… Rules, 2021 and shall come into force at once") and
#: an earlier attempt cut it at " and ", which fired inside the title's own parenthetical and
#: reduced "The Information Technology (Intermediary Guidelines and Digital Media Ethics Code)
#: Rules, 2021" to "Information Technology (Intermediary Guidelines". That has no year, so it
#: was rejected, and India's IT Rules 2021 kept the PDF's filename — a 32-character hash — as
#: its Law Name.
_SHORT_TITLE_RE = re.compile(
    r"\bmay\s+be\s+(?:called|cited\s+as|known\s+as)\s+(?:the\s+)?"
    r"([^.;]{6,120}?\b(?:19|20)\d{2})",
    re.IGNORECASE)


def _recover_short_title(text: str) -> str | None:
    """The name the instrument gives itself in its short-title clause, or None.

    Scans well past the header region — that is the whole point — but accepts only a capture
    that looks like an instrument name (`_LAW_TYPE_RE`), so prose such as "may be called upon
    to produce records" cannot become a law name.

    Whitespace is normalised FIRST because the clause wraps: the DPDP Rules gazette breaks the
    name across a line ("… may be called the Digital Personal Data Protection" / "Rules,
    2025"), and a newline-bounded match reads the half without the year and rejects it — which
    is a silent None, not an error.
    """
    flat = re.sub(r"\s+", " ", text or "")
    for m in _SHORT_TITLE_RE.finditer(flat):
        name = re.sub(r"\s+", " ", m.group(1)).strip().strip(",")
        if 6 <= len(name) <= 120 and _LAW_TYPE_RE.search(name):
            return name
    return None


#: A title a search engine cut short. Both the ASCII and the typographic ellipsis, with or
#: without the space some engines insert before it.
_TRUNCATED_TITLE = re.compile(r"(?:\.{3}|\u2026)\s*$")


#: Trailing site branding a CMS appends to every <title>: "…_中央网络安全和信息化委员会办公室",
#: "… - Singapore Statutes Online". Removed from a RECOVERED name only — a name the portal
#: gave us directly is left exactly as the portal wrote it.
_TITLE_SUFFIX = re.compile(r"\s*[_|｜]\s*[^_|｜]{4,60}$|\s+[-–—]\s+[^-–—]{4,60}$")


def _recover_truncated(title: str, text: str) -> str | None:
    """The full form of a title a search engine cut off, taken from the document itself.

    Deliberately narrow: it accepts only a line that begins with the surviving prefix and runs
    longer. Nothing else in the document can satisfy that, so unlike a "find the best-looking
    heading" rule it cannot substitute an unrelated line for the law's name.
    """
    prefix = _TRUNCATED_TITLE.sub("", title).strip()
    if len(prefix) < 8:
        return None                       # too little left to identify anything with
    # Compared with whitespace removed. A search engine renders the title through its own
    # typography, so it prints "…六个月《" where the page has "…六个月 《" — one space, and a
    # literal startswith() then rejects the very line it was looking for.
    flat = re.sub(r"\s+", "", prefix)
    for line in (text or "")[:6000].splitlines()[:60]:
        line = line.strip()
        if len(line) > len(prefix) and re.sub(r"\s+", "", line).startswith(flat):
            return _TITLE_SUFFIX.sub("", line).strip() or None
    return None


_HAN_OR_FULLWIDTH = r"[　-〿㐀-䶿一-鿿＀-￯]"
_SPACE_BETWEEN_HAN = re.compile(rf"(?<={_HAN_OR_FULLWIDTH})\s+(?={_HAN_OR_FULLWIDTH})")
_INVISIBLE = re.compile("[​‌‍⁠﻿]")


def _tidy_law_name(name: str) -> str:
    """The Law Name column is the instrument's own title. cac.gov.cn titles arrive with display
    spacing ("中华人民共和国 个人信息保护法") and zero-width spaces ("​中华人民共和国网络安全法"),
    neither of which is in the title — and both defeat matching the name against the panel's
    key: the 2026-09-26 CN run scored 3/9 answer-key indicators with PIPL present in the CSV."""
    name = _INVISIBLE.sub("", name or "")
    return _SPACE_BETWEEN_HAN.sub("", name).strip()


#: Words every data-protection instrument's cover carries; none tells one from another.
_COMMON_COVER_WORDS = frozenset("the a of on for and in to personal data protection privacy code codes "
                                "practice practices act law rules regulations guideline guidelines "
                                "standard standards general".split())


def _names_no_instrument(name: str) -> bool:
    """A piece of a cover page: "CODE OF PRACTICE", "PROTECTION CODE". Until 2026-12-25 it replaced
    the portal's own title ("Personal Data Protection Practices For The Malaysian Aviation
    Sector"), and four different codes stood in the Law Name column under one name."""
    return not (set(re.findall(r"\w+", name.lower())) - _COMMON_COVER_WORDS)


def _law_name(doc: DiscoveredDoc, raw_text: str = "") -> str:
    """Law name for a provision. Prefer the discovery title, but recover the name from the
    document's own header when the title is a generic portal label (MY's "Malaysia Federal
    Legislation", a UUID) OR a section heading with no law-type word ("Transfer of Personal
    Data Outside Singapore" — an SSO sub-provision title, not the regulation's name)."""
    # A portal that states the statute name separately is more reliable than any heuristic
    # over a title, so it wins outright. See DiscoveredDoc.law_name for when to set it.
    if getattr(doc, "law_name", None):
        return doc.law_name.strip()
    from .discovery import _clean_title, _is_generic_title
    title = doc.title.strip()
    cleaned = _clean_title(title)
    if _TRUNCATED_TITLE.search(title):
        # A web-search result title, cut off by the engine. The document's own header has the
        # whole name, and the part that gets cut is the END — which is exactly where a
        # jurisdiction puts the words that decide whether the instrument counts:
        # （征求意见稿） (consultation draft), (Amendment), Repeal Act.
        recovered = _recover_truncated(title, raw_text) or _recover_law_name(raw_text)
        # NO length comparison here, unlike the generic-title branch below. The ellipsis is
        # proof that the title is incomplete, so a name read from the document's own header
        # beats it whatever the two lengths are — and the lengths mislead: the search engine
        # renders "Personal Data Protection Regulations 2021 - Singapore ..." at 57 characters
        # while the correct name is 41, so `>` kept the stump AND its site branding in the Law
        # Name column of the submission.
        if recovered:
            return recovered
    if _is_generic_title(title) or not _LAW_TYPE_RE.search(cleaned):
        recovered = _recover_law_name(raw_text)
        if recovered and (_is_generic_title(title) or not _names_no_instrument(recovered)):
            return recovered
    # never let a titleless blob (a year range "2010-2011", a bare number) stand as a law name
    if len(re.findall(r"[A-Za-z]", cleaned)) < 4:
        return _recover_law_name(raw_text) or cleaned or title
    return cleaned or title


def _location_ref(ocr: OCRMetrics, start: int, total_len: int, label: str,
                  text: str | None = None) -> str:
    """Template 'Location Reference': PDF → page number; HTML/text → URL anchor/path.

    The page is COUNTED, not estimated. `ocr._join_pages` marks every page boundary with
    PAGE_MARK, so the page holding an offset is just the number of marks before it. The old
    formula interpolated (offset/total × pages), which assumes uniform characters per page —
    false for any statute with schedules or tables. An audit that re-read each cited page with
    a second extractor found the interpolated citation wrong roughly half the time even though
    the snippet text was exactly verbatim (see backend/eval/extraction_audit.py, check D).
    Interpolation remains only as the fallback for text with no marks (e.g. an OCR engine that
    returns one undivided block)."""
    if ocr.pages:
        if text is not None and PAGE_MARK in text:
            last = None
            for m in PAGE_MARK_RE.finditer(text, 0, max(start, 1)):
                last = m
            if last is not None:
                return f"p. {min(ocr.pages, int(last.group(1)))}"
        page = min(ocr.pages, max(1, int(start / max(total_len, 1) * ocr.pages) + 1))
        return f"p. {page}"
    # HTML/text → an anchor-style ref (e.g. "Section 26D" -> "#sec26D")
    num = re.search(r"\d+[A-Za-z]?", label)
    prefix = re.sub(r"[^a-z]", "", label.split()[0].lower())[:4] if label.split() else "s"
    return f"#{prefix}{num.group(0)}" if num else label


def _once_cn(text: str) -> str:
    """`text` with one of its two copies left out, when the page prints it twice.

    The State Council library's page holds its document a second time for the printer, and an
    instrument without 条 reached the grader with every sentence in it twice (all 77 of those
    read with points 一、二、三、 on 2026-12-27). Two copies stand one after the other and hold
    most of the page between them; a form or a formula used again is far below that. Compared
    without white space, since the copies break their lines in different places."""
    at = [i for i, ch in enumerate(text) if not ch.isspace()]
    flat = "".join(text[i] for i in at)
    n = len(flat)
    for start in range(0, n // 2, max(n // 40, 50)):
        again = flat.find(flat[start:start + 40], start + 40)
        if again < 0 or len(flat[start:start + 40]) < 40:
            continue
        a, b = start, again
        while a > 0 and flat[a - 1] == flat[b - 1]:
            a, b = a - 1, b - 1
        size = 0
        while b + size < n and size < b - a and flat[a + size] == flat[b + size]:
            size += 1
        if size >= 200 and size * 2 >= n * 0.6:
            return text[:at[b]].rstrip() + "\n" + text[at[b + size - 1] + 1:].lstrip()
    return text


def _second_instrument_cut_cn(text: str) -> int | None:
    """Where a SECOND instrument starts on the same page, or None.

    The State Council Gazette prints one notice that issues two rules on one page: 邮政局关于印发
    《寄递服务用户个人信息安全管理规定》和《邮政行业安全信息报告和处理规定》的通知 carries
    articles 第一条–第四十五条 of the first and then 第一条… of the second (measured 2026-09-29:
    98 "provisions" under the first rule's name, 53 of them the second rule's). Every one of
    those was a false citation. A Chinese instrument numbers its articles once, so 第一条 coming
    back is the second instrument; the page is cut after the last full sentence before it, so
    the second one's title and chapter heading do not trail the first one's last article.
    """
    seen_other = False
    for m in _ARTICLE_RE_CN.finditer(text):
        label = re.sub(r"[ \t　]+", "", m.group(1))
        if not label.endswith("条"):
            continue
        if label == "第一条" and seen_other:
            stop = text.rfind("。", 0, m.start())
            return stop + 1 if stop > 0 else m.start()
        if label != "第一条":
            seen_other = True
    return None


_POINT_CN = re.compile(r"(?m)^[ \t　]*([一二三四五六七八九十]{1,3})、(?=[^\n]{2})")
_POINT_NUMBERS_CN = {n: i for i, n in enumerate(
    [t + u for t in ("", "十", "二十", "三十") for u in ("", *"一二三四五六七八九")][1:], 1)}


def _points_cn(text: str) -> list[tuple]:
    """The points 一、二、三、 of a notice or a plan that has no 条, each citable as 一、 … .

    Of 250 documents of the State Council library read on 2026-12-27, 207 have no 条 and 74 of
    those number their points this way; each reached the grader as one block cited "(document)".
    Only one unbroken count from 一 with three points or more: where 一、 comes back, an annex or
    a second instrument has its own count, and "二、" alone would not say whose, so the text
    keeps the path it had. The boundary stands before the number, so the quote keeps it."""
    points = [m for m in _POINT_CN.finditer(text) if m.group(1) in _POINT_NUMBERS_CN]
    if len(points) < 3 or [_POINT_NUMBERS_CN[m.group(1)] for m in points] != list(
            range(1, len(points) + 1)):
        return []
    return [(m.start(1), m.start(1), m.group(1) + "、", False) for m in points]


#: An annex heading after the last article: "附件：…", "附件1 …", at a line start or right after
#: a sentence ends. Not "见附件" or "附件所列" inside a sentence.
_ANNEX_CN = re.compile(r"(?:^|(?<=。))[ \t　]*(附件[一二三四五六七八九十0-9]*)(?=[：:\s　]|$)", re.M)


def _annexes_cn(text: str, out: list[tuple]) -> list[tuple]:
    """Annexes (附件) after the last article become their own entries, labelled 附件.

    Otherwise the last article swallows them: 社会保险业务档案管理规定（试行）'s 第十六条 is
    one sentence — 本规定自2009年9月1日起施行 — and was cited with the whole retention-period
    table after it (3,878 characters). The table IS evidence (RDTII 7.3), so it is kept, under
    a label that says what it is."""
    if not out:
        return out
    after = out[-1][1]
    annexes: list[tuple] = []
    for m in _ANNEX_CN.finditer(text, after):
        # "附件：<title>" followed at once by "附件 <title> <body>" is ONE annex, printed as a
        # heading then its first line; a second entry for it would hold only the title.
        if annexes and m.group(1) == annexes[-1][2] and m.start(1) - annexes[-1][0] < 80:
            continue
        annexes.append((m.start(1), m.end(1), m.group(1), False))
    return out + annexes


_YEAR_LABEL_RE = re.compile(r"[ \t]*(?:19|20)\d{2}\b")


def _boundaries(text: str, economy=None, family: str | None = None) -> list[tuple]:
    """Sorted (start, end, raw_label, marked) provision boundaries, chosen PER COUNTRY since
    statutes are not drafted alike: font-marked PDFs (AU) use the markers + structural
    dividers; SG/MY use numbered + structural markers (their 'Section N' keyword forms are
    only cross-references); everything else uses the full SECTION_RE (keyword + numbered)."""
    out: list[tuple] = []
    if economy == Economy.CN:
        # Han-script statutes carry none of the Latin markers, and the font-marked path is
        # meaningless here — 第X条 IS the heading, marked or not.
        # The label is de-spaced so the citation reads 第一条, not the "第 一 条" the PDF layer
        # produced — the snippet keeps the source text untouched, only the label is tidied.
        #
        # 条 ONLY. 章 (chapter) and 节 (section) are structural dividers carrying a title and
        # no rule, and treating them as provisions did two visible kinds of damage: the first
        # eleven "provisions" of the Personal Information Protection Law were its TABLE OF
        # CONTENTS — "第一章　总　则", nine characters, no operative text — and every chapter
        # heading in the body became a second one. They also survived the minimum-length
        # filter below, because that threshold was written for Latin text and twenty
        # characters of Han script is a full sentence.
        out = [(m.start(), m.end(), re.sub(r"[ \t　]+", "", m.group(1)), False)
               for m in _ARTICLE_RE_CN.finditer(text)]
        if len(out) < 2:
            # An instrument with no 条 at all — an administrative notice or a decision, which
            # is numbered 一、二、 or not at all. Falling back to the structural pattern beats
            # returning the whole document as one block.
            out = [(m.start(), m.end(), re.sub(r"[ \t　]+", "", m.group(1)), False)
                   for m in _STRUCT_RE_CN.finditer(text)]
            if len(out) < 2:
                out = _points_cn(text) or out
        else:
            out = _annexes_cn(text, out)
    elif economy == Economy.MN:
        out = [(m.start(), m.end(), m.group(1), False) for m in _STRUCT_RE_MN.finditer(text)]
        if len(out) < 3:
            # No зүйл headings. Two things it can be, and they need different patterns.
            #
            # SUBORDINATE LEGISLATION. Only a Mongolian LAW numbers its articles "N дүгээр
            # зүйл". A журам, дүрэм or заавар — the rules, charters and instructions a ministry
            # makes under one — heads its chapters "Нэг.", "Хоёр." and numbers every clause
            # "1.1.", "2.3.". They are a large part of legalinfo.mn and the panel's own key
            # cites one for Mongolia's 6.3, so treating them as unstructured is not a corner
            # case. Without this each collapsed into a SINGLE provision: a pillar-6 run
            # returned 17 documents and 49 provisions, of which 32 were one Act and the other
            # sixteen documents contributed one apiece.
            #
            # This pattern is only ever reached when the зүйл pattern found nothing, and that
            # guard is load-bearing: inside a LAW, "14.1" is a sub-clause of article 14, and
            # splitting on it would shatter every article into fragments and destroy the
            # surrounding context the grader reads.
            alt = [(m.start(), m.end(), m.group(1), False)
                   for m in _CLAUSE_RE_MN.finditer(text)]
            if len(alt) < 3:
                # An English translation ("Article 1."), or something with no numbering at all.
                alt = [(m.start(), m.end(), m.group(2) or m.group(1), bool(m.group(1)))
                       for m in SECTION_RE.finditer(text)]
            if len(alt) < 3:
                # A RESOLUTION (тогтоол): one level of numbering and nothing else. Tried last
                # because a bare "N." is the weakest structural claim here — see
                # _RESOLUTION_RE_MN — and reached only when both law-shaped patterns and the
                # English one have already found nothing. Admitting these documents at all was
                # a discovery decision (the panel cites resolutions for Mongolia's 6.3); having
                # admitted them, handing the grader the whole file is not an honest reading of
                # a document that numbers its own operative points.
                resol = [(m.start(), m.end(), m.group(1), False)
                         for m in _RESOLUTION_RE_MN.finditer(text)]
                if len(resol) >= _RESOLUTION_MIN:
                    alt = resol
            if len(alt) > len(out):
                out = alt
    elif economy == Economy.LA and len(articles := lao_outline.split(text)) >= 3:
        out = articles
    elif economy in ARTICLE_PATTERNS:
        # Indonesia, Russia, Thailand, Timor-Leste — see ARTICLE_PATTERNS for the evidence
        # behind each pattern. Before this branch existed the four fell through to SECTION_RE,
        # which is English-only, so every one of their documents reached the grader as a single
        # "(document)" block: measured on the seeded corpora, Thailand produced two such blocks
        # from real statute text and Russia one. Nothing raised — the run simply had no
        # article-level citation to make, which is criterion C2b.
        out = [(m.start(), m.end(), m.group(1).strip(), False)
               for m in ARTICLE_PATTERNS[economy].finditer(text)]
        if economy == Economy.ID:
            out = _annexes_id(text, _drop_catchwords_id(_headings_id(text)))
        if economy == Economy.TH:
            # A notification cites the Act it is made under ("อาศัยอำนาจตามความในมาตรา ๖๐"),
            # and a wrapped PDF line can open on that "มาตรา ๖๐" — so its clauses win whenever
            # they form a longer 1, 2, 3 … run than the article markers do.
            clauses = _clauses_th(text)
            if len(clauses) >= 3 and len(clauses) > len(out):
                out = _attachments_th(text, clauses)
            if len(out) < 3 and "\n" not in text.strip()[:4000]:
                items = _in_sequence(_INLINE_ITEM_TH.finditer(text), lambda m: m.group(1))
                if len(items) >= 3:
                    out = [(m.start(), m.start(), f"ข้อ {m.group(1)}", False) for m in items]
            if len(out) < 3 and thai_outline.is_thai(text):
                # Numbered as an outline, or not numbered: then it stays whole or in passages. The
                # English patterns below are not for Thai text — they found "Section 9" in a
                # bibliography and kept 0.1% of a 545,000-character guideline.
                return [(pos, pos, label, False) for pos, label in thai_outline.split(text) or ()]
        if economy == Economy.RU and len(out) < 3:
            pts = _points_ru(text)
            if len(pts) >= 3:
                out = pts
        if len(out) < 3:
            # An English translation of the same instrument. This is not hypothetical: the Lao
            # gazette publishes them, and its documents already split on "Article N" through
            # SECTION_RE. Reached only when the native pattern found nothing, so a native
            # document can never be re-split on an English cross-reference.
            out = [(m.start(), m.end(), m.group(2) or m.group(1), bool(m.group(1)))
                   for m in SECTION_RE.finditer(text)]
    elif economy in (Economy.SG, Economy.MY, Economy.IN):
        # India is here too: the Indian Code prints "3. Definitions.—(1) …", the same numbered
        # margin form as SG/MY, and its statutes are English so nothing else needs to change.
        # SG/MY DON'T font-mark section headings — their numbered "N.—(1)" margin form is the
        # signal. This branch is checked BEFORE the HEADING_MARK one on purpose: a big consolidated
        # PDF (e.g. MY Income Tax Act 1967, 818 pp) can carry a stray bold run that puts a \x1e in
        # the text; letting that force the AU font-marked path below finds only the structural
        # Schedule/Part dividers and loses all 300+ numbered sections (s82 'Duty to keep records'
        # etc.). So SG/MY ALWAYS use the numbered path, ignoring marks.
        annexes = (annex_outline.headings(text, forms_alone=family not in _OUTLINED)
                   if economy == Economy.IN else [])
        if economy == Economy.MY or family in _OUTLINED:
            # A code of practice, a guideline or a standard numbers clauses "3.1.4", not
            # sections. None for everything drafted like an Act — see clause_outline. Malaysia's
            # are recognised from the text alone; in India and Singapore only a document that IS
            # a guideline, direction, code, licence or circular is tried, so no Act's path moves.
            clauses = clause_outline.split(text)
            if clauses and economy != Economy.MY and _missed_the_body(text, clauses):
                clauses = None
            if clauses and economy == Economy.IN:
                clauses = _cover_and_annexes(text, clauses, named=bool(annexes))
            if clauses:
                return annex_outline.merge(text, [(pos, pos, label, False) for pos, label in clauses], annexes)
        if economy != Economy.MY and family in _OUTLINED:
            paragraphs = paragraph_outline.split(text)
            if paragraphs:
                return annex_outline.merge(text, [(pos, pos, label, False) for pos, label in paragraphs],
                                           annexes)
        numbered = _NUMBERED_RE_IN if economy == Economy.IN else _NUMBERED_RE
        out = [(m.start(), m.end(), m.group(1), False) for m in numbered.finditer(text)
               if not _is_cited_unit(text, m, economy)]
        out = _worded_sections(text, len(out)) or out
        if len(out) < 3:
            # A regulator's GUIDELINE numbers its headings without a dot ("4 Conditions for
            # the Appointment of Data Protection Officer") and its paragraphs "4.1", "4.2" —
            # neither is a statute's "4. (1)" margin form, so once its table of contents is
            # gone it has no boundary at all and reaches the grader as unlabelled passages.
            guide = [(m.start(), m.end(), m.group(1), False)
                     for m in _GUIDE_HEADING_RE.finditer(text)]
            if len(guide) >= 3:
                out = guide
        if len(out) < 3:                       # sparse → a keyword-style doc; use the full regex
            out = [(m.start(), m.end(), m.group(2) or m.group(1), bool(m.group(1)))
                   for m in SECTION_RE.finditer(text)]
        if annexes and len(out) >= 3:
            out = annex_outline.merge(text, out, annexes)
    elif HEADING_MARK in text:
        struct = _STRUCT_RE_AU if economy == Economy.AU else _STRUCT_RE
        out += [(m.start(), m.end(), m.group(1), True) for m in _MARK_RE.finditer(text)]
        out += [(m.start(), m.end(), m.group(1), False) for m in struct.finditer(text)]
        out.sort(key=lambda b: b[0])
    else:
        out = [(m.start(), m.end(), m.group(2) or m.group(1), bool(m.group(1)))
               for m in SECTION_RE.finditer(text)]
    # drop boundaries that collide (within 2 chars) — keeps a marker over a regex re-match
    merged: list[tuple] = []
    for b in out:
        if _YEAR_LABEL_RE.match(b[2]):
            # A wrapped line opening on a year — "… Regulations, ⏎ 2008. ⏎ (2) Director …" — or a
            # "2020 Ed." page footer. Not a heading, so the unit it stands in goes on past it.
            continue
        if merged and b[0] - merged[-1][0] <= 2:
            continue
        merged.append(b)
    return merged


_ERROR_PAGE_RE = re.compile(
    r"page not found|page you are looking for cannot be found|404 not found|error 404", re.I)


#: A Chinese instrument's legislative history, in the parenthetical directly under its title:
#:   （2016年11月7日…会议通过　根据2025年10月28日…《关于修改…的决定》修正）
#: `通过` = adopted, `修正`/`修订` = amended/revised. A law amended three times carries three
#: 根据…修正 clauses in one parenthetical, so the LAST is the one the column wants.
_CN_ADOPTED = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日[^）)]{0,80}?通过")
_CN_AMENDED = re.compile(r"根据(\d{4})年(\d{1,2})月(\d{1,2})日[^）)]{0,120}?(?:修正|修订)")


def _stated_amendment_date(text: str, economy) -> str | None:
    """The date a document states for itself, ISO-formatted, or None.

    Only Chinese instruments for now, because only they carry it in a fixed, parseable place.
    Read from the HEAD of the document: a law quoting another law's amendment history deeper in
    the text ("根据…修正的《网络安全法》") would otherwise overwrite its own date with that one.

    An amendment date wins over the adoption date, and the latest amendment wins over earlier
    ones — that is what "Last Amended" means. A law never amended reports its adoption date,
    which is the honest answer and is what the panel's own database records for PIPL.
    """
    if getattr(economy, "value", economy) != "CN":
        return None
    # 1200 characters, measured: across the seven Chinese instruments in the corpus the
    # parenthetical sits between characters 128 and 316, so this is generous — and it still
    # stops short of the operative text, where 根据…修正 appears as a CROSS-REFERENCE to some
    # other law and would quietly overwrite this one's date.
    head = (text or "")[:1200]
    dates = [m.groups() for m in _CN_AMENDED.finditer(head)]
    if not dates:
        dates = [m.groups() for m in _CN_ADOPTED.finditer(head)]
    if not dates:
        return None
    iso = sorted(f"{y}-{int(mo):02d}-{int(d):02d}" for y, mo, d in dates)
    return iso[-1]


# Common-law drafting names schedules by ORDINAL WORD on a line of its own ("FIRST SCHEDULE",
# "THE SCHEDULE"), which the "Schedule N" boundary rule cannot see. So the numbered paragraphs
# inside a schedule — "1.—(1) Subject to sub-paragraphs (2)…" — were read as SECTIONS: on
# 2026-09-25, 17 of Singapore's 59 PDPA rows for 7.1 cited "Section 1", "Section 2" … for
# paragraphs of the First to Ninth Schedules. That is a false citation, not a label nicety: PDPA
# s1 is the short title. Upper-case only, because a schedule heading is set in capitals and
# the same words in prose ("the First Schedule applies") are not.
_ORDINALS = ("FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|ELEVENTH|"
             "TWELFTH|THIRTEENTH|FOURTEENTH|FIFTEENTH|SIXTEENTH")
_ORDINAL_SCHEDULE_RE = re.compile(
    rf"(?m)^[ \t]*((?:THE[ \t]+)?(?:(?:{_ORDINALS})[ \t]+)?SCHEDULE)[ \t]*$")
# "FIRST SCHEDULE — continued": SSO's running header on every schedule page. It landed inside
# snippets ("FIRST SCHEDULE — continued 2. The collection…") and must not open a schedule twice.
_SCHEDULE_CONTINUED_RE = re.compile(
    rf"(?m)^[ \t]*(?:THE[ \t]+)?(?:(?:{_ORDINALS})[ \t]+)?SCHEDULE[ \t]*[—–-][ \t]*continued[ \t]*$",
    re.I)
# SSO appends the Law Revision Commission's legislative history after the last schedule; its
# numbered entries ("1. Act 26 of 2012 — Bill: 24/2012, First Reading …") became "Section 1".
_LEGISLATIVE_HISTORY_RE = re.compile(r"(?m)^[ \t]*LEGISLATIVE HISTORY[ \t]*$")
# A Part/Division/Chapter heading and nothing else — title words, an amendment note — with no
# sentence in it. It became a provision whenever an amendment note made it long enough to pass
# the minimum-length test (SG Cybersecurity Act "PART 3A" — "PROVIDERS OF ESSENTIAL SERVICE …
# [Act 19 of 2024 wef 31/10/2025]" — graded under 7.2 at 0.84).
_STRUCTURAL_LABEL_RE = re.compile(r"^(?:part|division|chapter)\b", re.I)
_HAS_SENTENCE_RE = re.compile(r"[a-z)][.;:](?:\s|$)")


def _schedule_starts(text: str) -> list[tuple[int, str]]:
    """(offset, "First Schedule") for every schedule heading in the back of the document. A
    heading in the first 30% is a table-of-contents line or a cross-reference, not the schedule."""
    floor = int(len(text) * 0.3)
    return [(m.start(), m.group(1).title()) for m in _ORDINAL_SCHEDULE_RE.finditer(text)
            if m.start() >= floor]


# ── the Gazette of India prints the Hindi text first, the English one after it ───────────────────
_ENGLISH_WORDS = {"the", "of", "and", "to", "in", "a", "or", "for", "by", "shall", "be", "as", "is",
                  "under", "any"}
_NOTIFICATION_RE = re.compile(
    r"(?m)^[^\na-zऀ-ॿ]*\b(?:MINISTRY|NOTIFICATION|AUTHORITY|BOARD|DEPARTMENT|COMMISSION)\b[^\na-zऀ-ॿ]*$")


def _reads_as_english(page: str) -> bool | None:
    """None for a page with too little on it to say."""
    words = re.findall(r"[A-Za-z]+", page.lower())
    hindi = len(re.findall(r"[ऀ-ॿ]", page))
    if hindi > 150 and hindi > sum(map(len, words)):
        return False
    if len(words) < 30:
        return False if len(re.sub(r"\s", "", page)) > 300 else None
    return sum(w in _ENGLISH_WORDS for w in words) > 0.15 * len(words)


def _english_half_start_in(text: str) -> int | None:
    """Where the English text of a bilingual gazette starts, or None when Hindi does not come first.

    Both halves carry the same numbers, so a regulation cited as "Regulation 8" stood in the output
    twice, once in Hindi — or, where the PDF's Hindi font has no map, in letters that say nothing.
    Only a document whose first pages are ALL something other than English, and whose later pages are
    English for at least a third of it, is cut."""
    pages = _pages(text)[1:]
    kinds = [_reads_as_english(p) for p in pages]
    first = next((i for i, k in enumerate(kinds) if k), None)
    if not first or first < len(pages) / 4 or sum(k is False for k in kinds[:first]) < 2:
        return None
    rest = [k for k in kinds[first:] if k is not None]
    if sum(rest) < max(2, 0.6 * len(rest)) or len(rest) < len(pages) / 3:
        return None
    start = len(text) - sum(map(len, pages[first:]))
    # the English notification may open on the foot of the last Hindi page
    foot = start - len(pages[first - 1])
    head = _NOTIFICATION_RE.search(text, foot, start)
    if head and _reads_as_english(text[head.start():start]):
        return head.start()
    # … or the Hindi text ends at the top of the first English one
    head = _NOTIFICATION_RE.search(text, start, start + len(pages[first]))
    if head and len(re.findall(r"[ऀ-ॿ]", text[start:head.start()])) > 50:
        return head.start()
    return start


def _prepare(doc: DiscoveredDoc, raw_text: str) -> tuple[str, str]:
    """(the document's text without page furniture, contents list and annexed history; its law
    name). Every provision is a contiguous span of this text."""
    text = raw_text or ""
    if doc.economy != Economy.AU:
        text = _AU_ONLY_MARK_RE.sub("", text)
    text = _strip_page_chrome(text, doc.economy)        # drop SSO running headers/footers
    if doc.economy == Economy.AU:                        # AU PDFs: a dotted-leader "Contents" TOC
        # ("Schedule 1……… 5"), dropped so its entries aren't boundaries. Only ahead of the first
        # font-marked section: past it a dotted line is a blank to fill in ("I, ………, swear").
        fm = max(text.find(HEADING_MARK), 0) or len(text)
        text = _DOTTED_TOC_RE.sub("", text[:fm]) + text[fm:]
    law_name = _tidy_law_name(_law_name(doc, text))     # needs the ARRANGEMENT anchor → before TOC strip
    if doc.economy == Economy.CN:
        text = page_frame.strip(text)                    # cac.gov.cn's menu, print button and footer
    if doc.economy == Economy.AU:
        if PAGE_MARK in text:
            text = _strip_au_page_furniture(text)
        else:                                            # no page edges to go by: line shapes
            text = _strip_au_chrome(text)                # "Section 77A"/"Clause 8"/"Schedule 1 …" headers
            text = _strip_au_table_continuation(text)    # repeated table caption + column header
    if doc.economy == Economy.MY and clause_outline.split(text.replace(HEADING_MARK, "")):
        # Codes and guidelines only. In an amending Act the line that opens page after page is
        # law: "Amendment of section 5", "commits an offence and shall on conviction …".
        text = _strip_repeated_page_banner(text)
    if doc.economy == Economy.SG:
        text = _strip_sg_act_footer(text, law_name)      # wrapped "… Act 2012 2020 Ed." page footer
    if doc.economy in (Economy.SG, Economy.MY):
        # SG/MY headings aren't font-marked; any \x1e here is a stray bold run (a heading word, a
        # captioned table). Drop the marks so they neither pollute the verbatim snippet nor (with
        # the _boundaries guard) risk the font-marked path. Done after the SG footer strip, which
        # itself relies on the leading \x1e to spot bold footers.
        text = text.replace(HEADING_MARK, "")
    text = _strip_arrangement_toc(text)                 # drop the table-of-contents block
    text = _strip_contents_toc(text)                    # …and a page-numbered "CONTENTS" one
    if doc.economy == Economy.AU:
        # AU's "Contents" lists "Schedule 1/2…" BEFORE the body; those entries would set the
        # schedule context early and mis-scope every main section ("Schedule 2, Section 13D").
        # The real body starts at the first font-marked section, so drop everything before it.
        fm = text.find(HEADING_MARK)
        if fm > 0:
            text = text[fm:]
    if doc.economy != Economy.AU:                        # AU schedules are "Schedule 1—…", handled above
        text = _SCHEDULE_CONTINUED_RE.sub("", text)
        hist = _LEGISLATIVE_HISTORY_RE.search(text)
        if hist and hist.start() > len(text) * 0.5:
            text = text[:hist.start()]
        if doc.economy == Economy.ID:
            elu = _elucidation_start_id(text)
            if elu:
                text = text[:elu]
        if doc.economy == Economy.IN:
            half = _english_half_start_in(text)
            if half:
                log = getattr(doc, "_log", None)
                if callable(log):
                    log(f"[extract] bilingual gazette: the Hindi text ({half} characters) is not cut "
                        f"into units, the English one is: {law_name[:60]}")
                text = text[half:]
        if doc.economy == Economy.CN:
            text = _once_cn(text)
            cut = _second_instrument_cut_cn(text)
            if cut:
                log = getattr(doc, "_log", None)
                if callable(log):
                    log(f"[extract] a second instrument starts on this page after "
                        f"{cut} characters — only the first is cited: {law_name[:60]}")
                text = text[:cut]
    return text, law_name


def source_view(doc: DiscoveredDoc, raw_text: str) -> str:
    """The document as its provisions quote it: page headers, footers and sentinels taken out,
    nothing else changed. A quote that runs over a page break is one unbroken passage here and
    is interrupted by the running header in the raw text, so this is the text to search when the
    question is "does the law say this, word for word"."""
    return PAGE_MARK_RE.sub("", _prepare(doc, raw_text)[0].replace(HEADING_MARK, ""))


def extract_provisions(doc: DiscoveredDoc, raw_text: str, ocr: OCRMetrics) -> list[Provision]:
    """The document's citable units, and on the document itself HOW they were cut
    (`DiscoveredDoc.split_state`), so that a text nothing could be cut from is seen as one."""
    provisions = _split(doc, raw_text, ocr)
    first = provisions[0].article_section if provisions else ""
    doc.split_state = ("empty" if not provisions else "whole" if first == "(document)"
                       else "passages" if first.startswith("(passage ") else "units")
    return provisions


def split_note(doc: DiscoveredDoc) -> str:
    """What to add to a log line about a document that has no units of its own ("" when it has)."""
    kind = document_family.LABEL.get(doc.document_family or "", "document").lower()
    return {"whole": f" — NOT SPLIT: one short {kind} with nothing numbered in it",
            "passages": f" — NOT SPLIT: nothing in this {kind} is numbered the way its family "
                        f"numbers; cut by length, so a citation names a position only",
            }.get(doc.split_state or "", "")


_ONE_SECTION_TITLE_IN = re.compile(r" — (Section \d+[A-Z]*(?:-[A-Z]{1,3})?):")


def _split(doc: DiscoveredDoc, raw_text: str, ocr: OCRMetrics) -> list[Provision]:
    text = raw_text or ""
    # A dead/redirected portal URL (e.g. an uncommenced act whose PDF 404s) yields a short
    # "Page Not Found" HTML page — never a law. Drop it instead of emitting one bogus provision.
    if _ERROR_PAGE_RE.search(text[:600]) and len(text) < 4000:
        return []
    if not doc.amendment_date:
        # SG and MY get this date from their portal's own Timeline widget and AU from the OData
        # compilation feed. China has no such endpoint — and needs none, because a Chinese law
        # states its own legislative history in the parenthetical under its title. Without this
        # the Last Amended column was empty for every Chinese row in the submission.
        stated = _stated_amendment_date(text, doc.economy)
        if stated:
            doc = doc.model_copy(update={"amendment_date": stated})
    text, law_name = _prepare(doc, text)
    schedules = (_schedule_starts(text) if doc.economy not in (Economy.AU, Economy.IN)
                 else [])                                # AU: "Schedule 1—…"; IN: annex_outline
    total = len(text)
    bounds = _boundaries(text, doc.economy, doc.document_family)
    if doc.economy == Economy.RU and "kremlin.ru/" in (doc.source_url or ""):
        named = flattened_numbers.restore([b[2] for b in bounds])
        bounds = [(b[0], b[1], label, *b[3:]) for b, label in zip(bounds, named)]
    page = _ONE_SECTION_TITLE_IN.search(doc.title or "") if doc.economy == Economy.IN else None
    if not bounds and page and text.strip():
        # India Code serves an Act one section to a page and names the section in the page's title;
        # amendment marks can hide the number in the text ("153. 1 153. Modes for service").
        bounds = [(0, 0, page.group(1), False)]
    provisions: list[Provision] = []
    from ..rdtii import instrument                                      # noqa: PLC0415
    if bounds and bounds[0][2] == "一、" and (
            instrument.classify(law_name) is instrument.Status.COMMENTARY):
        bounds = []            # an answer to the press counts its questions the same way

    if not bounds:
        # Nothing in this document is numbered. Two very different situations.
        #
        # A one-paragraph decree or a short notice IS a provision, and the whole-doc fallback
        # is right for it — dropping it would lose real law.
        #
        # A press release or an expert commentary is not. cac.gov.cn publishes 答记者问 and
        # 解读 pages beside each measure, in the same template and with the measure's exact
        # vocabulary; they have no articles to cite, so they arrive here, become one
        # "(document)" provision, and go on to be graded and to occupy a row in the coverage
        # matrix labelled with no article at all. Being unstructured is not enough to reject a
        # document and being commentary is not enough either — a guidance note can be
        # unnumbered and still be the instrument. BOTH together is the signal.
        if instrument.classify(law_name) is instrument.Status.COMMENTARY:
            log = getattr(doc, "_log", None)
            if callable(log):
                log(f"[extract] skipped (commentary, no articles): {law_name[:70]}")
            return provisions
        # whole-doc fallback: still emit the text so nothing is silently dropped
        body = PAGE_MARK_RE.sub("", text.replace(HEADING_MARK, "")).strip()
        if len(body) <= MAX_SNIPPET:
            if body:
                loc = _location_ref(ocr, 0, total, "(document)", text)
                provisions.append(_mk(doc, "(document)", body, (0, len(body)), loc, ocr, 0,
                                      law_name))
            return provisions
        # A LONG unnumbered text used to be cut to its first MAX_SNIPPET characters and the
        # rest discarded without a word. law.go.th's `content_all` strips the มาตรา heading
        # off every article not inserted by amendment (measured 2026-09-25 on the
        # Administrative Reorganisation Act B.E. 2534: 69,154 characters, not one heading for
        # its original articles), so a Thai Act kept its opening clauses and lost the rest.
        # Passages keep every word gradeable, and the label says plainly that this is a
        # position in the document, not an article — the citation must not claim more.
        parts = _passages(body)
        for i, (a, b) in enumerate(parts):
            label = f"(passage {i + 1} of {len(parts)})"
            loc = _location_ref(ocr, a, len(body), label, body)
            provisions.append(_mk(doc, label, body[a:b].strip(), (a, b), loc, ocr, i, law_name))
        return provisions

    # A bare numbered marker ("11.—(1)", "26. Foo") is preceded by its own marginal heading and
    # KEEPS the marker in the body; a keyword marker ("Section 26") consumes it (the label is
    # already the citation). A font-marked AU heading ALSO keeps the marker — the number and
    # title are one bold run in the source, so the verbatim snippet should open on the number
    # ("26  Cross-border disclosure…"), not skip straight to the title text.
    def _numbered(label: str, marked: bool) -> bool:
        return bool(re.match(r"^\d", label.strip())) and not marked

    heads = [_heading_start(text, b[0]) if _numbered(b[2], b[3]) else b[0] for b in bounds]

    current_schedule = None                             # AU: provisions renumber inside each schedule
    for i, (bstart, bend, raw_label, marked) in enumerate(bounds):
        start = bend if (not _numbered(raw_label, marked) and not marked) else heads[i]
        end = heads[i + 1] if i + 1 < len(bounds) else len(text)
        if not raw_label:                               # closes the unit before it, opens none
            continue
        # Sentinels are stripped from the SNIPPET only; they stay in `text` so char_span and
        # the page count keep indexing the same string. `confidence.snippet_grounding`
        # normalises both sides, so a provision spanning a page break still verifies exactly.
        body = PAGE_MARK_RE.sub("", text[start:end].replace(HEADING_MARK, "")).strip()
        if doc.economy == Economy.RU:
            # "Статья 12. Трансграничная передача…": the label consumes "Статья 12" and left
            # every Russian snippet opening on ". Трансграничная" (measured 2026-09-26).
            body = body.lstrip(". ")
        if i == len(bounds) - 1:
            body = _trim_trailing_furniture(body)
        if len(body) < _min_provision_chars(body):
            # a Part/Division/Schedule heading stub, or a page running-header/footer
            # ("Privacy Act 1988 2", "2020 Ed.") — no substantive provision text.
            continue
        snippet = body[:MAX_SNIPPET]
        norm = _normalise_label(raw_label, marked=marked)
        if _STRUCTURAL_LABEL_RE.match(norm) and len(body) < 400 and not _HAS_SENTENCE_RE.search(body):
            continue
        in_schedule = [name for pos, name in schedules if pos <= bstart]
        if in_schedule and _numbered(raw_label, marked):
            norm = f"{in_schedule[-1]}, paragraph {norm.removeprefix('Section ')}"
        if norm.startswith("Schedule "):
            current_schedule = norm                     # subsequent sections belong to this schedule
        if marked:
            # A font-marked heading inside Schedule 1 is an Australian Privacy Principle —
            # relabel "Section 8" → "APP 8" (its full text 8.1–8.x is now one provision, since
            # the keyword/running-header boundaries that cut it after 8.1 are gone). A marked
            # section in any OTHER schedule is scoped ("Schedule 2, Section 1") so its restarted
            # numbering doesn't collide with the main body's "Section 1".
            mapp = _APP_HEADING_RE.match(body)
            if mapp:
                norm = f"APP {mapp.group(1).upper()}"
            elif current_schedule:
                norm = f"{current_schedule}, {norm}"
        # NOTE: no subsection is guessed here — extraction doesn't yet know which part of a
        # multi-subsection section a given indicator mapping actually relies on (could be any
        # subsection, or the whole section). The label stays at section granularity; mapping.py
        # narrows it to "Section 26(2)" per-mapping once the grader identifies the operative
        # subsection, falling back to the bare section (this norm) when it spans the whole thing.
        loc = _location_ref(ocr, start, total, norm, text)
        if len(body) <= MAX_SNIPPET:
            provisions.append(_mk(doc, norm, snippet, (start, start + len(snippet)), loc, ocr, i,
                                  law_name))
            continue
        # A provision longer than MAX_SNIPPET used to be cut there and the rest dropped without
        # a word — the same loss the unnumbered-document fallback above was written to stop.
        # Measured 2026-09-26: Thailand's threat-levels notification carries a 34,000-character
        # unnumbered attachment after its last clause, and everything past 20,000 characters of
        # it (the notification and reporting duties per threat level) never reached the grader.
        # Each part keeps the provision's own label, so the citation still names the unit.
        parts = _passages(body, MAX_SNIPPET)
        for k, (a, b) in enumerate(parts):
            label = f"{norm} (part {k + 1} of {len(parts)})"
            provisions.append(_mk(doc, label, body[a:b].strip(), (start + a, start + b),
                                  _location_ref(ocr, start + a, total, label, text), ocr,
                                  i if k == 0 else f"{i}.{k}", law_name))
    return provisions


_ABBR = [(re.compile(r"^sec\.?(?=\s|\d|$)", re.I), "Section"), (re.compile(r"^s\.\s*", re.I), "Section "),
         (re.compile(r"^art\.?(?=\s|\d|$)", re.I), "Article"), (re.compile(r"^reg\.?(?=\s|\d|$)", re.I), "Regulation"),
         (re.compile(r"^para\.?(?=\s|\d|$)", re.I), "Paragraph"), (re.compile(r"^sch\.?(?=\s|\d|$)", re.I), "Schedule"),
         (re.compile(r"^cl\.?(?=\s|\d|$)", re.I), "Clause"),
         (re.compile(r"^(?:australian\s+privacy\s+principle|principle)\b", re.I), "APP")]


#: Labels `clause_outline` builds itself; its bracketed Part must survive the trailing-bracket trim.
_CLAUSE_LABEL_RE = re.compile(r"^(?:Clause|Paragraph) \d+(?:\.\d+)*(?: \(\w+ \w+\))?$|, (?:clause|paragraph) \d")


def _normalise_label(label: str, marked: bool = False) -> str:
    """Canonical, clean component label.
      • font-marked AU headings ("77") → "Section 77"
      • expand abbreviations (Sec.→Section, Sch.→Schedule, Australian Privacy Principle→APP)
      • UPPERCASE a trailing letter suffix on the number ("12b"→"12B")
      • collapse an APP sub-paragraph to the principle ("APP 1.2"→"APP 1")
      • strip dangling brackets/punctuation ("Schedule 3)"→"Schedule 3")
    """
    s = re.sub(r"\s+", " ", label).strip()
    if _CLAUSE_LABEL_RE.search(s):                      # already canonical ("Clause 5.5 (Part 3)")
        return s
    if marked:
        s = f"Section {s}"
    # SG/MY body marker "11.—(1)" / "20. (1)" → keep just the number ("11"); the bare-number
    # rule below then makes it "Section 11" (the subsection stays in the verbatim body).
    s = re.sub(r"^(\d+[A-Za-z]{0,2})\.\s*[‐-―]?\s*\(\d.*$", r"\1", s)
    for rx, rep in _ABBR:
        s = rx.sub(rep, s, count=1)
    s = re.sub(r"^(APP)\s*(\d+)\.\d+", r"\1 \2", s, flags=re.I)        # APP 1.2 → APP 1
    s = re.sub(r"(\d+)([A-Za-z]{1,2})\b", lambda m: m.group(1) + m.group(2).upper(), s)  # 12b → 12B
    s = re.sub(r"^([A-Za-z§]+)(\d)", r"\1 \2", s)                      # "Section26" → "Section 26"
    s = re.sub(r"[)\]}.,;:\-—\s]+$", "", s).strip()                    # drop trailing "), ." etc.
    if re.fullmatch(r"\d+[A-Za-z]{0,2}", s):                           # a bare "5" / "12B" → "Section 5"
        s = "Section " + s
    if not re.match(r"^(APP|§)\b", s):
        s = s[:1].upper() + s[1:]
    return s


#: Subordinate instruments whose components are NOT sections. The type word must END the name
#: (a year may follow), which is where a drafter puts it: "… Rules, 2025". That deliberately
#: fails to match a name carrying the word in its SUBJECT — "The Interpretation of Rules Act,
#: 1950" keeps its sections — and equally fails on a type-leading name such as "Rules of Court
#: 2021", which stays "Section N". Under-reaching here is the safe direction: a missed relabel
#: leaves a citation in the house style, a wrong one invents a provision that does not exist.
_SUBSIDIARY_UNIT = [
    (re.compile(r"\brules\b(?:\s*,?\s*\d{4})?\s*$", re.I), "Rule"),
    (re.compile(r"\bregulations\b(?:\s*,?\s*\d{4})?\s*$", re.I), "Regulation"),
    (re.compile(r"\border\b(?:\s*,?\s*\d{4})?\s*$", re.I), "Article"),
]


def _missed_the_body(text: str, clauses: list[tuple[int, str]]) -> bool:
    """The clauses "3.1", "3.2" belong to something ANNEXED, and the instrument itself numbers its
    paragraphs 1, 2, 3. A customer-identification direction prints a government order numbered that
    way in its annex, and its own 74 paragraphs were one unit of 130,000 characters (2026-12-27;
    of 360 stored Reserve Bank texts this changes one)."""
    def longest(bounds) -> int:
        ends = [*(p for p, _ in bounds), len(text)]
        return max(b - a for a, b in zip(ends, ends[1:]))
    if longest(clauses) <= len(text) / 4:
        return False
    paragraphs = paragraph_outline.split(text)
    return bool(paragraphs) and longest(paragraphs) < longest(clauses) / 2


_ANNEX_LINE = re.compile(r"(?m)^[ \t]*(Annex(?:ure)?|Appendix)[ \t–-]*([IVX]{1,4}|\d{1,2}|[A-Z])[ \t]*$")


def _cover_and_annexes(text: str, clauses: list[tuple[int, str]],
                       named: bool = False) -> list[tuple[int, str]]:
    """A circular whose clauses all stand in its annexes. Its own numbered paragraphs, printed
    before the first clause, were in no unit at all; and each annex counts from 1.1 again, so
    "Paragraph 1.1" was cited three times over (2026-12-27: the graded cyber-security framework
    for co-operative banks, whose paragraph 5 is what makes its four annexes binding). `named`:
    `annex_outline` found the annexes and names them itself."""
    first = clauses[0][0]

    def annexes(a: int, b: int) -> list[tuple[int, str]]:
        return [(m.start(), f"{m.group(1)} {m.group(2)}") for m in _ANNEX_LINE.finditer(text, a, b)
                if annex_outline._stands_alone(text, m.start(), m.end())]

    cover = paragraph_outline.split(text[:first]) or []
    if len([1 for _, label in cover if label.startswith("Paragraph")]) >= 3:
        if not named:
            cover += annexes(cover[-1][0], first)  # one of them may hold no numbered clause
    else:
        cover = []
    if named:
        return cover + clauses
    runs: list[list[tuple[int, str]]] = []
    was: tuple[int, ...] = ()
    for pos, label in clauses:
        number = tuple(int(n) for n in re.findall(r"\d+", label))
        if not runs or (number <= was and number[:1] == (1,)):
            runs.append([])
        runs[-1].append((pos, label))
        was = number
    if len(runs) < 2:
        return cover + clauses
    scoped: list[tuple[int, str]] = []
    since = 0
    for run in runs:
        # A first clause takes the heading above it with it, and that may be the annex's own.
        heads = annexes(since, max(run[0][0], text.find("\n", run[0][0])))
        if not heads:
            return cover + clauses         # one annex unnamed: naming the others would mislead
        scoped += [(pos, f"{label} ({heads[-1][1]})") for pos, label in run]
        since = run[-1][0]
    return cover + scoped


#: Families whose own numbering is an outline ("4.2.1"), not a statute's margin numbers.
_OUTLINED = {document_family.GUIDELINE, document_family.DIRECTION, document_family.CODE,
             document_family.LICENCE, document_family.CIRCULAR, document_family.POLICY}
#: What a bare number is called in each of them.
_FAMILY_UNIT = {document_family.GUIDELINE: "Paragraph", document_family.DIRECTION: "Paragraph",
                document_family.CIRCULAR: "Paragraph", document_family.POLICY: "Paragraph",
                document_family.CODE: "Clause", document_family.LICENCE: "Condition"}
_PRINT_NOTE = re.compile(r"[\s,(\[]*\b(?:as\s+)?amended\s+(?:as on|up\s*to|upto|till)\b.*$", re.I)


def _unit_label(label: str, law_name: str, doc: DiscoveredDoc | None = None) -> str:
    """Re-title a `Section N` label when the instrument does not have sections.

    The Digital Personal Data Protection Rules, 2025 is India's operative cross-border
    instrument and its rule 15 is the 6.4 evidence — cited as "Section 15", which is not a
    provision that exists. A reviewer checking the citation finds nothing, and the row reads as
    fabricated rather than as mislabelled.

    Deliberately narrow: it fires only on a bare `Section N` produced by the default numbering
    rule, never on a label the document itself spelled out.
    """
    if doc is not None and doc.economy in (Economy.IN, Economy.SG) \
            and doc.document_family in _FAMILY_UNIT:
        # In India and Singapore the outline of a guideline, direction or licence is called what
        # that family calls it; a code or standard keeps its clauses.
        return re.sub(r"^(?:Section|Clause|Paragraph)(?= \d)", _FAMILY_UNIT[doc.document_family],
                      label or "")
    m = re.fullmatch(r"Section (\d+[A-Za-z]{0,2})((?: \(part \d+ of \d+\))?)", label or "")
    if not m:
        return label
    name = _PRINT_NOTE.sub("", law_name or "")        # "… Regulations, 2022, as amended up to …"
    for rx, unit in _SUBSIDIARY_UNIT:
        if rx.search(name):
            return f"{unit} {m.group(1)}{m.group(2)}"
    return label


def _mk(doc: DiscoveredDoc, label: str, snippet: str, span, location_ref: str, ocr: OCRMetrics,
        idx: int, law_name: str) -> Provision:
    return Provision(
        provision_id=f"{doc.doc_id}#p{idx}",
        doc_id=doc.doc_id,
        economy=doc.economy,
        law_name=law_name,
        law_number=doc.law_number,
        article_section=_unit_label(label, law_name, doc),
        verbatim_snippet=snippet,
        source_url=doc.source_url,
        amendment_date=doc.amendment_date,
        validity_note=doc.validity_note,
        location_ref=location_ref,
        source_pdf_path=doc.local_path,
        char_span=span,
        ocr=ocr,
    )
