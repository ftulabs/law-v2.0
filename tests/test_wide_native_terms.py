"""Native search vocabulary of pillars 1-5 and 8-12 (`query_terms_wide_i18n.py`).

Three things are held here: the table is complete and well formed; a run over another pillar
searches and ranks with that pillar's own words in every lane; and a pillar 6-7 run is exactly
what it was before the table existed. "Before" is `fixtures/p67_vocabulary_before.json`, written
from commit 8a03726 with `python tests/test_wide_native_terms.py --write` (hashes only).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.pipeline import (adapter_china, adapter_cn_gazette, adapter_indonesia,  # noqa: E402
                              adapter_regulator_listing, adapter_russia, adapter_thailand,
                              cn_term_screen, discovery, per_indicator, portal)
from backend.config import settings  # noqa: E402
from backend.rdtii import title_terms  # noqa: E402
from backend.rdtii.indicators import get_indicators  # noqa: E402
from backend.rdtii.indicators_wide import INDICATORS_WIDE  # noqa: E402
from backend.rdtii.query_terms_i18n import NATIVE_QUERY_TERMS, native_terms  # noqa: E402
from backend.rdtii.query_terms_wide_i18n import (TOPIC_TERMS,  # noqa: E402
                                                 WIDE_NATIVE_QUERY_TERMS)
from backend.schemas import Economy  # noqa: E402

BEFORE = Path(__file__).parent / "fixtures" / "p67_vocabulary_before.json"
ECONOMIES = ["SG", "AU", "MY", "CN", "IN", "ID", "LA", "MN", "RU", "TH", "TL"]
#: One title per language, a pillar 6-7 subject and another subject.
TITLES = ["Personal Data Protection Act 2012", "Patents Act 1994", "数据出境安全评估办法",
          "中华人民共和国专利法", "พระราชบัญญัติคุ้มครองข้อมูลส่วนบุคคล", "พระราชบัญญัติสิทธิบัตร",
          "О персональных данных", "О защите прав потребителей", "Pelindungan Data Pribadi",
          "Pemerintahan Kabupaten Bogor", "Protecção de dados pessoais", "Código Aduaneiro"]


class _Patch:
    """`monkeypatch` for the command line, where pytest is not running."""
    def __init__(self):
        self.undo = []

    def setattr(self, obj, name, value):
        self.undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def close(self):
        for obj, name, value in reversed(self.undo):
            setattr(obj, name, value)


def dispatched(patch, economy: str, pillar) -> list:
    """Every call `discover_live` makes to a lane, with the network replaced by a recorder."""
    calls: list = []

    def lane(client, src, query, econ, indicators, log=None):
        calls.append((src.get("adapter"), query, dict(src), [i.indicator_id for i in indicators]))
        return []

    def web(econ, pil, max_docs, **kw):
        kw.pop("log", None)
        terms = [(t.text, list(t.indicators)) for t in (kw.pop("terms", None) or [])]
        calls.append(("websearch", kw.pop("queries", None), kw, terms))
        return []

    patch.setattr(discovery, "_ADAPTERS", {})
    patch.setattr(portal, "get_adapter", lambda name: lane)
    patch.setattr(discovery, "discover_websearch", web)
    discovery.discover_live(Economy(economy), pillar, log=lambda *a, **k: None)
    return calls


def vocabulary(patch, economy: str, pillar) -> dict:
    """What a run of this economy and pillar searches and ranks with, lane by lane."""
    inds = get_indicators(pillar)
    calls = dispatched(patch, economy, pillar)
    out = {
        "dispatch": calls,
        "native_terms": [native_terms(i.indicator_id, economy) for i in inds],
        "title_relevance": [portal.title_relevance(t, inds, economy=economy) for t in TITLES],
        "name_fragments": title_terms.name_fragments(inds),
    }
    for n, (adapter, query, src, _) in enumerate(calls):
        def terms(got):
            return [(t.text, list(t.indicators)) for t in got]
        if adapter == "cn_portal":
            out[f"search:{n}"] = terms(adapter_china._search_terms(query, src, inds))
            out[f"screen:{n}"] = [repr(t) for t in adapter_china._screen_terms(src, inds)]
        elif adapter == "id_bpk":
            out[f"search:{n}"] = terms(adapter_indonesia._search_terms(query, src, inds))
        elif adapter == "ru_ips":
            out[f"search:{n}"] = terms(adapter_russia._queries(src, inds, query))
        elif adapter in ("regulator_listing", "in_subordinate", "au_instruments"):
            out[f"screen:{n}"] = [repr(t) for t in adapter_regulator_listing.indicator_terms(
                src, inds, economy=economy)]
    if economy == "CN":
        out["cn_relevance"] = [adapter_china._relevance("search", t, inds) for t in TITLES]
        out["cn_gazette"] = adapter_cn_gazette._pillars(inds)
    if economy == "TH":
        out["th_pillars"] = adapter_thailand._pillars(inds)
    return out


def digests(patch) -> dict:
    out = {}
    for economy in ECONOMIES:
        for pillar in (6, 7, None):                    # None is the nine indicators of 6 and 7
            for key, value in vocabulary(patch, economy, pillar).items():
                blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
                out[f"{economy}/P{pillar or '6+7'}/{key}"] = hashlib.sha256(
                    blob.encode("utf-8")).hexdigest()[:16]
    return out


def test_pillars_6_and_7_are_exactly_as_before(monkeypatch):
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    after = digests(monkeypatch)
    assert after.keys() == before.keys()
    assert [k for k in before if before[k] != after[k]] == []

# ── the table ───────────────────────────────────────────────────────────────────────────────
WIDE = [i for i in INDICATORS_WIDE if i.pillar not in (6, 7)]
LANGS = {"zh": "CN", "mn": "MN", "th": "TH", "ru": "RU", "id": "ID", "pt": "TL"}
OTHER_PILLARS = [1, 2, 3, 4, 5, 8, 9, 10, 11, 12]


@pytest.mark.parametrize("lang", LANGS)
def test_every_indicator_of_the_other_pillars_has_terms(lang):
    table = WIDE_NATIVE_QUERY_TERMS[lang]
    assert len(WIDE) == 52
    assert set(table) == {i.indicator_id for i in WIDE}
    for iid, terms in table.items():
        assert 4 <= len(terms) <= 9, (iid, len(terms))
        assert len(terms) == len(set(terms)) and all(t == t.strip() and t for t in terms), iid
        for topic in terms[:TOPIC_TERMS]:          # short enough to stand in a law's title
            assert len(topic.split()) <= 5 and len(topic) <= 48, (iid, topic)


@pytest.mark.parametrize("lang,script", [("zh", "\u4e00-\u9fff"), ("th", "\u0e00-\u0e7f"),
                                         ("ru", "\u0400-\u04ff"), ("mn", "\u0400-\u04ff")])
def test_terms_are_written_in_the_script_of_the_law(lang, script):
    for iid, terms in WIDE_NATIVE_QUERY_TERMS[lang].items():
        assert all(re.search(f"[{script}]", t) for t in terms), iid
        assert not any(re.search("[A-Za-z]", t) for t in terms), iid


def test_no_term_is_a_law_number():
    for table in WIDE_NATIVE_QUERY_TERMS.values():
        for iid, terms in table.items():
            assert not any(re.search(r"\d+[/-]\w|\b(?:19|20)\d\d\b", t) for t in terms), iid


def test_the_table_of_pillars_6_and_7_is_not_touched():
    for table in NATIVE_QUERY_TERMS.values():
        assert all(re.match(r"P[67]-", iid) for iid in table)


# ── each lane uses the run's own pillar ─────────────────────────────────────────────────────
def _own(economy: str, pillar: int) -> set[str]:
    return {t for i in get_indicators(pillar) for t in native_terms(i.indicator_id, economy)}


@pytest.mark.parametrize("pillar", OTHER_PILLARS)
@pytest.mark.parametrize("economy", ["CN", "MN", "TH", "RU", "ID", "TL"])
def test_a_run_of_another_pillar_reaches_every_lane_with_its_own_terms(monkeypatch, economy, pillar):
    inds, own = get_indicators(pillar), _own(economy, pillar)
    assert own
    for adapter, query, src, _ in dispatched(monkeypatch, economy, pillar):
        if adapter == "websearch":
            continue
        assert query in own, (adapter, query)
        got = [t for t in per_indicator.pick_terms(src, inds, query)]
        assert {t.text for t in got} <= own, adapter
        assert {i for t in got for i in t.indicators} == {i.indicator_id for i in inds}


@pytest.mark.parametrize("economy", ["SG", "AU", "MY", "IN"])
def test_an_english_economy_keeps_its_sources_and_searches_the_pillar_in_english(monkeypatch, economy):
    by_name = {s["name"]: s for s in discovery.load_sources() if s["economy"] == economy}
    english = set()
    for adapter, query, src, _ in dispatched(monkeypatch, economy, 4):
        if adapter != "websearch":
            assert src == by_name[src["name"]]
            english.add(query)
    assert any(re.search("copyright|patent|trade secret", str(q), re.I) for q in english), english


def test_titles_are_ranked_with_the_words_of_the_pillar_that_runs():
    def score(title, pillar, economy):
        return portal.title_relevance(title, get_indicators(pillar), economy=economy)
    for economy, patents, privacy in (
            ("CN", "中华人民共和国专利法", "个人信息保护法"),
            ("TH", "พระราชบัญญัติสิทธิบัตร", "พระราชบัญญัติคุ้มครองข้อมูลส่วนบุคคล"),
            ("RU", "О патентных поверенных", "О персональных данных"),
            ("ID", "Undang-Undang tentang Paten", "Pelindungan Data Pribadi"),
            ("SG", "Patents Act 1994", "Personal Data Protection Act 2012")):
        assert score(patents, 4, economy) > score(privacy, 4, economy) == 0, economy
        assert score(privacy, 7, economy) > 0, economy
    assert score("Codigo Aduaneiro", 10, "TL") > 0
    # "paten" (patent) is inside "kabupaten" (regency): a short word must start a word
    assert score("Pemerintahan Kabupaten Bogor", 4, "ID") == 0


def test_the_thai_portal_is_asked_for_the_pillar_that_runs():
    titles, body = adapter_thailand._vocabulary(get_indicators(4))
    assert "สิทธิบัตร" in titles and "ข้อมูลส่วนบุคคล" not in titles
    assert body and set(titles + body) <= _own("TH", 4)
    six, _ = adapter_thailand._vocabulary(get_indicators(6))
    assert six == list(adapter_thailand._TITLE_TERMS[6])


def test_retrieval_puts_the_article_with_the_native_wording_first():
    from backend.pipeline import retrieval
    from backend.schemas import Provision
    texts = ["国家保护环境，防治污染。", "对侵犯商业秘密的，权利人可以请求赔偿损失。", "本法自公布之日起施行。"]
    made = [Provision(provision_id=str(n), doc_id="d", economy=Economy.CN, law_name="x",
                      article_section=f"第{n}条", verbatim_snippet=t, source_url="https://e.cn/x")
            for n, t in enumerate(texts)]
    ind = next(i for i in WIDE if i.indicator_id == "4.1")
    assert retrieval._phrase_bonus(ind, made, native_terms("4.1", "CN"))[1] > 0
    assert retrieval._phrase_bonus(ind, made, [])[1] == 0


def test_the_switch_puts_the_other_pillars_back(monkeypatch):
    monkeypatch.setattr(settings, "native_terms_other_pillars", False)
    inds = get_indicators(4)
    assert native_terms("4.1", "CN") == [] and title_terms.name_fragments(inds) == []
    src = {"adapter": "id_bpk"}
    assert per_indicator.with_native_terms(src, "ID", inds) is src


# ── China: gazette and listings ─────────────────────────────────────────────────────────────
@pytest.fixture
def store(monkeypatch):
    """The lane's files, kept in memory."""
    files: dict = {}
    monkeypatch.setattr(adapter_cn_gazette, "_load",
                        lambda n: json.loads(json.dumps(files.get(n, {}))))
    monkeypatch.setattr(adapter_cn_gazette, "_save", lambda n, d: files.__setitem__(n, d))
    monkeypatch.setattr(adapter_cn_gazette, "_fetch_cache_text", lambda url: None)
    monkeypatch.setattr(adapter_regulator_listing, "_seed", lambda *a: None)
    return files


