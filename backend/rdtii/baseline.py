"""Is this provision already in the 2025 RDTII baseline, or did we find it ourselves?

`Discovery Tag` is the column that says whether a row is a discovery. The final-round template
defines it per PROVISION — *"NEW = your tool found it and it is not in the 2025 baseline you
hold"* — and the live-test short note asks for the count of provisions *"you believe absent from
the 2025 baseline"*. Until now we answered that question per LAW: `sample_kit.is_known()` takes a
law name and a URL and no section at all. The consequence is that we give away our own credit —
if the panel cites PDPA s.26 and our tool independently surfaces PDPA s.11(3), both come back
KNOWN, and the provision we actually discovered is reported as one we were handed.

The baseline is `data/ground_truth/rdtii_reference_p67.csv`, built from the panel's own Round-1
and Round-2 databases: 180 rows across six economies, 101 of which name an article.

Three outcomes, and the middle one is the honest part:

    KNOWN            the law AND the article both appear in the baseline
    KNOWN (law only) the baseline cites this law for this indicator but records no article, so
                     we cannot tell whether this particular provision was known. We report
                     KNOWN and say why in Notes.
    NEW              neither matches

We never claim NEW where we cannot tell. Overstating our own discovery is the one error a judge
can check by opening the database they wrote.

Matching has to survive four drafting conventions at once. The baseline records the panel's
prose citation ("Section 199", "APP 8", "Article 20.2", "Regulation 53(2)") while our extractor
emits the source's own heading — which for China is 第四十条 in Han numerals and for Mongolia is
"14 дүгээр зүйл". So both sides are reduced to a numeric spine: an article number plus any
sub-numbering, with the label word discarded.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..config import ROOT

BASELINE_CSV = ROOT / "data" / "ground_truth" / "rdtii_reference_p67.csv"

# Words that name the kind of provision rather than identify it. Dropped from both sides before
# comparison, so "Section 26" and "s. 26" and "Art. 26" all reduce to the same spine.
_LABEL_WORDS = re.compile(
    r"\b(?:articles?|sections?|regulations?|rules?|clauses?|paragraphs?|paras?|schedules?"
    r"|arts?|secs?|ss|s|r|reg)\b\.?", re.I)

#: The same labels in the other statute languages, which `` cannot delimit reliably (Thai
#: and Lao combining marks are not word characters). Until 2026-09-29 only the Latin labels
#: were stripped, so "มาตรา 28", "Статья 12" and "Pasal 35" reduced to NOTHING and no Thai,
#: Russian or Indonesian provision could ever match the panel's "Section 28" / "Article 12".
_NATIVE_LABELS = re.compile(
    r"(?:มาตรา|ມາດຕາ|стать[яиеюйё]|ст\.|pasal|ayat|บทบัญญัติ)\s*", re.I)
#: Thai and Lao statutes number in their own digits (มาตรา ๒๘).
_NATIVE_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙໐໑໒໓໔໕໖໗໘໙", "01234567890123456789")

_HAN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
               "六": 6, "七": 7, "八": 8, "九": 9}
_CN_ARTICLE = re.compile(r"第\s*([一二三四五六七八九十百千零〇两0-9]+)\s*[条章节]")
_MN_ARTICLE = re.compile(r"(\d{1,3})\s*(?:д[үу]г[эа]{0,2}р|дэх|дахь)\s+з[үу]йл", re.I)
_APP = re.compile(r"\bAPP\s*(\d+(?:\.\d+)?)", re.I)

# Law-name tokens that carry no identity.
_STOP = {"the", "of", "on", "and", "or", "a", "an", "to", "for", "in", "act", "law", "laws",
         "no", "republic", "people", "peoples"}

#: The same idea in the scripts that do not write "the Republic of". Every Chinese national law
#: opens with 中华人民共和国, which is seven characters of pure boilerplate — as tokens it is six
#: identical bigrams shared by laws that have nothing else in common. Left in, 网络安全法
#: (Cybersecurity Law) and 数据安全法 (Data Security Law) overlap 8/11 = 0.73, a hair under the
#: 0.75 threshold: the two would have been conflated by one more shared character. Stripped,
#: they overlap 2/4 = 0.5 and PIPL still matches its own baseline entry at 1.0.
_STOP_PHRASES = ("中华人民共和国", "Монгол Улсын", "Российской Федерации")

#: Scripts written without spaces between words, tokenised as character bigrams. Same rule and
#: the same reason as `retrieval._tok`: a whole-run token matches only an identical name, and a
#: per-character token matches almost anything.
_NOSPACE = r"぀-ヿ㐀-䶿一-鿿豈-﫿" \
           r"฀-๿຀-໿ក-៿က-႟"
_NAME_TOKEN = re.compile(f"[{_NOSPACE}]+|[^\\W\\d_]{{2,}}", re.UNICODE)


def _han_to_int(s: str) -> int | None:
    """第四十条 -> 40. Chinese statutes number articles in Han digits far more often than Arabic,
    and the panel's database records them as 'Article 40' — so one side must be converted."""
    if s.isdecimal():
        return int(s)
    total, section, digit = 0, 0, 0
    for ch in s:
        if ch in _HAN_DIGITS:
            digit = _HAN_DIGITS[ch]
        elif ch == "十":
            section += (digit or 1) * 10
            digit = 0
        elif ch == "百":
            section += (digit or 1) * 100
            digit = 0
        elif ch == "千":
            total += (section + (digit or 1)) * 1000
            section = digit = 0
        else:
            return None
    return total + section + digit


