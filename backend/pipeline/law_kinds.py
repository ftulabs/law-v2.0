"""Give the principal law of every kind an indicator needs a place of its own.

`rdtii/law_kinds.py` says which kinds of law carry an indicator and what they are called. This
module looks each one up by NAME in the portal's own list of laws, takes the law whose name it is,
and adds it to what the ordinary search kept. Added, not exchanged: nothing the search found loses
its place. Rules of choice, the same in every economy:

  * the name must be the law's own subject, not a word in a longer one (`fit`);
  * a principal law, never the act that amends or repeals it;
  * of several texts of one law, the present consolidated one.

China has one step more (`current_texts`). The State Council Gazette prints a law as it stood on
the day, so a law found there is read instead from the National People's Congress's own list, or
from the Ministry of Justice's database of regulations, both of which carry the present wording.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable

from ..config import settings
from ..rdtii import law_kinds as K
from ..schemas import DiscoveredDoc, DocFormat, Economy
from . import per_indicator, portal

Log = Callable[[str], None]
TAG = "[discovery/kinds]"
MODES = ("other", "all", "off")
SCORE = 0.90
LEAST_FIT, LEAST_ONE_WORD = 0.5, 0.6


def on(indicators) -> bool:
    """"other": runs with none of pillars 6 and 7. "all": every run. "off"."""
    from ..rdtii.query_terms_i18n import is_wide                    # noqa: PLC0415
    mode = str(settings.discovery_law_kinds or "off").strip().lower()
    if mode not in MODES:
        raise ValueError(f"DISCOVERY_LAW_KINDS={mode!r}: use one of {', '.join(MODES)}")
    return mode == "all" or (mode == "other" and is_wide(indicators))


# ── does this name belong to this law? ──────────────────────────────────────────────────────

#: Not the law it names: it changes, ends, ratifies or explains one.
_NOT_THE_LAW = re.compile(
    r"\bamend(?:ment|ing)\b|\brepeal|\bbill\b|\bconsequential\b|\btransitional\b|\bvalidation\b|"
    r"\bcommencement\b|修正案|修改|废止|草案|解释|说明|报告|决议|"
    r"о внесении|о признании|о приостановлении|о ратификации|о проекте|о введении в действие|"
    r"^perubahan|pencabutan|pengesahan|penetapan peraturan pemerintah pengganti|"
    r"แก้ไขเพิ่มเติม|\(ฉบับที่|ยกเลิก|н[эе]м[эе]лт|өөрчл[өе]лт|хүчингүй|батлах|"
    r"ປັບປຸງບາງມາດຕາ|\balteração\b|\brevoga", re.I)
_ENDED = re.compile(r"[/(].*(?:хүчингүй|хуулиар\s+хүч)", re.I | re.S)
_NO_SPACES = ("zh", "th", "lo")
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_STOP = {
    "en": set("the of and for to in on at act acts regulation regulations order "
              "orders rule rules notification determination revised edition no a an its "
              "australia australian singapore malaysia india indian federal commonwealth".split()),
    "pt": set("de da do das dos e o a os as em no na lei decreto regime jurídico sobre que "
              "aprova timor leste".split()),
    "ru": set("о об и в на с по от для федеральный закон российской федерации".split()),
    "mn": set("тухай монгол улсын ба болон".split()),
    "id": set("tentang dan atas di republik indonesia serta".split()),
}
#: Latin letters that Mongolian titles carry in place of the Cyrillic ones they look like.
_LOOK_ALIKE = str.maketrans("AaBCcEeHKkMOoPpTXxYy", "АаВСсЕеНКкМОоРрТХхУу")


def _plain(text: str, lang: str) -> str:
    if lang == "mn":
        text = re.sub(r"\s*[/(].*$", "", text.translate(_LOOK_ALIKE))
    if lang == "ru":
        text = text.replace("ё", "е").replace("Ё", "Е")
    return " ".join(text.split()).lower()


def words(text: str, lang: str) -> list[str]:
    """The words that say what a law is about, cut to a stem where the language inflects."""
    stop = _STOP.get(lang, set())
    out = [w for w in _WORD.findall(_plain(text, lang)) if w not in stop and not w.isdigit()]
    if lang == "ru":
        from .adapter_russia import _stem                           # noqa: PLC0415
        return [_stem(w) for w in out]
    if lang == "en":
        return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
                for w in out]
    return out


def subject(text: str, lang: str) -> str:
    """The same for a script without spaces: the name less country, type and year."""
    if lang == "zh":
        text = re.sub(r"[（(].*?[)）]|[《》\s]", "", text)
        return text.removeprefix("中华人民共和国")
    if lang == "th":
        from .adapter_thailand import _core                         # noqa: PLC0415
        return re.sub(r"พุทธศักราช.*$", "", _core(text))
    text = text.replace("ໍາ", "ຳ")              # one vowel, typed two ways
    text = re.sub(r"[\s(].{0,3}(?:ສະບັບ|ເລກທີ).*$", "", text)
    text = re.sub(r"\s+", "", text)
    return re.sub(r"^(?:ກົດໝາຍ|ລັດຖະບັນຍັດ|ດຳລັດ|ດໍາລັດ)?(?:ວ່າດ້ວຍ)?(?:ການ)?", "", text)


def fit(name: str, title: str, lang: str) -> float:
    """How much of the law's own name `name` accounts for, 0 to 1; 0 when it is not in it whole,
    or when the title says it is not the law itself. A name that opens the title counts more."""
    # A repealed Mongolian law says so in the qualifier behind its name, which `_plain` cuts off.
    if _NOT_THE_LAW.search(_plain(title, lang)) or (lang == "mn" and _ENDED.search(title)):
        return 0.0
    if lang in _NO_SPACES:
        want, have = subject(name, lang), subject(title, lang)
        at = have.find(want) if want else -1
        size, total = len(want), len(have)
    else:
        w, h = words(name, lang), words(title, lang)
        at = next((i for i in range(len(h) - len(w) + 1) if h[i:i + len(w)] == w), -1) if w else -1
        size, total = len(w), len(h)
    if at < 0 or not total:
        return 0.0
    share = size / total
    # A long name that opens the title is the law's own, however long the title goes on
    # ("… and on procedure in intellectual property cases").
    if at == 0 and size >= (12 if lang in _NO_SPACES else 3):
        return round(max(share, LEAST_FIT) + 0.05, 4)
    # One common word in a two-word name is another subject: "child" in the Child Care Act.
    if share < (LEAST_ONE_WORD if size == 1 else LEAST_FIT):
        return 0.0
    return round(share + (0.05 if at == 0 else 0.0), 4)


# ── what each portal lists ──────────────────────────────────────────────────────────────────

@dataclass
class Row:
    title: str                                  # as it is matched
    under: bool = False                         # an instrument under an Act
    rank: tuple = ()                            # between equal fits, the larger wins
    make: Callable[[], list[DiscoveredDoc]] = field(default=lambda: [], repr=False)
    key: str = ""                               # what makes it the same law as another row


@dataclass
class Ctx:
    client: object
    economy: Economy
    sources: list[dict]
    log: Log
    lists: tuple | None = None                  # China: the lists of current texts, once read

    def src(self, *adapters: str) -> dict:
        return next((s for s in self.sources if s.get("adapter") in adapters), {})

    def doc(self, url, title, src, **kw) -> list[DiscoveredDoc]:
        return [portal.make_doc(self.economy, url, title, src.get("name") or self.economy.value,
                                score=SCORE, **kw)]


def _year(title: str) -> int:
    return max((int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", title)), default=0)


def _sg(ctx: Ctx):
    from . import adapter_singapore as A                            # noqa: PLC0415
    src = ctx.src("sg_sso")
    acts = [Row(r["title"], rank=(_year(r["title"]),),
                make=lambda r=r: ctx.doc(r["source_url"], r["title"], src,
                                         law_number=r.get("law_number")))
            for r in A.enumerate_sso(ctx.client, ctx.log)]

    def rows(name: str, under: bool):
        if not under:
            return acts
        return [Row(t, True, (_year(t),), lambda p=p, t=t: ctx.doc(
                    A.SG_BASE + p, t, src, law_number=p.rsplit("/", 1)[-1]))
                for p, t in A.subsidiary_rows(ctx.client, name[0], ctx.log)]
    return rows


def _au(ctx: Ctx):
    from . import adapter_au_instruments as A                       # noqa: PLC0415
    src = ctx.src("au_api")
    tmpl = src.get("detail_url_template", "https://www.legislation.gov.au/{id}")

    def listed(kind: str) -> list[Row]:
        return [Row(it.get("name") or "", kind != A.ACTS, (it.get("makingDate") or "",),
                    lambda it=it: ctx.doc(tmpl.replace("{id}", it["id"]), it["name"], src,
                                          law_number=it["id"],
                                          amendment_date=(it.get("makingDate") or "")[:10] or None))
                for it in A._list(ctx.client, src["api_base"], kind, ctx.log)
                if it.get("isPrincipal")]
    return lambda name, under: ([r for k in A._DEFAULT_KINDS for r in listed(k)] if under
                                else listed(A.ACTS))


def _my(ctx: Ctx):
    from . import discovery as D                                    # noqa: PLC0415
    # The first catalogue is the consolidated Acts; the second holds amending Acts only.
    src = ctx.src("my_catalogue")

    def doc(rec) -> list[DiscoveredDoc]:
        out = ctx.doc(rec[3], rec[1], src, fmt=DocFormat.PDF_TEXT, law_number=rec[0] or None,
                      amendment_date=str(D._latest_year(rec[1]) or "") or None)
        out[0].text_current_to = rec[4] if len(rec) > 4 else None
        return out
    acts = [Row(rec[1], rank=(_year(rec[1]),), make=lambda rec=rec: doc(rec))
            for rec in D._load_my_catalogue(ctx.client, src, ctx.log)]
    return lambda name, under: [] if under else acts


def _mn(ctx: Ctx):
    from . import adapter_mongolia as A                             # noqa: PLC0415
    src = ctx.src("mn_legalinfo")
    laws = [r for r in A.load_catalogue() if A._is_principal(_plain(r.get("title") or "", "mn"))
            or re.search(r"\bхууль\b", _plain(r.get("title") or "", "mn"))]
    largest: dict[str, int] = {}
    for r in laws:
        k = _plain(r["title"], "mn")
        largest[k] = max(largest.get(k, 0), A._size(r))

    def doc(r) -> list[DiscoveredDoc]:
        got, _gone = A.receive(ctx.client, str(r["id"]), r["title"], A._size(r), ctx.economy,
                               src.get("name", "legalinfo.mn"), ctx.log)
        return [got] if got else []
    # One title stands for the Act, its predecessor and short amending sheets. A sheet is a
    # fraction of the Act's size; of the full texts the later number is the later law, and
    # `receive` refuses one that the portal declares repealed.
    rows = []
    for r in laws:
        k = _plain(r["title"], "mn")
        full = A._size(r) * 3 >= largest[k]
        rows.append(Row(r["title"], rank=(full, int(r["id"]) if full else 0, A._size(r)),
                        make=lambda r=r: doc(r), key=k))
    lists = [Row(r["title"], True, (int(r["id"]),), lambda r=r: doc(r))
             for r in A.load_catalogue() if str(r["id"]).isdigit()]
    return lambda name, under: lists if under else rows


def _th(ctx: Ctx):
    from . import adapter_thailand as A                             # noqa: PLC0415
    src = ctx.src("th_law_api")
    api = (src.get("api_base") or "").rstrip("/")
    if not api or not src.get("api_key") or not portal._allowed(
            f"{api}/dga-user-service-phase2/law", ctx.log):
        return lambda name, under: []
    headers = A.request_headers(src["api_key"])

    def rows(name: str, under: bool):
        found = A._search(ctx.client, api, headers, name, 1, ctx.log) or []
        laws: dict[str, list] = {}
        for score, fam in A.rank_families(found, [name]):
            laws.setdefault(A._same_law_key(A._title(A._principal(fam))), []).append((score, fam))
        out = []
        for group in laws.values():
            title = A._title(A._principal(group[0][1]))
            act = title.startswith(("พระราชบัญญัติ", "ประมวล", "พระราชกำหนด", "รัฐธรรมนูญ"))
            newest = max((int(y) for y in re.findall(r"\d{4}", title.translate(A._THAI_DIGITS))),
                         default=0)
            out.append(Row(title, False, (act, newest), lambda g=group: [d for d in [A.law_doc(
                ctx.client, api, headers, g, SCORE, ctx.economy, src.get("name", "law.go.th"),
                ctx.log)] if d]))
        return out
    return rows


def _ru(ctx: Ctx):
    from . import adapter_russia as A, adapter_russia_kremlin as B  # noqa: PLC0415
    from .adapter_regulator_listing import _Pacer                   # noqa: PLC0415
    from .fetch import seed_cache                                   # noqa: PLC0415
    src, second = ctx.src("ru_ips"), ctx.src("ru_kremlin")
    stand_in = B.should_run()[0]
    pacer = _Pacer(float(second.get("min_interval_s") or B._DEFAULT_INTERVAL))
    silent = [0]
    federal = None if stand_in else A._resolve_type_code(ctx.client, ctx.log)

    def ask(url: str, tries: int = 1):
        if silent[0] >= B.MAX_SILENT:
            return None
        resp = pacer.get(ctx.client, url, ctx.log, tries=tries)
        silent[0] = silent[0] + 1 if resp is None else 0
        return resp

    def is_statute(r: dict) -> bool:
        return A.is_principal(r) or r["designation"].lower().startswith("закон")

    def from_ips(r) -> list[DiscoveredDoc]:
        url = A._current_body_url(ctx.client, r, ctx.log)
        return (ctx.doc(url, r["subject"] or r["designation"], src,
                        law_number=r["designation"] or None)
                if A._seed_body(ctx.client, url, ctx.log) else [])

    def from_bank(copies) -> list[DiscoveredDoc]:
        best, _gone = B.newest_copy(ask, copies)
        if best is None:
            return []
        edition, url, html = best
        seed_cache(url, B.restore_article_numbers(html).encode("utf-8"),
                   "text/html; charset=utf-8", log=lambda _m: None)
        out = ctx.doc(url, copies[0]["subject"] or copies[0]["designation"], second,
                      law_number=copies[0]["designation"] or None, amendment_date=edition or None)
        out[0].text_current_to = edition or None
        portal.ledger().stood_in[B.STANDS_IN_FOR] = urllib.parse.urlsplit(B.BASE).hostname
        return out

    def rows(name: str, under: bool):
        if under:
            return []
        code = "кодекс" in name.lower()
        # A statute from before 1994 is a "Закон Российской Федерации", which the search files
        # under another type than a Federal Law; it is asked for when no Federal Law answers.
        for first in (True, False):
            out = found(name, code, first)
            if code or any(fit(name, r.title, "ru") for r in out):
                break
        return out

    def found(name: str, code: bool, federal_only: bool) -> list[Row]:
        out = []
        if stand_in:
            kind = B.CODE if code else B.FEDERAL_LAW if federal_only else ""
            resp = ask(B.search_url(name, in_title=True, kind=kind))
            twins: dict[str, list[dict]] = {}
            for r in B.parse_rows(resp.text) if resp is not None else []:
                if not code and not is_statute(r):
                    continue
                twins.setdefault(r["designation"], []).append(r)
            for copies in twins.values():
                out.append(Row(copies[0]["subject"] or copies[0]["designation"],
                               rank=(_year(copies[0]["designation"].replace(".", " ")),),
                               make=lambda c=copies: from_bank(c)))
            return out
        resp = portal.portal_get(ctx.client, A._list_url(
            name, sort=A.SORT_OLDEST, type_code=federal if federal_only and not code else None), ctx.log, tries=2)
        for r in A.parse_rows(resp.content.decode(A.ENCODING, "replace")) if resp else []:
            if A.in_force(r) and (code or is_statute(r)):
                out.append(Row(r["subject"] or r["designation"], rank=(_year(
                    r["designation"].replace(".", " ")),), make=lambda r=r: from_ips(r)))
        return out
    return rows


#: BPK files the rules of every regency under the same words; they are never the national law.
_REGIONAL = re.compile(r"daerah|bupati|gubernur|wal\w*\s*kota|qanun|\bdesa\b|kabupaten|provinsi", re.I)
_ID_STATUTES = (8, 9)


def _id(ctx: Ctx):
    from . import adapter_indonesia as A, scrapling_fetch           # noqa: PLC0415
    src = ctx.src("id_bpk")
    if not scrapling_fetch.available():
        return lambda name, under: []

    silent = [0]

    def rows(name: str, under: bool):
        found, ok = A.search_twice(src.get("base_url") or A._BASE, name, ctx.log,
                                   jenis=() if under else _ID_STATUTES,
                                   again=silent[0] < A._STILL_REFUSING)
        silent[0] = 0 if ok else silent[0] + 1
        if not ok:
            ctx.log(f"{TAG} ID: the search for {name!r} was not answered in full")
        out = []
        for url, title in found:
            head, _, about = title.partition(" — ")
            if about and not _REGIONAL.search(head):
                out.append(Row(about, under, (A._year(title),),
                               lambda u=url, t=title: ctx.doc(u, t, src), key=title))
        return out
    return rows


def _in(ctx: Ctx):
    from . import adapter_india as A                                # noqa: PLC0415
    src = ctx.src("in_dspace")

    def sections(act: str) -> list[DiscoveredDoc]:
        asked = f"{A.API}/act/{urllib.parse.quote(act)}"
        state = A._run_state(ctx.client)
        if act in state["docs"]:
            return state["docs"][act]
        try:
            items = A.act_sections(ctx.client, act, log=ctx.log)
        except Exception as exc:                 # noqa: BLE001 — one dead Act is not fatal
            portal.law_asked(asked, lost=True)
            ctx.log(f"{TAG} India Code: {act!r} not received ({type(exc).__name__})")
            return []
        portal.law_asked(asked, lost=False)
        pairs = [(i, d) for i in items if (d := A._doc(i, src, ctx.economy, SCORE)) is not None]
        A._seed(pairs, ctx.log)
        state["docs"][act] = [d for _, d in pairs]
        return state["docs"][act]

    def rows(name: str, under: bool):
        if under:
            return []
        try:
            _, items = A._objects(A._get(
                ctx.client, "/discover/search/objects", dsoType="item", size=A.PAGE_SIZE,
                query=f'{A.SECTION_SCOPE} AND {A.ACT_NAME_FIELD}:"{name}"'))
        except Exception as exc:                 # noqa: BLE001
            ctx.log(f"{TAG} India Code: {name!r} not answered ({type(exc).__name__})")
            return []
        acts = {A.act_name(i) for i in items if A.is_in_force(i) and A.is_central(i)}
        return [Row(a, rank=(_year(a),), make=lambda a=a: sections(a)) for a in sorted(acts) if a]
    return rows


def _cn(ctx: Ctx):
    statutes, regulations = ctx.lists or _cn_lists(ctx)
    printed = _cn_printed()

    def rows(name: str, under: bool):
        # An old print is taken only where neither list holds the law, and says what it is.
        pool = [(2, r) for r in (regulations if under else statutes)] + [
            (1, r) for r in printed if under or r[1].endswith("法")]
        return [Row(t, under, (order, date), lambda u=u, t=t, d=date, order=order: doc(
                    u, t, d, order == 1)) for order, (u, t, date) in pool]

    def doc(url: str, title: str, date: str, old_print: bool) -> list[DiscoveredDoc]:
        out = ctx.doc(url, title, {"name": _host(url)}, law_name=title,
                      amendment_date=None if old_print else date or None)
        if old_print and not title.endswith(("办法", "规定", "细则")):
            out[0].validity_note = (f"Text as printed in the State Council Gazette of {date[:4]}; "
                                    "the lists of current texts do not hold this law, so later "
                                    "amendments may be missing.")
        return out
    return rows


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc


#: A statute's own text in the NPC list, "(adopted / revised on …)" behind the name or not.
_STATUTE = re.compile(r"(中华人民共和国[^（(《]{1,30}法)(?:[（(][^（()）]*(?:通过|修订|修正)[)）])?$")


def _cn_lists(ctx: Ctx) -> tuple[list, list]:
    """(laws, regulations), each [url, title, date], present wording only."""
    from . import adapter_cn_gazette as G, adapter_cn_listing as L, adapter_cn_regulations as R
    from .adapter_regulator_listing import _Pacer                   # noqa: PLC0415
    src = next((s for s in ctx.sources if "npc.gov.cn" in str(s.get("listing_url"))), None)
    laws: list = []
    if src:
        state = G._load(L._ROWS_FILE)
        own = state.setdefault(src["listing_url"], {})
        import time                                                 # noqa: PLC0415
        end = time.monotonic() + L._WALK_BUDGET_S
        L.walk(_Pacer(G._MIN_INTERVAL_S), ctx.client, src, own, ctx.log,
               lambda: time.monotonic() > end)
        G._save(L._ROWS_FILE, state)
        laws = [[u, m.group(1), d] for u, t, d in own.get("rows") or [] if (m := _STATUTE.match(t))]
    return laws, R.rows(ctx.client, ctx.log)


def _cn_printed() -> list:
    """Rules of ministries as the Gazette printed them; the date orders later prints first."""
    from . import adapter_cn_gazette as G                           # noqa: PLC0415
    out = []
    for entries in (G._load(G._ISSUE_CACHE) or {}).values():
        for url, name in G._named(entries):
            y, n = G._printed_order(url)
            out.append([url, name, f"{y:04d}-{n:09d}"])
    return out


def _listed(ctx: Ctx):
    """Laos and Timor-Leste: the gazette's whole index, which the ordinary search read (and the
    run keeps) before it was cut. Laos lists about ninety pages, of which that search reads 20."""
    from . import adapter_laos, adapter_timor                       # noqa: PLC0415
    search, more = ((adapter_laos.search_la_gazette, {"max_pages": 120})
                    if ctx.economy.value == "LA" else (adapter_timor.search_tl_gazette, {}))
    src = ctx.src("la_gazette", "tl_gazette")
    docs = search(ctx.client, {**src, **more}, "", ctx.economy, [], lambda _m: None)

    def doc(d) -> list[DiscoveredDoc]:
        d.relevance_score = SCORE
        return [d]
    rows = [Row(d.title, rank=(_year(d.title), -n), make=lambda d=d: doc(d))
            for n, d in enumerate(docs)]             # both lists run from new to old
    return lambda name, under: [] if under else rows


_PORTALS = {"SG": _sg, "AU": _au, "MY": _my, "MN": _mn, "TH": _th, "RU": _ru, "ID": _id,
            "IN": _in, "CN": _cn, "LA": _listed, "TL": _listed}


# ── choosing ────────────────────────────────────────────────────────────────────────────────

def ranked(names: list[str], rows_of: Callable, under: bool, lang: str) -> list[Row]:
    """The laws that answer to one of `names`, best first."""
    best: dict[int, tuple] = {}
    kept: dict[int, Row] = {}
    for name in names:
        for r in rows_of(name, under):
            f = fit(name, r.title, lang)
            if not f:
                continue
            k = id(r)
            if k not in best or (f, r.rank) > best[k]:
                best[k], kept[k] = (f, r.rank), r
    return [kept[k] for k in sorted(best, key=lambda k: best[k], reverse=True)]


def add(economy: Economy, sources: list[dict], indicators, kept: list[DiscoveredDoc],
        client, log: Log) -> list[DiscoveredDoc]:
    """`kept`, then the principal law of each kind these indicators need, where it is missing.

    This step only adds: a portal that fails here is logged as an error, and the run goes on with
    what the ordinary search found."""
    ctx = Ctx(client, economy, sources, log)
    if economy.value not in _PORTALS:
        return kept
    ids = [i.indicator_id for i in indicators]
    try:
        if economy.value == "CN":
            ctx.lists = _cn_lists(ctx)
            kept = current_texts(kept, ctx.lists, log)
        rows_of = _PORTALS[economy.value](ctx)
    except Exception as exc:                         # noqa: BLE001
        log(f"[error] {TAG} {economy.value}: the list of laws was not read "
            f"({type(exc).__name__}: {exc}); no law was looked up by kind")
        return kept
    have = {d.source_url: d for d in kept}
    added, missing, asked = 0, [], set()
    for kind, wanted in K.kinds_of(ids).items():
        found = False
        for lang in K.TITLE_LANGS[economy.value]:
            for under, names in K.groups(kind, lang):
                if (under, tuple(names)) in asked:
                    continue
                asked.add((under, tuple(names)))
                # The second and third are asked only when the one before has no text to give.
                try:
                    best = ranked(names, rows_of, under, lang)[:3]
                except Exception as exc:             # noqa: BLE001
                    log(f"[error] {TAG} {kind}: not looked up ({type(exc).__name__}: {exc})")
                    continue
                for row in best:
                    try:
                        got = row.make()
                    except Exception as exc:         # noqa: BLE001
                        log(f"[error] {TAG} {row.title[:80]}: not received "
                            f"({type(exc).__name__}: {exc})")
                        continue
                    if not got:
                        continue
                    found = True
                    new = 0
                    for d in got:
                        prev = have.get(d.source_url)
                        if prev is None:
                            have[d.source_url] = d
                            kept.append(d)
                            new += 1
                        per_indicator.attribute(prev or d, per_indicator.Term(
                            f"kind of law: {kind}", tuple(wanted)))
                    added += bool(new)
                    log(f"{TAG} {kind}: {row.title[:90]}" + ("" if new else " (already found)"))
                    break
        if not found:
            missing.append(kind)
    log(f"{TAG} {economy.value}: {added} law(s) added for {len(ids)} indicator(s)"
        + (f"; no law by that name in the portal's list: {', '.join(missing)}" if missing else ""))
    return kept


def current_texts(kept: list[DiscoveredDoc], lists: tuple[list, list], log: Log
                  ) -> list[DiscoveredDoc]:
    """China: every law found in an old print is read in its present wording instead. Pure."""
    newest: dict[str, tuple[str, str, str]] = {}
    for url, title, date in [*lists[0], *lists[1]]:
        k = subject(title, "zh")
        if k not in newest or date > newest[k][2]:
            newest[k] = (url, title, date)
    out: list[DiscoveredDoc] = []
    seen: dict[str, DiscoveredDoc] = {}
    changed = 0
    for d in kept:
        now = newest.get(subject(d.law_name or d.title, "zh"))
        if now and d.source_url != now[0]:
            changed += 1
            d = d.model_copy(update={
                "source_url": now[0], "doc_id": portal.doc_id(d.economy.value, now[0]),
                "title": now[1], "law_name": now[1], "amendment_date": now[2] or None,
                "portal": _host(now[0]), "fmt": DocFormat.HTML, "local_path": None})
        if d.source_url in seen:
            per_indicator.merge_attribution(seen[d.source_url], d)
            continue
        seen[d.source_url] = d
        out.append(d)
    if changed:
        log(f"{TAG} CN: {changed} law(s) read in their present wording instead of an older print")
    return out
