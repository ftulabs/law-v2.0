"""L4 — candidate selection: THE RETRIEVAL SEAM (docs/precompute-corpus.md §7.6).

From an economy's stored provisions (L3) and a list of indicator ids to the provision ids
that would be sent to the grader for each indicator. Pure in the sense the design doc asks
for: no LLM, no network, no portal, deterministic for a fixed corpus + selector. The only
side effects are the retrieval layer's own disk caches (embeddings, cross-encoder scores),
which change nothing but the clock.

It does NOT re-implement ranking. It calls the shipped selection path unchanged —
`mapping._diverse_shortlist` over `retrieval.retrieve` (BM25 + dense MiniLM + cross-encoder,
`hybrid_alpha`, `retrieve_per_law_k`, `dense_recall_extra`) — with the shortlist depth the
shipped per-economy budget gives (`retrieval_budget.shortlist_size`, which reads
`data/retrieval_budget.json`), or grade-all below `grade_all_max_provisions`. A selection is
therefore exactly the shortlist a live run would grade if its document set were the whole
stored catalogue.

Versioning. Every stored selection carries `SELECTOR_VERSION` and a fingerprint of the
parameters that decide its output (alpha, per-law k, models, CE pool …) and of the corpus it
ran on. Change any of them and the next `select` writes NEW rows beside the old ones, so two
selectors (or two parameter sets) can be compared on identical laws; re-running with nothing
changed is a no-op lookup.

Copies (v2). The store holds one document per URL, and a regulator re-publishes the Act it
administers, so one section could take several shortlist places. `@v2` ranks one canonical copy
per text (`collapse_duplicates`); the others are kept as aliases (`corpus_alias`, and "aliases"
in the result), so a citation to any of the copies resolves to the ranked one (`resolve`).
`selector="v1"`, `--selector v1` or `CORPUS_SELECTOR=v1` select without it.

Incremental by construction, through the caches that already exist: after laws are added,
BM25 is rebuilt (seconds), only the new provisions' embeddings are computed (the disk cache is
keyed by the embedded text), and only new entrants to the cross-encoder pool are scored (that
cache is keyed by query + text). Nothing here is recomputed for a provision whose text did not
change.

Works for any indicator id `rdtii.get_indicator` knows, i.e. all twelve pillars
(`indicators_wide`), although only pillars 6–7 have a measured budget/parameters.

    python -m backend.corpus.cli select --economy MY            # pillars 6+7
    python -m backend.corpus.cli select --economy MY --pillar 6
    python -m backend.corpus.cli select --economy MY --k-mult 2 # 2x the shipped budget
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass

from sqlalchemy import Column, Float, Integer, String, Table, Text, select

from ..storage.engine import get_engine, metadata

#: Bump when the SELECTION LOGIC changes (not when a parameter does — parameters are in the
#: fingerprint). Rows tagged with an older version stay in the table for A/B comparison.
SELECTOR_V1 = "hybrid-bm25+dense+ce@v1"      # every stored provision is ranked
SELECTOR_V2 = "hybrid-bm25+dense+ce@v2"      # one copy of each text is ranked, the rest are aliases
SELECTORS = {"v1": SELECTOR_V1, "v2": SELECTOR_V2, SELECTOR_V1: SELECTOR_V1, SELECTOR_V2: SELECTOR_V2}
SELECTOR_VERSION = SELECTOR_V2               # what runs unless the caller or the env says otherwise

# ── L4 tables (new; created on first use, the existing tables are untouched) ──
corpus_selection = Table(
    "corpus_selection", metadata,
    Column("selection_id", String, primary_key=True),
    Column("economy", String, index=True),
    Column("indicator_id", String, index=True),
    Column("selector_version", String, index=True),
    Column("params_key", String),         # sha1 of the parameters that decide the output
    Column("corpus_key", String),         # sha1 of the indexed provision texts
    Column("k", Integer),                 # shortlist depth asked for
    Column("k_note", Text),               # why that depth (the budget's own one-line reason)
    Column("n_provisions", Integer),
    Column("n_candidates", Integer),
    Column("params_json", Text),
    Column("seconds", Float),
    Column("created_at", String),
)
corpus_candidate = Table(
    "corpus_candidate", metadata,
    Column("selection_id", String, primary_key=True),
    Column("provision_id", String, primary_key=True),
    Column("rank", Integer),
    Column("score", Float),
)

# Copies left out of a @v2 ranking. Keyed by the corpus, not by the selection: which copies are
# collapsed depends on the stored texts only, so every indicator and every k share these rows.
corpus_alias = Table(
    "corpus_alias", metadata,
    Column("corpus_key", String, primary_key=True),
    Column("provision_id", String, primary_key=True),   # the copy
    Column("economy", String, index=True),
    Column("canonical_id", String, index=True),         # the provision ranked in its place
)


@dataclass(frozen=True)
class Candidate:
    provision_id: str
    rank: int
    score: float


def init() -> None:
    metadata.create_all(get_engine(), tables=[corpus_selection, corpus_candidate, corpus_alias])


# ─────────────────────────── parameters ───────────────────────────
def resolve_selector(selector: str | None = None) -> str:
    """Full version string for "v1" / "v2" / a full string; None → env CORPUS_SELECTOR → default."""
    name = selector or os.environ.get("CORPUS_SELECTOR") or SELECTOR_VERSION
    if name not in SELECTORS:
        raise ValueError(f"unknown selector {name!r} (known: v1, v2)")
    return SELECTORS[name]


def selector_params(selector: str | None = None) -> dict:
    """Every setting that can change which provisions are selected. Read, never set."""
    from ..config import settings
    return {
        "selector_version": resolve_selector(selector),
        "hybrid_alpha": settings.hybrid_alpha,
        "retrieve_per_law_k": settings.retrieve_per_law_k,
        "dense_recall_extra": settings.dense_recall_extra,
        "dense_recall_floor": settings.dense_recall_floor,
        "dense_retrieval": settings.dense_retrieval,
        "dense_concept_gate": settings.dense_concept_gate,
        "embed_model": settings.embed_model,
        "cross_encoder": settings.cross_encoder,
        "cross_encoder_model": settings.cross_encoder_model,
        "cross_encoder_model_multilingual": settings.cross_encoder_model_multilingual,
        "cross_encoder_multilingual_enabled": settings.cross_encoder_multilingual_enabled,
        "cross_encoder_pool_mult": settings.cross_encoder_pool_mult,
        "grade_all_max_provisions": settings.grade_all_max_provisions,
    }


def params_key(params: dict | None = None) -> str:
    blob = json.dumps(params or selector_params(), sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def corpus_key(provisions) -> str:
    """Identity of the indexed text — the same key retrieval's BM25 cache uses."""
    from ..pipeline.retrieval import _corpus_key
    return _corpus_key(provisions)[:16]