def article_spine(text: str) -> set[str]:
    """The numeric identity of one or more provision citations, label words removed.

    "Section 199; Section 4"  -> {"199", "4"}
    "s. 26(1)"                -> {"26(1)", "26"}      — the bare article too, so a baseline
                                                        recording "Section 26" still matches
    "Article 20.1.5"          -> {"20.1.5", "20"}
    "第四十条"                 -> {"40"}
    "14 дүгээр зүйл"          -> {"14"}
    "APP 8"                   -> {"app8"}
    """
    if not text:
        return set()
    out: set[str] = set()

    for m in _CN_ARTICLE.finditer(text):
        n = _han_to_int(m.group(1))
        if n is not None:
            out.add(str(n))
    for m in _MN_ARTICLE.finditer(text):
        out.add(m.group(1))
    for m in _APP.finditer(text):
        out.add("app" + m.group(1))

    cleaned = _LABEL_WORDS.sub(" ", _NATIVE_LABELS.sub(" ", text.translate(_NATIVE_DIGITS)))
    cleaned = re.sub(r"\s+\(", "(", cleaned)       # "35 (2)" is "35(2)"
    for chunk in re.split(r"[;,]| and ", cleaned):
        chunk = chunk.strip()
        # 199 · 26(1) · 20.1.5 · 12B · 3.1.4 · 45(2)(a)(i)
        m = re.match(r"^\s*(\d{1,4}[A-Za-z]{0,2}(?:\.\d{1,3})*)((?:\([^)\s]{1,8}\))*)\s*$", chunk)
        if m:
            base, subs = m.group(1), m.group(2)
            out.add((base + subs).lower())
            out.add(base.lower())
            if "." in base:                     # 20.1.5 also answers to article 20
                out.add(base.split(".")[0].lower())
    return {s for s in out if s}


#: `web.archive.org/web/<stamp>/<real url>` — the identity is the wrapped URL, not the archive.
_ARCHIVE = re.compile(r"^https?://web\.archive\.org/web/[^/]+/", re.I)
#: A portal's own identifier for a law, wherever it puts it: `?lawId=16390288615991`,
#: `/mn/detail/523`, `/handle/123456789/512146`.
_URL_ID = re.compile(r"(?:lawid|docid|id)=([A-Za-z0-9._-]+)", re.I)