class _Pages:
    """A pacer whose site is a dictionary."""
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, client, url, log, **kw):
        self.asked.append(url)
        page = self.pages.get(url)
        return None if page is None else types.SimpleNamespace(text=page, content=page.encode())


GAZETTE = [(2020, "https://g/1", "专利代理条例"), (2019, "https://g/2", "个人信息出境安全评估办法"),
           (2018, "https://g/3", "专利代理条例")]


def test_the_gazette_returns_the_pillar_that_runs_and_reads_each_text_once(store):
    page = "<p>第一条 专利权的期限为二十年，侵犯商业秘密的依法赔偿。</p>"
    pages = _Pages({"https://g/1": page, "https://g/2": page, "https://g/3": page})

    def run(late=lambda: False):
        return cn_term_screen.gazette(None, pages, GAZETTE, {}, Economy.CN, get_indicators(4),
                                      "gazette", late, lambda *_: None)
    docs = run()
    assert [d.source_url for d in docs] == ["https://g/1"]          # newest print, own pillar
    assert "4.3" in docs[0].found_by_indicators and "4.1" in docs[0].found_by_indicators
    assert pages.asked == ["https://g/1"]
    run()
    assert pages.asked == ["https://g/1"]                           # kept on disk
    store.clear()
    assert [d.source_url for d in run(lambda: True)] == ["https://g/1"]   # no time: its title counts


def test_a_covering_letter_counts_only_when_it_prints_the_instrument(store):
    rows = [["https://l/1", "关于印发《专利保护规定》的通知", "2020-01-01"],
            ["https://l/2", "关于印发《专利收费办法》的通知", "2020-01-02"]]
    articles = "".join(f"<p>第{n}条 专利侵权的处理。</p>" for n in "一二三四五六七八")
    pages = _Pages({"https://l/1": articles, "https://l/2": "<p>请遵照执行专利规定。</p>"})
    docs = cn_term_screen.listing(None, pages, rows, True, {}, Economy.CN, get_indicators(4),
                                  "library", lambda: False, lambda *_: None)
    assert [d.law_name for d in docs] == ["专利保护规定"]


def test_the_by_subject_lane_leaves_other_pillars_to_the_gazette_lane(store):
    assert adapter_cn_gazette.search_cn_gazette_subject(
        None, {}, "", Economy.CN, get_indicators(4), lambda *_: None) == []


if __name__ == "__main__" and "--write" in sys.argv:
    patch = _Patch()
    data = digests(patch)
    patch.close()
    BEFORE.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(len(data), "entries")