def budget_k(economy: str, n: int, k_mult: float = 1.0) -> tuple[int, str]:
    """Shortlist depth for an n-provision corpus of `economy`: the shipped rule, unchanged
    at k_mult=1 (grade-all at or under `grade_all_max_provisions`, else the per-economy
    measured budget). k_mult scales the budget for reach experiments, never the shipped run."""
    from ..config import settings
    from ..pipeline import retrieval_budget
    if n <= settings.grade_all_max_provisions:
        return n, f"grade-all ({n} <= {settings.grade_all_max_provisions} provisions)"
    k, why = retrieval_budget.shortlist_size(economy, n, 5)
    if k_mult != 1.0:
        k2 = min(n, max(1, int(round(k * k_mult))))
        return k2, f"{k_mult:g}x shipped budget ({k}) = {k2}; shipped: {why}"
    return k, why


# ─────────────────────────── copies (v2) ───────────────────────────
#: A shorter text ("Section 12. (Deleted by Act A1234)") says nothing about being a copy.
MIN_COPY_CHARS = 40
#: Two principal Acts are one instrument from this share of the shorter one's text.
SAME_INSTRUMENT = 0.6
_COLLECTION_RANK = {"act": 0, "regulation": 1, "code_of_practice": 2, "standard": 3,
                    "guidance": 4, "amendment": 5}


def normalise_text(text: str) -> str:
    """Case, spacing, line breaks and punctuation are the PDF's; the words are the law's."""
    return re.sub(r"[\W_]+", " ", (text or "").casefold()).strip()