def url_key(url: str) -> str:
    """A law's identity as the PORTAL states it, or "" when the URL says nothing useful.

    This is the only cross-script bridge available. The panel's reference file writes Mongolia
    in English — "Law on Personal Data Protection" — while the portal, and therefore our run,
    writes ХҮНИЙ ХУВИЙН МЭДЭЭЛЭЛ ХАМГААЛАХ ТУХАЙ. The two share no characters, so no tokeniser
    can ever match them and every Mongolian row would be reported as our own discovery.

    Both sides do cite the same `legalinfo.mn/mn/detail?lawId=16390288615991`, and an id issued
    by the publisher is a stronger identity than either name: it survives translation,
    transliteration and re-titling. China's entries carry both scripts in one cell so names
    work there; Mongolia's do not, and hand-writing the Cyrillic equivalents would mean US
    deciding which law the panel meant.
    """
    u = _ARCHIVE.sub("", (url or "").strip())
    if not u:
        return ""
    m = _URL_ID.search(u)
    host = re.sub(r"^https?://(?:www\.)?", "", u).split("/")[0].lower()
    if m:
        return f"{host}#{m.group(1)}"
    path = re.sub(r"^https?://(?:www\.)?[^/]+", "", u).split("?")[0].split("#")[0]
    seg = [p for p in path.split("/") if p]
    # A trailing numeric segment is an id ("/mn/detail/523"); anything else is a page name and
    # too weak to assert identity on, so those fall back to the name comparison.
    if seg and re.fullmatch(r"\d{2,}", seg[-1]):
        return f"{host}#{seg[-1]}"
    # An id followed by a human-readable slug: `/Details/229798/uu-no-27-tahun-2022` (JDIH BPK,
    # which both the panel and our Indonesian adapter cite). The slug has letters and no file
    # extension; a gazette path like `/2562/A/069/T_0052.PDF` has one, so it never qualifies.
    if (len(seg) >= 2 and re.fullmatch(r"\d{3,}", seg[-2])
            and re.search(r"[a-z]", seg[-1], re.I) and "." not in seg[-1]):
        return f"{host}#{seg[-2]}"
    return ""


def url_keys(cell: str) -> frozenset[str]:
    """Every portal id in a cell that may hold several URLs ("url1; url2"). The panel often
    lists a secondary source first, so reading only the first URL missed the official one."""
    return frozenset(k for k in (url_key(u) for u in re.split(r"[\s;,；]+", cell or "")) if k)


#: A numbered instrument's own designation, identical in any language it is named in:
#: "Federal Law No. 152-FZ" (the panel) and "№ 152-ФЗ" (pravo.gov.ru) are the same Act.
_LAW_NUMBER = re.compile(r"(\d{1,4})\s*-\s*(фкз|фз|fkz|fz)(?![^\W\d_])", re.I)
_LAW_NUMBER_NORM = {"фз": "fz", "фкз": "fkz", "fz": "fz", "fkz": "fkz"}


def law_numbers(text: str) -> frozenset[str]:
    return frozenset(f"{n}-{_LAW_NUMBER_NORM[k.lower()]}"
                     for n, k in _LAW_NUMBER.findall(text or ""))


def law_tokens(name: str) -> frozenset[str]:
    """Identity tokens for a law name, in whatever script the name is written in.

    This used to be `[a-z]{3,}`, which returns the EMPTY SET for 中华人民共和国个人信息保护法.
    An empty set never overlaps, `_same_law` returns False, and every Chinese, Mongolian and
    Russian provision was therefore tagged NEW — including the ones the panel's own database
    cites. That is the exact error this module was written to prevent, inverted: instead of
    giving away our discoveries we were claiming theirs, and the run reported it as a result
    rather than as a failure ("KNOWN=1 NEW=2" is not a number anyone reads as a bug).

    The baseline file carries both forms — `Personal Information Protection Law of the People's
    Republic of China《中华人民共和国个人信息保护法》` — so tokenising both sides the same way
    lets a Chinese name match its own entry through the Chinese half while an English one still
    matches through the English half.
    """
    text = (name or "")
    for phrase in _STOP_PHRASES:
        text = text.replace(phrase, " ")
    out: set[str] = set()
    for w in _NAME_TOKEN.findall(text.lower()):
        if re.match(f"[{_NOSPACE}]", w):
            # A no-space run becomes its character bigrams (the bare glyph if it is alone).
            out.update([w[i:i + 2] for i in range(len(w) - 1)] or [w])
        elif len(w) >= 3 and w not in _STOP:
            out.add(w)
    return frozenset(out)