def document_facts(version_ids) -> dict[str, dict]:
    """{version_id: {portal, collection, title, law_id, current, official}} for stored versions.
    `official` = the portal publishes this economy's Acts (it has a catalogue of them), as
    opposed to a regulator re-publishing the one it administers."""
    from . import store
    store.init()                 # provisions handed in directly may come with an empty store
    want = set(version_ids)
    law, ver = store.corpus_law, store.corpus_version
    q = (select(ver.c.version_id, ver.c.law_id, ver.c.superseded_by, law.c.portal,
                law.c.collection, law.c.title, law.c.economy)
         .join(law, law.c.law_id == ver.c.law_id))

    def _r():
        with get_engine().connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]
    rows = _retry_read(_r)
    acts = {(r["economy"], r["portal"]) for r in rows if (r["collection"] or "").lower() == "act"}
    return {r["version_id"]: {
        "law_id": r["law_id"], "portal": r["portal"] or "", "title": r["title"] or "",
        "collection": (r["collection"] or "").lower(), "current": r["superseded_by"] is None,
        "official": (r["economy"], r["portal"]) in acts} for r in rows if r["version_id"] in want}


def collapse_duplicates(provisions: list, facts: dict[str, dict]) -> tuple[list, dict[str, str]]:
    """(the provisions to rank, {copy's provision_id: canonical provision_id}).

    A copy is the same words (`normalise_text`) in ANOTHER stored document. Which one stays:
      1. the current version before a superseded one;
      2. the official legislation portal before a regulator's re-publication;
      3. the principal Act before the amending Act that inserted the words;
      4. the smaller provision_id, so the choice never depends on row order.

    Two different principal Acts are never collapsed into each other, although Malaysia drafts
    them alike (the Financial Services Act 2013 and the Islamic Financial Services Act 2013
    share whole sections): each is law in its own right and is cited by its own name. They count
    as one instrument only with the same title or `SAME_INSTRUMENT` of the shorter text.
    Repeats inside one document stay too: they are different provisions."""
    groups: dict[str, list] = {}
    size: dict[str, int] = {}
    for p in provisions:
        key = normalise_text(p.verbatim_snippet)
        size[p.doc_id] = size.get(p.doc_id, 0) + len(key)
        if len(key) >= MIN_COPY_CHARS:
            groups.setdefault(key, []).append(p)
    groups = {k: v for k, v in groups.items() if len({p.doc_id for p in v}) > 1}
    shared: dict[tuple[str, str], int] = {}
    for key, ps in groups.items():
        docs = sorted({p.doc_id for p in ps})
        for i, a in enumerate(docs):
            for b in docs[i + 1:]:
                shared[a, b] = shared.get((a, b), 0) + len(key)

    def fact(p, name, default):
        return facts.get(p.doc_id, {}).get(name, default)

    def order(p):
        return (not fact(p, "current", True), not fact(p, "official", False),
                _COLLECTION_RANK.get(fact(p, "collection", ""), 4), p.provision_id)

    def different_acts(a, b) -> bool:
        if fact(a, "collection", "") != "act" or fact(b, "collection", "") != "act":
            return False
        if fact(a, "law_id", a.doc_id) == fact(b, "law_id", b.doc_id):
            return False
        if normalise_text(fact(a, "title", "")) == normalise_text(fact(b, "title", "")):
            return False
        pair = tuple(sorted((a.doc_id, b.doc_id)))
        return shared.get(pair, 0) < SAME_INSTRUMENT * min(size[a.doc_id], size[b.doc_id])

    alias: dict[str, str] = {}
    for ps in groups.values():
        kept: list = []
        for p in sorted(ps, key=order):
            same = next((k for k in kept if k.doc_id != p.doc_id and not different_acts(k, p)), None)
            if same is None:
                kept.append(p)
            else:
                alias[p.provision_id] = same.provision_id
    return [p for p in provisions if p.provision_id not in alias], alias


def save_aliases(economy: str, corpus_key_: str, alias: dict[str, str]) -> None:
    from sqlalchemy import delete

    from .store import _retry_write
    rows = [{"corpus_key": corpus_key_, "provision_id": a, "economy": economy, "canonical_id": c}
            for a, c in sorted(alias.items())]

    def _w():
        with get_engine().begin() as c:
            c.execute(delete(corpus_alias).where(corpus_alias.c.corpus_key == corpus_key_))
            for i in range(0, len(rows), 500):
                c.execute(corpus_alias.insert(), rows[i:i + 500])
    _retry_write(_w, attempts=10)


def resolve(provision_id: str, corpus_key_: str) -> str:
    """The provision ranked in place of this one: itself, unless it is a copy. The key is the
    "corpus_key" of the selection the citation is checked against."""
    def _r():
        with get_engine().connect() as c:
            return c.execute(select(corpus_alias.c.canonical_id)
                             .where(corpus_alias.c.corpus_key == corpus_key_)
                             .where(corpus_alias.c.provision_id == provision_id)).fetchone()
    row = _retry_read(_r)
    return row[0] if row else provision_id


# ─────────────────────────── the pure function ───────────────────────────
def to_provisions(rows: list[dict], economy: str) -> list:
    """Store rows → `Provision`, SORTED by provision_id. Retrieval breaks score ties by input
    order and SQL returns rows in no promised order, so without the sort two selections over
    the same store could differ."""
    from ..schemas import Economy, Provision
    out = []
    for r in sorted(rows, key=lambda r: r["provision_id"]):
        out.append(Provision(
            provision_id=r["provision_id"], doc_id=r["version_id"], economy=Economy(economy),
            law_name=r.get("law_name") or "", law_number=r.get("law_number"),
            article_section=r.get("article_section") or "",
            verbatim_snippet=r.get("text") or "", source_url="",
            location_ref=r.get("location_ref"),
            char_span=(r.get("char_start") or 0, r.get("char_end") or 0)))
    return out


def select_candidates(provisions: list, indicator_ids, k: int,
                      per_law_k: int | None = None) -> dict[str, list[Candidate]]:
    """{indicator_id: ranked candidates} — the provisions the grader would see.

    `provisions` must already be in a deterministic order (`to_provisions` sorts). k >= the
    corpus size means grade-all: every provision, in retrieval order where it ranks and in
    input order after that. An indicator id `get_indicator` does not know selects nothing
    (an empty list, never an exception), so a caller iterating all pillars is not stopped by
    one undeclared id."""
    from ..config import settings
    from ..pipeline.mapping import _diverse_shortlist
    from ..rdtii import get_indicator
    per_law_k = settings.retrieve_per_law_k if per_law_k is None else per_law_k
    out: dict[str, list[Candidate]] = {}
    n = len(provisions)
    for ind in indicator_ids:
        if get_indicator(ind) is None or not provisions:
            out[ind] = []
            continue
        picked = _diverse_shortlist(ind, provisions, min(k, n), per_law_k, log=lambda _m: None)
        cands = [Candidate(r.provision.provision_id, i, float(r.score))
                 for i, r in enumerate(picked, 1)]
        if k >= n:                       # grade-all: the zero-score tail is graded too
            seen = {c.provision_id for c in cands}
            cands += [Candidate(p.provision_id, len(cands) + j, 0.0)
                      for j, p in enumerate((p for p in provisions
                                             if p.provision_id not in seen), 1)]
        out[ind] = cands
    return out


# ─────────────────────────── store-backed ───────────────────────────
def _retry_read(fn, attempts: int = 8, base_delay: float = 0.5):
    """A build may be writing the store while we read; SQLite readers in WAL mode are not
    normally blocked, but a checkpoint can still surface 'database is locked'."""
    from sqlalchemy.exc import OperationalError
    for attempt in range(attempts):
        try:
            return fn()
        except OperationalError as e:
            if "locked" not in str(e).lower() or attempt == attempts - 1:
                raise
            time.sleep(base_delay * (2 ** attempt))


def load_economy(economy: str, version_ids: list[str] | None = None) -> list:
    from . import store
    rows = _retry_read(lambda: store.load_provisions(economy, version_ids=version_ids))
    return to_provisions(rows, economy)


def indicator_ids_for(pillar: int | None) -> list[str]:
    from ..rdtii import get_indicators
    return [i.indicator_id for i in get_indicators(pillar)]


def selection_id(economy: str, indicator_id: str, k: int, pkey: str, ckey: str,
                 selector: str | None = None) -> str:
    blob = f"{economy}|{indicator_id}|{resolve_selector(selector)}|{pkey}|{ckey}|{k}"
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def stored_selection(sel_id: str) -> list[Candidate] | None:
    def _r():
        with get_engine().connect() as c:
            head = c.execute(select(corpus_selection.c.selection_id)
                             .where(corpus_selection.c.selection_id == sel_id)).fetchone()
            if head is None:
                return None
            rows = c.execute(select(corpus_candidate.c.provision_id, corpus_candidate.c.rank,
                                    corpus_candidate.c.score)
                             .where(corpus_candidate.c.selection_id == sel_id)).fetchall()
        return sorted((Candidate(r[0], r[1], r[2]) for r in rows), key=lambda c: c.rank)
    return _retry_read(_r)