@dataclass(frozen=True)
class BaselineEntry:
    economy: str
    indicator_id: str
    law_name: str
    tokens: frozenset[str]
    spine: frozenset[str]
    url_key: str = ""
    url_keys: frozenset = frozenset()
    numbers: frozenset = frozenset()


@lru_cache(maxsize=1)
def load(path: str | None = None) -> dict[tuple[str, str], list[BaselineEntry]]:
    """(economy, indicator_id) -> the panel's entries. Empty dict if the file is absent, so a
    missing baseline degrades to 'everything is NEW' rather than crashing a run."""
    p = Path(path) if path else BASELINE_CSV
    if not p.exists():
        return {}
    index: dict[tuple[str, str], list[BaselineEntry]] = {}
    with p.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            economy = (row.get("Economy") or "").strip()
            indicator = (row.get("Indicator ID") or "").strip()
            law = (row.get("Law Name") or "").strip()
            if not economy or not indicator or not law:
                continue
            index.setdefault((economy, indicator), []).append(BaselineEntry(
                economy=economy, indicator_id=indicator, law_name=law,
                tokens=law_tokens(law),
                spine=frozenset(article_spine(row.get("Article / Section") or "")),
                url_key=url_key(row.get("Source URL") or ""),
                url_keys=url_keys(row.get("Source URL") or ""),
                numbers=law_numbers(law),
            ))
    return index


def _same_law(a: frozenset[str], b: frozenset[str]) -> bool:
    """Token overlap against the SHORTER name, so 'Personal Data Protection Act 2012' still
    matches the baseline's 'Personal Data Protection Act (Act 709) 2010' style variance while a
    subsidiary regulation does not swallow its parent Act."""
    if not a or not b:
        return False
    return len(a & b) / max(min(len(a), len(b)), 1) >= 0.75


def classify(economy: str, indicator_id: str, law_name: str,
             article_section: str, source_url: str = "",
             law_number: str = "") -> tuple[str, str | None]:
    """(tag, note) for one provision. `tag` is "NEW" or "KNOWN"; `note` explains a KNOWN that
    rests on the law alone, and is None otherwise.

    `source_url` is optional and is tried FIRST. The publisher's own id for a law is a stronger
    identity than either side's name for it, and for an economy whose reference rows are written
    in a different script from the portal it is the only identity the two sides share — see
    `url_key`.
    """
    entries = load().get((economy, indicator_id))
    if not entries:
        return "NEW", None

    ours = article_spine(article_section)
    ours_url = url_key(source_url)
    ours_tokens = law_tokens(law_name)

    ours_numbers = law_numbers(f"{law_name} {law_number}")

    def _is_same(e: BaselineEntry) -> bool:
        if ours_url and (ours_url == e.url_key or ours_url in e.url_keys):
            return True
        if ours_numbers and ours_numbers & e.numbers:
            return True
        return _same_law(ours_tokens, e.tokens)

    law_hit = False
    for e in entries:
        if not _is_same(e):
            continue
        law_hit = True
        if ours and e.spine and (ours & e.spine):
            return "KNOWN", None
    if not law_hit:
        return "NEW", None

    # The law is in the baseline but this article is not. Two different situations, and they
    # deserve opposite answers.
    matched = [e for e in entries if _is_same(e)]
    if any(e.spine for e in matched):
        # The panel recorded articles for this law and ours is not among them. The definition is
        # about the provision — "not in the 2025 baseline" — so this IS a discovery, and calling
        # it KNOWN would hand back exactly the credit this module exists to recover. The note
        # states the relationship openly, so nobody can read the NEW as a claim that the LAW was
        # unknown to the panel.
        return "NEW", ("Baseline cites this law for this indicator at a different article; "
                       "this provision is not cited there.")
    # The panel named the law but no article at all, so whether they had this provision in mind
    # is unknowable. Report KNOWN: overstating our own discovery is the more expensive error,
    # and it is the one a judge can check by opening the database they wrote.
    return "KNOWN", "Baseline cites this law for this indicator without naming an article."


def stats() -> dict:
    idx = load()
    return {
        "rows": sum(len(v) for v in idx.values()),
        "economy_indicator_pairs": len(idx),
        "economies": sorted({k[0] for k in idx}),
        "rows_with_article": sum(1 for v in idx.values() for e in v if e.spine),
    }