def save_selection(head: dict, cands: list[Candidate]) -> None:
    from sqlalchemy import delete

    from .store import _retry_write, _upsert
    rows = [{"selection_id": head["selection_id"], "provision_id": c.provision_id,
             "rank": c.rank, "score": c.score} for c in cands]

    def _w():
        with get_engine().begin() as c:
            c.execute(delete(corpus_candidate)
                      .where(corpus_candidate.c.selection_id == head["selection_id"]))
            for i in range(0, len(rows), 500):
                c.execute(corpus_candidate.insert(), rows[i:i + 500])
            c.execute(_upsert(corpus_selection, head, ["selection_id"]))
    _retry_write(_w, attempts=10)


def select_economy(economy: str, indicator_ids: list[str] | None = None,
                   pillar: int | None = None, k: int | None = None, k_mult: float = 1.0,
                   provisions: list | None = None, store_result: bool = True,
                   log=print, selector: str | None = None) -> dict:
    """Run (or look up) the selection for every indicator of one economy.

    Returns {"economy", "k", "k_note", "n_provisions", "corpus_key", "params_key",
    "selector_version", "seconds", "cached": [ids reused], "candidates": {ind: [Candidate]},
    "aliases": {copy's provision_id: ranked provision_id}, "n_ranked"}.

    `n_provisions`, `k` and `corpus_key` describe the corpus as GIVEN, for both selectors: a
    different budget would be a change of parameter, and the two would no longer be compared
    at the same number of grader calls.
    """
    version = resolve_selector(selector)
    economy = economy.upper()
    if indicator_ids is None:
        indicator_ids = indicator_ids_for(pillar)
    t0 = time.time()
    provs = provisions if provisions is not None else load_economy(economy)
    n = len(provs)
    if k is None:
        k, k_note = budget_k(economy, n, k_mult)
    else:
        k_note = f"k={k} given explicitly"
    params = selector_params(version)
    pkey, ckey = params_key(params), corpus_key(provs)
    alias: dict[str, str] = {}
    ranked = provs
    if version == SELECTOR_V2:
        ranked, alias = collapse_duplicates(provs, document_facts({p.doc_id for p in provs}))
        if alias:
            log(f"[select] {economy}: {len(alias)} copies of a text stored elsewhere set aside, "
                f"{len(ranked)} of {n} provisions ranked")
    if store_result:
        init()
        if alias:
            save_aliases(economy, ckey, alias)
    result: dict[str, list[Candidate]] = {}
    cached: list[str] = []
    todo: list[str] = []
    for ind in indicator_ids:
        hit = stored_selection(selection_id(economy, ind, k, pkey, ckey, version)) \
            if store_result else None
        if hit is not None:
            result[ind] = hit
            cached.append(ind)
        else:
            todo.append(ind)
    t_load = time.time() - t0
    for ind in todo:
        t1 = time.time()
        cands = select_candidates(ranked, [ind], k)[ind]
        result[ind] = cands
        secs = round(time.time() - t1, 2)
        log(f"[select] {economy} {ind}: {len(cands)} candidates of {len(ranked)} in {secs}s")
        if store_result:
            save_selection({
                "selection_id": selection_id(economy, ind, k, pkey, ckey, version),
                "economy": economy, "indicator_id": ind, "selector_version": version,
                "params_key": pkey, "corpus_key": ckey, "k": k, "k_note": k_note,
                "n_provisions": n, "n_candidates": len(cands),
                "params_json": json.dumps(params, sort_keys=True, default=str),
                "seconds": secs, "created_at": _now()}, cands)
    return {"economy": economy, "k": k, "k_note": k_note, "n_provisions": n,
            "corpus_key": ckey, "params_key": pkey, "selector_version": version,
            "seconds": round(time.time() - t0, 1), "load_seconds": round(t_load, 1),
            "cached": cached, "candidates": result,
            "aliases": alias, "n_ranked": len(ranked)}


def _now() -> str:
    from .store import now
    return now()


def cache_report() -> dict:
    """Size of the retrieval caches select() relies on (bytes; vectors in the embed cache)."""
    from ..pipeline import retrieval
    from ..config import settings
    emb = retrieval._disk_cache_path()
    ce = [retrieval._ce_cache_path(settings.cross_encoder_model),
          retrieval._ce_cache_path(settings.cross_encoder_model_multilingual)]
    out = {"embed_cache": str(emb), "embed_cache_bytes": emb.stat().st_size if emb.exists() else 0}
    for p in ce:
        out[p.name] = p.stat().st_size if p.exists() else 0
    return out
