"""End-to-end pipeline orchestration (Zone 1 → Zone 2 → outputs).

Ties the stages together, persists everything to the audit store, and returns a
RunResult. Designed to be called from the CLI, the FastAPI route, or the Streamlit
app. Pure function of its inputs + provider config — reproducible in mock mode.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from .. import evidence_role, metering, run_reach
from ..config import settings
from ..console import safe_log
from ..schemas import ECONOMY_UN_NAME
from ..providers import get_llm_provider, get_ocr_provider
from ..rdtii import selection
from ..schemas import (FINDING_MEASURE, FINDING_NOT_ASSESSED, PLACEHOLDER_LAW_NAMES, Economy,
                       OCRMetrics, OCRReport, RunMeta, RunReach, RunResult)
from ..storage import db
from . import (absence, discovery, discovery_unit, extraction, mapping, portal, role_step, scoring,
               translate, volumes, websearch)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _law_identity(name: str) -> str:
    """Normalised law-name key for same-law dedup. Folds case / punctuation / portal suffix
    and drops a TRAILING edition/enactment year, so all of 'CYBERSECURITY ACT 2018',
    'Cybersecurity Act 2018' and a title-less 'Cybersecurity Act' collapse together. The year
    is only stripped at the end, and 'Amendment' is kept, so the 2024 Amendment Act
    ('cybersecurity amendment act') never merges with the principal Act ('cybersecurity act')."""
    import re
    from .discovery import _clean_title
    # Any script's letters, not just a-z: `[^a-z0-9]` turned every Chinese, Russian and
    # Mongolian title into "" and a Thai one into its year, so no non-Latin law was ever
    # grouped and a China run kept the same Measures twice — once from gov.cn's gazette, once
    # from cac.gov.cn — as duplicate rows (2026-09-29). A Thai title ends in a Buddhist-era
    # year ("พ.ศ. 2562"), stripped the same way.
    import unicodedata
    t = _clean_title(name or "").casefold()
    t = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in t)
    n = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"\s+(?:พ ศ\s+)?(?:19|20|25)\d{2}$", "", n).strip()


def _dedup_provisions_by_law(provisions, docs, log):
    """Drop duplicate documents that resolved to the same law, keeping the current version.

    Groups extracted provisions by their (resolved) law name and, within each group, keeps
    the document with the best version rank — a non-as-published URL beats a `/Published/`
    gazette snapshot; ties break toward the fuller (more-provisions) text, i.e. the
    consolidated edition. Provisions from the other documents are discarded."""
    from collections import defaultdict
    by_doc: dict[str, list] = defaultdict(list)
    for p in provisions:
        by_doc[p.doc_id].append(p)
    doc_by_id = {d.doc_id: d for d in docs}

    def _rank(doc_id: str) -> tuple:
        url = (doc_by_id[doc_id].source_url or "").lower() if doc_id in doc_by_id else ""
        not_aspublished = 0 if "/published/" in url else 1
        return (not_aspublished, len(by_doc[doc_id]))

    groups: dict[str, list[str]] = defaultdict(list)
    for doc_id, plist in by_doc.items():
        groups[_law_identity(plist[0].law_name) or doc_id].append(doc_id)

    # Same law name is NOT the same document. Two documents share a law identity for two very
    # different reasons, and collapsing both was wrong:
    #
    #   duplicate     two editions of the whole Act (a gazette snapshot and the consolidated
    #                 text). Keep the better one — that is what this function is for.
    #   complementary different PARTS of one Act. India Code publishes one record per SECTION,
    #                 so eighteen sections of the DPDP Act collapsed to four; Australia
    #                 publishes large Acts as multi-volume compilations with the same title.
    #
    # The discriminator is the article numbers, not the name: editions of the same Act cover
    # the same sections, parts of one Act cover different ones. Overlap is measured against the
    # SMALLER document so a two-section fragment of a 600-section Act still reads as contained.
    from ..rdtii.baseline import article_spine

    def _spine(doc_id: str) -> set[str]:
        out: set[str] = set()
        for prov in by_doc[doc_id]:
            out |= article_spine(prov.article_section)
        return out

    kept: set[str] = set()
    for ids in groups.values():
        if len(ids) == 1:
            kept.add(ids[0])
            continue
        spines = {i: _spine(i) for i in ids}
        for i in sorted(ids, key=_rank, reverse=True):
            covered = [j for j in kept if j in spines and spines[i] and spines[j]
                       and len(spines[i] & spines[j]) / max(1, min(len(spines[i]), len(spines[j]))) >= 0.5]
            if covered:
                log(f"[dedup] '{by_doc[i][0].law_name[:42]}' — dropped duplicate "
                    f"{doc_by_id[i].source_url[:58] if i in doc_by_id else i} "
                    f"({len(by_doc[i])} prov) for the current version")
                continue
            kept.add(i)
    return [p for p in provisions if p.doc_id in kept]


def _drop_duplicate_rows(mappings: list, log) -> list:
    """Keep one row per (law, article, indicator, quoted text) — the most confident one.

    The document-level dedup above groups by law NAME, and a mirror can carry a variant title
    or a different set of articles. When that happens the export used to carry the same article
    twice under the same indicator with only the Source URL differing (China P6, 2026-09-29:
    个人信息出境认证办法 art.5 and art.6 from both gov.cn and cac.gov.cn). Whitespace and
    punctuation are ignored in the comparison because two extractions of one text rarely break
    lines identically. Placeholders ("No provision found") are never merged.
    """
    import re
    best: dict[tuple, object] = {}
    order: list = []
    for m in mappings:
        if m.law_name in PLACEHOLDER_LAW_NAMES:
            order.append(m)
            continue
        key = (_law_identity(m.law_name) or m.law_name, (m.article_section or "").strip(),
               m.indicator_id, re.sub(r"[\W_]+", "", (m.verbatim_snippet or "").casefold()))
        prior = best.get(key)
        if prior is None:
            best[key] = m
            order.append(m)
        elif m.confidence_score > prior.confidence_score:
            order[order.index(prior)] = m
            best[key] = m
    dropped = len(mappings) - len(order)
    if dropped:
        log(f"[dedup] {dropped} duplicate row(s) — same law, article, indicator and text")
    return order


def _drop_instruments_with_no_force(mappings: list, log) -> list:
    """Remove rows citing a DRAFT or a REPEALED instrument. Amending acts stay.

    `rdtii/instrument.py` already recognised all three and the row already carried a warning in
    Notes — "Draft or bill — not in force, so it scores zero as a measure." — but nothing acted
    on it, so a China pillar-7 submission carried two consultation drafts as evidence, at
    confidence 1.00 and 0.83. A warning nobody reads is not a control.

    The three statuses do NOT deserve the same treatment, which is why this is not a blanket
    filter:

      AMENDING   the finding is real and the rule is in force — the citation just names the
                 amending act instead of the principal. Dropping it loses genuine evidence, so
                 it stays with its warning.
      DRAFT      has no legal force at all. `互联网信息服务管理办法（修订草案征求意见稿）` is a
                 consultation notice; its article 39 is a PROPOSAL. The Indicator Reference is
                 explicit that a draft scores zero, so citing one is a false positive, not a
                 mislabelled citation.
      REPEALED   the same, for the opposite reason.

    Dropping the row can leave an indicator with nothing, and that is the correct outcome: the
    placeholder that follows says "No provision found", which is an honest answer where citing
    a draft is a wrong one.
    """
    from ..rdtii import instrument

    kept, dropped = [], []
    for m in mappings:
        status = instrument.classify(m.law_name)
        if status in (instrument.Status.DRAFT, instrument.Status.REPEALED):
            dropped.append((m, status))
        else:
            kept.append(m)
    for m, status in dropped:
        log(f"[force] dropped {m.indicator_id} — {status.value}: {m.law_name[:60]}")
    if dropped:
        log(f"[force] {len(dropped)} row(s) cited an instrument with no legal force")
    return kept


def _searched_laws(provisions, limit: int = 4) -> list[str]:
    """The distinct law names actually read this run, longest-serving first.

    Used to make a negative CHECKABLE. "No provision found" is a finding, not a failure, but
    only if the reader can see the search reached the right instrument.
    """
    seen: dict[str, int] = {}
    for p in provisions or []:
        name = (getattr(p, "law_name", "") or "").strip()
        if name:
            seen[name] = seen.get(name, 0) + 1
    return [n for n, _ in sorted(seen.items(), key=lambda kv: -kv[1])[:limit]]


def _no_evidence_placeholders(run_id, economy, indicators, mappings, log,
                              provisions=None, gaps=None) -> list:
    """Explicit 'No evidence' row per indicator with no submittable mapping.

    The Notes column names the laws that WERE read. Without that, a correct negative is
    indistinguishable from a broken run: Singapore pillar 1 reads the Countervailing and
    Anti-Dumping Duties Act 1996 and its 1997 Regulations, then correctly declines to cite
    them — indicator 1.4 asks for a duty IMPOSED on an ICT good, and an enabling Act is not a
    measure. The row said only "no active provision was identified", so the run looked like it
    had found nothing at all.
    """
    from ..schemas import DiscoveryTag, EvidenceMapping, ReviewStatus, SUBMITTABLE_STATUSES
    from .websearch import OFFICIAL_PORTAL

    covered = {m.indicator_id for m in mappings if m.review_status.value in SUBMITTABLE_STATUSES}
    portal = OFFICIAL_PORTAL.get(economy.value, "")
    read = _searched_laws(provisions)
    read_note = (" Laws read for this run: " + "; ".join(read) + "." if read else "")
    out = []
    gaps = gaps or {}
    for ind in indicators:
        if ind.indicator_id in covered:
            continue
        if ind.indicator_id in gaps:
            # Some of this indicator's grading calls never came back. "Nothing found" would
            # be a legal finding the run did not make: on 2026-09-25 the grading server went
            # down mid-run and India's CSV reported "No provision found" for all nine
            # indicators after 9 of 9 calls had failed. Say what happened, and hold the row for
            # a human instead of auto-accepting it.
            lost, planned = gaps[ind.indicator_id]
            out.append(EvidenceMapping(
                mapping_id=f"map-notassessed-{run_id}-{ind.indicator_id.lower()}",
                run_id=run_id, economy=economy, pillar=ind.pillar,
                indicator_id=ind.indicator_id,
                law_name="Not assessed", law_number=None, last_amended=None,
                article_section="N/A", location_ref=None,
                verbatim_snippet="Not assessed — grading incomplete",
                mapping_rationale=(f"{lost} of {planned} grading call(s) for {ind.indicator_id} "
                                   f"({ind.title}) failed or were never sent, and none that "
                                   f"returned found evidence. This is NOT a finding that no "
                                   f"such provision exists; re-run the economy."),
                source_url=(f"https://{portal}/" if portal else ""),
                confidence_score=0.0, discovery_tag=DiscoveryTag.NEW, coverage=None,
                notes=("Grading incomplete — the LLM provider failed during this run." + read_note),
                # PENDING_REVIEW, not QUARANTINED: a quarantined row is left out of the CSV,
                # and an indicator with no row at all reads as a blank to the panel.
                review_status=ReviewStatus.PENDING_REVIEW,
                provision_id=f"not-assessed-{ind.indicator_id.lower()}",
            ))
            continue
        out.append(EvidenceMapping(
            # The run id belongs in it: the store's key is this id alone, so without it every
            # new run took these rows away from the run before (2026-12-23: Russia kept 6 of 9
            # because Singapore, two runs later, had claimed three).
            mapping_id=f"map-noevidence-{run_id}-{ind.indicator_id.lower()}",
            run_id=run_id, economy=economy, pillar=ind.pillar, indicator_id=ind.indicator_id,
            law_name="No provision found", law_number=None, last_amended=None,
            article_section="N/A", location_ref=None,
            # exact placeholder wording per the judges' Q&A (email 2026-07): snippet "No
            # evidence found"; Confidence and Discovery Tag render as "N/A" in the CSV.
            verbatim_snippet="No evidence found",
            mapping_rationale=(f"No active provision satisfying the legal test of {ind.indicator_id} "
                               f"({ind.title}) was identified on the official portal."),
            source_url=(f"https://{portal}/" if portal else ""),
            confidence_score=0.0, discovery_tag=DiscoveryTag.NEW,
            coverage=None,
            notes=("No evidence — the pipeline searched the official portal for this indicator "
                   "and found no active provision satisfying its legal test." + read_note),
            review_status=ReviewStatus.AUTO_ACCEPTED,
            provision_id=f"no-evidence-{ind.indicator_id.lower()}",
        ))
    if out:
        log(f"[placeholder] {len(out)} indicator(s) without evidence -> explicit 'No evidence' rows: "
            + ", ".join(m.indicator_id for m in out))
    return out


def _resolve_ocr(name, log, economy=None):
    """Resolve the OCR engine AND its recognition language, then say so in the log.

    `economy` selects the per-script model (see providers/ocr_languages.py). Without it the
    engine loads whatever dictionary it defaults to, which is invisible on Latin text and
    silently destructive on Thai/Cyrillic/Lao — so the language is resolved here and
    printed, rather than being a setting nobody can confirm took effect.
    """
    from ..providers.ocr_languages import is_validated, ocr_code, profile_for

    eco = getattr(economy, "value", economy)
    try:
        provider = get_ocr_provider(name, economy=eco) if name else get_ocr_provider(economy=eco)
    except Exception as e:  # noqa: BLE001 — a judge experimenting must never crash a run
        log(f"[warn] OCR provider '{name}' unavailable ({e}); falling back to mock")
        return get_ocr_provider("mock")

    prof = profile_for(eco)
    code = ocr_code(provider.name, eco)
    if code is None and prof.rapidocr is None:
        # The configured engine has no model for this script at all.
        log(f"[ocr] {provider.name}: NO model for {prof.script} — recommended engine is "
            f"{prof.preferred[0] if prof.preferred else 'none'}; output will be unreliable")
    else:
        log(f"[ocr] engine={provider.name} script={prof.script} lang={code or 'default'}"
            f"{'' if is_validated(eco) else ' (accuracy UNVALIDATED for this script)'}")
    return provider


def _resolve_llm(name, model, api_key, log):
    """The grader the run will actually use — and, when that is not the one that was asked
    for, a line nobody can miss.

    The fallback itself is right: a judge experimenting must not crash a run. What was wrong
    was its VOLUME. A deployment with no `OPENROUTER_API_KEY` in its environment took this
    path on every run, wrote one `[warn]` into a collapsed expander, and then completed
    normally — with every provision judged by the offline lexical stand-in. On screen that is
    indistinguishable from a real run: same stages, same counters, same CSV. Someone testing
    the deployed app sees a finished analysis and no reason to doubt it.

    So the substitution is now announced as an `[error]`, it names the cause, and the run's
    own log carries a standing banner that its results are NOT model judgments.
    """
    try:
        return get_llm_provider(name, model=model, api_key=api_key) if name else get_llm_provider()
    except Exception as e:  # noqa: BLE001
        why = str(e) or type(e).__name__
        log(f"[error] the '{name or settings.llm_provider}' grader could not be started: {why}")
        log("[error] this run fell back to the OFFLINE STAND-IN grader (mock). It is lexical, "
            "not a model: it cannot tell P6-I1 from P6-I4, and its rows are NOT evidence. "
            "Set the provider's API key — in the environment, or paste one on the Engines "
            "screen — and run again.")
        return get_llm_provider("mock")


def _explain_lost_cached_bodies(economy: Economy, requested: int, log=safe_log) -> list[str]:
    """Say why a second pass produced zero documents, as `[error]` pairs the Run screen can
    render — the same (what happened, what to do) pair shape as `discovery.explain_empty_discovery`,
    but for the opposite cause. A second pass never contacts a portal (that is the point of it:
    the live-test template's "documents fetched during this pass: must be 0"), so when every
    reused document has lost its cached body the honest cause is a cold/evicted cache, not a
    search that came back empty — `explain_empty_discovery` would blame the wrong layer here.
    """
    out = [
        f"[error] second pass asked to reuse {requested} document"
        f"{'s' if requested != 1 else ''} for {economy.value}, but none still has a cached "
        f"body — there is nothing to re-process, and no portal was contacted (a second pass "
        f"never contacts one).",
        f"[error] what to do: re-run the first pass for {economy.value} so the bodies are "
        f"fetched into the cache again, then repeat the comparison.",
    ]
    for line in out:
        log(line)
    return out


def _tag_discoveries(mappings: list, log) -> None:
    """Set the Discovery Tag of each row, provision by provision, in place."""
    # ── Discovery Tag, decided PER PROVISION against the panel's 2025 baseline ──────────
    #
    # The template defines NEW as "your tool found it and it is not in the 2025 baseline you
    # hold" — per provision, not per law. The old rule matched a law name and a URL with no
    # article anywhere in the signature, which gives away our own credit: if the panel cites
    # PDPA s.26 and we independently surface s.11(3), a law-level match reports the second one
    # as something we were handed.
    #
    # rdtii/baseline.py compares the law AND the article, reducing both sides to a numeric
    # spine so "Section 199", "s. 26(1)", 第四十条 and "14 дүгээр зүйл" all compare. Where the
    # baseline names the law but no article the answer is unknowable, so it reports KNOWN and
    # says why in Notes — overstating our own discovery is the error a judge can check against
    # the database they wrote.
    #
    # The sample kit stays as the fallback for an economy the baseline does not cover.
    from ..rdtii import baseline
    from ..schemas import DiscoveryTag
    from . import sample_kit

    kit = sample_kit.load_known(settings.sample_kit_path or None)
    has_baseline = bool(baseline.load())
    if has_baseline or kit is not None:
        n_known = 0
        for m in mappings:
            if m.law_name in PLACEHOLDER_LAW_NAMES:
                continue                      # a placeholder is neither found nor handed to us
            economy_name = ECONOMY_UN_NAME.get(m.economy.value, m.economy.value)
            tag, note = baseline.classify(economy_name, m.indicator_id, m.law_name,
                                          m.article_section, m.source_url or "",
                                          m.law_number or "")
            if tag == "NEW" and note is None and kit is not None:
                # The baseline has nothing for this (economy, indicator). Fall back to the
                # law-level sample kit rather than claiming a discovery by default.
                if sample_kit.is_known(m.economy.value, m.pillar, m.law_name, m.source_url, kit):
                    tag, note = "KNOWN", None
            m.discovery_tag = DiscoveryTag.KNOWN if tag == "KNOWN" else DiscoveryTag.NEW
            if note:
                m.notes = f"{m.notes}  {note}".strip() if m.notes else note
            n_known += tag == "KNOWN"
        scored = [m for m in mappings if m.law_name not in PLACEHOLDER_LAW_NAMES]
        log(f"[tag] provision-level vs 2025 baseline — KNOWN={n_known} "
            f"NEW={len(scored) - n_known}")


_CODE_FINGERPRINT: str | None = None


def _code_fingerprint() -> str:
    """A hash of the code and source configuration that decide what a run returns.

    The result cache used to be keyed on inputs alone, with no expiry, so a fix did not reach
    the screen: after the 2026-09-26 RU and MY fixes a repeat Run still served the result
    computed BEFORE them, and nothing on the page said so. Hashing the files themselves rather
    than asking git for a commit keeps this working in the deployed image, which ships no .git.
    Computed once per process — a process serving old code should key on the old code.
    """
    global _CODE_FINGERPRINT
    if _CODE_FINGERPRINT is None:
        import hashlib
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        files = sorted((root / "backend").rglob("*.py")) + [root / "data" / "sources.yaml"]
        h = hashlib.sha1()
        for f in files:
            try:
                h.update(f.relative_to(root).as_posix().encode())
                h.update(f.read_bytes())
            except OSError:
                continue
        _CODE_FINGERPRINT = h.hexdigest()[:12]
    return _CODE_FINGERPRINT


def _result_cache_file(economy, pillars, use_samples, ocr, llm, top_k, do_score, pdf_path,
                       do_translate: bool = False, only: list[str] | None = None):
    import hashlib
    # Translation is part of the key because it changes the output: two columns and the
    # evidence panel. Without it, a run with translation off answered a request with it on.
    fp = _code_fingerprint()
    absent = (f"{settings.absence_findings}/{settings.absence_alongside_measures}/"
              f"{settings.absence_max_provisions}/{settings.absence_max_rows}/"
              f"{settings.evidence_role_enabled}")
    key = (f"{economy.value}|{sorted(pillars)}|{use_samples}|{ocr.name}|{llm.name}|"
           f"{llm.model_version}|{top_k}|{do_score}|{pdf_path or ''}|"
           f"{do_translate}|{settings.translation_target_lang if do_translate else ''}|{absent}|{fp}")
    if only is not None or discovery_unit.unit() != "pillar":      # else the key of old
        key += (f"|{','.join(only or ())}|{discovery_unit.unit()}|"
                f"{settings.discovery_indicator_docs}")
    h = hashlib.sha1(key.encode()).hexdigest()[:16]
    d = settings.cache_path / "_results"
    d.mkdir(parents=True, exist_ok=True)
    # The fingerprint is in the NAME, not only in the hash, so `_prune_result_cache` can tell
    # which files another version of the code wrote without opening them.
    return d / f"{economy.value}_{selection.tag(sorted(pillars), only)}_{fp}_{h}.json"


def _prune_result_cache() -> int:
    """Delete stored results that can never be served again. Returns how many were removed.

    A new key only stops an old file being READ; it does not remove it, so every code change
    used to leave a full set of results behind (75 MB in `_results/` on 2026-09-29). Removed:
    anything written by other code (another fingerprint, or the pre-fingerprint name with
    three parts), and anything past the TTL. A newer run of the SAME configuration needs no
    rule here — it has the same key, so it overwrites its predecessor in place.
    """
    d = settings.cache_path / "_results"
    if not d.exists():
        return 0
    fp, ttl = _code_fingerprint(), settings.result_cache_ttl_hours
    removed = 0
    for f in d.glob("*.json"):
        parts = f.stem.split("_")
        stale = len(parts) != 4 or parts[2] != fp
        if not stale and ttl > 0:
            try:
                stale = (time.time() - f.stat().st_mtime) >= ttl * 3600
            except OSError:
                continue
        if stale:
            try:
                f.unlink()
                removed += 1
            except OSError:                   # in use or already gone — try again next run
                pass
    return removed


def run_pipeline(
    economy: Economy,
    pillars: list[int],
    use_samples: bool = True,
    top_k: int = 5,
    log=print,
    ocr_provider: str | None = None,
    llm_provider: str | None = None,
    llm_model: str | None = None,
    llm_api_key: str | None = None,
    pdf_path: str | None = None,
    scoring_enabled: bool | None = None,
    translation_enabled: bool | None = None,
    use_result_cache: bool = True,
    reuse_documents: list | None = None,
    first_reach: RunReach | None = None,
    indicators: list[str] | None = None,
) -> RunResult:
    """Run the pipeline end to end.

    `indicators` limits the run to these (`6.4` or `P6-I4`), whatever `pillars` says.

    `reuse_documents` is the second pass. Given the document list from an earlier run it skips
    discovery and fetching entirely and re-reads those exact bodies from the cache, which is
    what the live-test template means by "documents fetched during this pass: must be 0". It is
    also the only way an engine comparison is honest: two live crawls minutes apart can differ
    in what the portal served, so without it a difference between engines could just as easily
    be a difference in the weather. `first_reach` is that run's `meta.reach`: laws the first pass
    could not get are missing from the second as well, and it must say so too.
    """
    only = None
    if indicators:
        pillars, only = selection.choose([], indicators)
    run_id = "run-" + uuid.uuid4().hex[:8]
    t0 = time.perf_counter()
    started = _now()
    # Cost is counted from here, by the providers themselves as they spend. The template wants
    # it "per run and per engine ... without manual arithmetic", and the arithmetic is the part
    # that cannot be done after the fact: token counts live only in the API response.
    meter = metering.start(run_id)
    # What the portals refuse or never answer is counted for THIS run, not for the process.
    portal.open_ledger()

    # runtime-selected providers (dashboard) with safe fallback to mock
    ocr = _resolve_ocr(ocr_provider, log, economy)
    llm = _resolve_llm(llm_provider, llm_model, llm_api_key, log)
    log(f"[providers] OCR={ocr.name} LLM={llm.name} ({llm.model_version})")
    # The upstream provider is part of the engine declaration, not a routing detail: on
    # OpenRouter one model id is served by a dozen companies and which one answers decides
    # borderline verdicts, so a run that does not name it cannot be reproduced from its log.
    _pin = getattr(llm, "_provider_pin", None)
    if callable(_pin) and _pin():
        log(f"[providers] upstream pinned to {settings.openrouter_provider_order} "
            f"(fallbacks={'on' if settings.openrouter_allow_fallbacks else 'off'}) "
            f"— required for a reproducible run")

    # full-result cache: identical inputs → return the stored result, no live run
    do_score = settings.scoring_enabled if scoring_enabled is None else scoring_enabled
    do_translate = (settings.translation_enabled if translation_enabled is None
                    else translation_enabled)
    cache_f = _result_cache_file(economy, pillars, use_samples, ocr, llm, top_k, do_score,
                                 pdf_path, do_translate, only)
    # A second pass must re-read the first pass's documents with a DIFFERENT engine; a stored
    # result would answer it without reading anything, so it never consults the cache.
    if (use_result_cache and reuse_documents is None and settings.result_cache_enabled
            and cache_f.exists()):
        ttl = settings.result_cache_ttl_hours
        if ttl <= 0 or (time.time() - cache_f.stat().st_mtime) < ttl * 3600:
            try:
                result = RunResult.model_validate_json(cache_f.read_text(encoding="utf-8"))
                result.meta.served_from_cache = (result.meta.finished_at
                                                 or result.meta.started_at)
                log(f"[cache] result cache hit ({cache_f.name}, run {result.meta.run_id}, "
                    f"finished {result.meta.served_from_cache}) — no portal contacted and no "
                    f"model called; tick 'Search again' to run live")
                return result
            except Exception as e:  # noqa: BLE001 — unreadable cache → run live
                log(f"[cache] result cache unreadable ({type(e).__name__}); running live")

    db.init_db()
    db.start_run(run_id, economy.value, pillars, started, ocr.name, llm.name, llm.model_version)

    # Per-run, not per-lane: `frontend/app.py` is one long-lived Streamlit process serving many
    # runs in sequence, and Phase 2 gives most economies a portal-native adapter, so a run may
    # never enter `discover_websearch` at all. Without a reset here, run N can print run N-1's
    # stale engine failures and query counts as its own. `discover_websearch` (discovery.py)
    # separately calls `reset_circuit()` — that one is per-LANE by design (once per web-search
    # source per pillar) and must stay that way; conflating the two here would let it wipe this
    # run's diagnostics mid-run. See websearch.reset_diagnostics()'s docstring.
    websearch.reset_diagnostics()

    # discover across all requested pillars (union) — or use a single provided file
    _t = time.perf_counter()
    docs = []
    missed: list[tuple[str, str]] = []        # (kind, host) of documents that did not arrive
    live_discovery = reuse_documents is None and not pdf_path
    if reuse_documents is not None:
        docs = list(reuse_documents)
        missing = [d for d in docs if not d.local_path]
        log(f"[discovery] second pass — reusing {len(docs)} documents from the first, "
            f"no portal was contacted")
        if missing:
            # Say it rather than silently reading fewer documents than the first pass did:
            # a second pass over a smaller set is not a comparison.
            log(f"[discovery] {len(missing)} of them have no cached body and will be skipped: "
                + ", ".join(d.title[:40] for d in missing[:3]))
            docs = [d for d in docs if d.local_path]
            missed += [("unreachable", "")] * len(missing)
            if not docs:
                _explain_lost_cached_bodies(economy, len(missing), log=log)
    elif pdf_path:
        log(f"[discovery] single file (crawler bypassed): {pdf_path}")
        docs = [discovery.doc_from_file(economy, pdf_path)]
    else:
        log(f"[discovery] economy={economy.value} pillars={pillars}"
            + (f" indicators={only}" if only else "") + f" samples={use_samples}")
        # `log`, not the default `print`: discovery's own messages — which Act a phrase
        # matched, how many sections it returned, which query died — are the most
        # informative lines in the run and were going to a terminal nobody watches while
        # the Run screen showed nothing between "discovery" and "fetch".
        docs = discovery_unit.discover(economy, pillars, only, use_samples=use_samples, log=log)
    log(f"[discovery] {len(docs)} documents (NEW={sum(d.discovery_tag=='NEW' for d in docs)})")
    if not docs and not use_samples and live_discovery:
        # An empty live discovery is a failure with a knowable cause, not an economy
        # without law. Sample mode is excluded: an empty sample corpus is a packaging
        # problem with a different fix, and it never reaches a judge. The second-pass and
        # single-file branches are excluded too — they never contact a portal or a search
        # engine, so `explain_empty_discovery` (which blames those) would misattribute the
        # cause; the second pass has its own message above, at the point that knows why.
        discovery.explain_empty_discovery(economy, log=log)
    log(f"[timing] discovery {time.perf_counter() - _t:.1f}s")

    # extraction (+OCR) → provisions. Documents are independent of each other, so this runs
    # concurrently (was strictly sequential) — extraction is the single biggest per-run cost
    # bucket, and wall-clock now scales with the slowest ONE document, not the sum of all of
    # them. Each worker only computes and returns its result; every shared list/dict mutation
    # and log line happens back on the main thread via _record_extraction, so nothing needs a
    # lock. as_completed() (not .map()) surfaces each document as soon as IT finishes, so the
    # per-document log lines below still stream out incrementally, in whatever order they land.
    provisions, source_texts, doc_tags, ocr_reports = [], {}, {}, []

    def _extract_one(d):
        try:
            raw, ocr_metrics, provs = volumes.read_document(d, ocr_provider=ocr)
        except Exception as exc:          # noqa: BLE001 — one document must not end the run
            # Measured 2026-09-25: one page of a Lao gazette PDF timed out at the VLM OCR
            # endpoint, the exception left this worker, and the whole run exited with a
            # traceback after twenty-four documents had already been fetched. Drop the ONE
            # document, loudly, and keep the rest.
            log(f"[error] extraction failed for {d.title[:70]} — {type(exc).__name__}: "
                f"{str(exc)[:160]}; document skipped, run continues")
            return d, "", OCRMetrics(notes="extraction_failed"), []
        return d, raw, ocr_metrics, provs

    def _record_extraction(d, raw, ocr_metrics, provs) -> None:
        source_texts[d.doc_id] = raw
        doc_tags[d.doc_id] = d.discovery_tag
        provisions.extend(provs)
        if ocr_metrics.notes == "js_app_shell":
            log(f"[extract] {d.title[:70]} -> JS-rendered page, no static law text "
                f"(set CRAWL_BROWSER=true + run `scrapling install` to render it)")
            return
        if "unreadable_script" in (ocr_metrics.notes or ""):
            # The same call as js_app_shell, for a different failure: the document was read,
            # and what came back is not a language. An OCR engine with no model for the
            # script transliterates rather than failing, so this would otherwise reach the
            # Verbatim Snippet column looking like evidence. Say which engine, because the
            # fix is to change it.
            log(f"[error] {d.title[:64]} -> {ocr.__name__ if hasattr(ocr, '__name__') else ''}"
                f"OCR produced no readable text for this script; the document is dropped "
                f"rather than cited as transliterated noise")
            log(f"[error] what to do: this economy's documents are scans in a script the "
                f"current OCR engine cannot read. Set OCR_PROVIDER to an engine with a model "
                f"for it (Tesseract with the matching language data, or Azure Document "
                f"Intelligence) and re-run.")
            return
        if ocr_metrics.used:
            cer_str = (f" CER={ocr_metrics.cer*100:.2f}% {'PASS<5%' if ocr_metrics.cer < 0.05 else 'OVER-5%'}"
                       if ocr_metrics.cer is not None else "")
            log(f"[ocr] {d.title[:70]} via {ocr_metrics.provider} conf={ocr_metrics.mean_confidence} pages={ocr_metrics.pages}{cer_str}")
            ocr_reports.append(OCRReport(
                doc_id=d.doc_id, title=d.title, source_url=d.source_url, fmt=d.fmt.value,
                ocr_used=True, provider=ocr_metrics.provider, pages=ocr_metrics.pages,
                mean_confidence=ocr_metrics.mean_confidence, cer=ocr_metrics.cer,
                cer_under_5pct=(ocr_metrics.cer < 0.05 if ocr_metrics.cer is not None else None),
            ))
        # Show the resolved law name (recovered from content when the discovery title was a
        # heading/UUID), so the log reflects what actually lands in the output CSV.
        shown = provs[0].law_name if provs else d.title
        log(f"[extract] {shown[:70]} -> {len(provs)} provisions"
            f"{extraction.split_note(d)}")

    # Extraction and embedding start WHILE documents are still downloading (2026-09-30).
    # Fetching is network-bound and sequential per host; extraction and embedding are CPU work
    # that used to wait for the last download. Each fetched document is now extracted at once
    # and its provisions embedded (retrieval.prewarm_embeddings — the same vectors retrieval
    # would compute, only earlier). Prewarming stops when fetching ends, so nothing is embedded
    # for a document the same-law dedup below then drops unless it overlapped a download.
    import threading
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from . import retrieval as _retrieval
    fetch_open = threading.Event()
    fetch_open.set()
    early_futs: dict = {}
    early_ex: list = []

    def _extract_and_warm(d):
        out = _extract_one(d)
        if fetch_open.is_set() and out[3]:
            try:
                _retrieval.prewarm_embeddings(out[3], still_open=fetch_open.is_set)
            except Exception:           # noqa: BLE001 — a head start, never a failure
                pass
        return out

    def _start_early(d) -> None:
        if not early_ex:
            early_ex.append(ThreadPoolExecutor(max_workers=max(1, settings.extraction_concurrency)))
        early_futs[d.doc_id] = early_ex[0].submit(_extract_and_warm, d)

    # Zone 1b — fetch bodies for live-discovered docs (sample/file docs already have a path)
    _t = time.perf_counter()
    fetched = 0
    if not use_samples and not pdf_path and reuse_documents is None:
        from urllib.parse import urlsplit
        from .fetch import UNAVAILABLE, why_missing
        kept, by_content = [], {}   # sha256 -> doc already kept
        for d in docs:
            if d.local_path:
                kept.append(d)
                _start_early(d)
                log(f"[doc] {d.title[:80]} | {d.source_url}")
                continue
            body = volumes.fetch_body(d, log=log)     # landing page -> every file of the law
            for url in body.missing:                  # a volume that did not arrive is lost law too
                kind, _why = why_missing(url) or (UNAVAILABLE, "")
                missed.append((kind, urlsplit(url).hostname or ""))
            if not body.parts:
                continue
            # Content-level dedup: title normalisation can miss a law surfaced under two
            # very different search titles; here the fetched bytes are identical, so the
            # SHA-256 is the ground truth. Drop the duplicate so the same Act isn't
            # extracted and graded N times (the cause of the 1000+ provision blow-ups).
            prior = by_content.get(body.sha256)
            if prior is not None:
                log(f"[fetch] skip duplicate body (same SHA as '{prior.title[:70]}'): {d.title[:70]}")
                continue
            by_content[body.sha256] = d
            fetched += 1
            kept.append(d)
            _start_early(d)
            # A structured, parseable line (title + link) — the dashboard's "documents found so
            # far" panel renders these live, so a researcher can start reading source law while
            # the run continues instead of staring at a bare progress bar.
            log(f"[doc] {d.title[:80]} | {d.source_url}")
        fetch_open.clear()
        dropped = len(docs) - len(kept)
        docs = kept
        log(f"[fetch] retrieved {fetched} bodies into cache"
            + (f" ({dropped} duplicate/failed dropped)" if dropped else ""))
        log(f"[timing] fetch/crawl {time.perf_counter() - _t:.1f}s")
    else:
        for d in docs:
            log(f"[doc] {d.title[:80]} | {d.source_url}")

    for d in docs:
        db.save_doc(run_id, d)

    _t = time.perf_counter()
    fetch_open.clear()
    pending = [d for d in docs if d.doc_id not in early_futs]
    workers = max(1, min(settings.extraction_concurrency, len(pending) or 1))
    futs = [early_futs[d.doc_id] for d in docs if d.doc_id in early_futs]
    if workers > 1 and len(pending) > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs += [ex.submit(_extract_one, d) for d in pending]
            for fut in as_completed(futs):
                _record_extraction(*fut.result())
    else:
        for d in pending:
            _record_extraction(*_extract_one(d))
        for fut in as_completed(futs):
            _record_extraction(*fut.result())
    for ex_ in early_ex:
        ex_.shutdown(wait=True)
    _retrieval.flush_prewarm()

    # What this run may say about absence, decided before anything is graded.
    reach = run_reach.assess(
        listed=len(docs) + len(missed), read=len({p.doc_id for p in provisions}),
        provisions=len(provisions), missed=missed, prior=first_reach,
        search=portal.ledger() if live_discovery and not use_samples else None)
    if not run_reach.can_say_absent(reach):
        log(f"[error] {reach.reason} What was not found is reported as Not assessed, never as "
            f"absent, and the exported files carry {run_reach.file_tag(reach)[1:]} in their name.")
        log("[error] what to do: wait until the portal answers again, then run this economy again")

    # Same-law dedup by resolved name. A portal serves one law under several URLs whose
    # bytes differ (an as-enacted gazette snapshot vs the current consolidated edition both
    # recover to "Cybersecurity Act 2018"), which content-SHA dedup can't catch. Collapse
    # them, keeping the CURRENT version: a non-as-published URL first, then the fuller text.
    provisions = _dedup_provisions_by_law(provisions, docs, log)
    for p in provisions:
        db.save_provision(run_id, p)
    log(f"[timing] extraction+OCR {time.perf_counter() - _t:.1f}s ({len(provisions)} provisions)")

    # mapping → evidence
    _t = time.perf_counter()
    indicators = selection.indicators_of(pillars, only)
    log(f"[map] {len(provisions)} provisions × {len(indicators)} indicators (LLM={llm.name})")
    grading_gaps: dict = {}
    shortlists: dict = {}
    mappings = mapping.map_provisions(
        run_id=run_id,
        provisions=provisions,
        pillar=None,
        indicators=indicators,
        source_texts=source_texts,
        doc_tags=doc_tags,
        llm=llm,
        top_k=top_k,
        log=log,
        gaps=grading_gaps,
        shortlists=shortlists,
    )
    log(f"[timing] mapping total {time.perf_counter() - _t:.1f}s")
    # A run that had to leave the pinned provider is still a valid run, but it is no longer a
    # REPRODUCIBLE one, and that is exactly the kind of fact this project does not let pass in
    # silence — re-running it can legitimately produce a different set of rows.
    if getattr(llm, "_pin_lost", False):
        log("[warn] the pinned upstream provider refused at least one call and the run fell "
            "back to OpenRouter's default routing — these results are NOT reproducible; "
            "re-run when it is available before submitting")
    _tag_discoveries(mappings, log)

    # The same provision reached through two documents (a mirror the document-level dedup
    # could not tie to its original) is one piece of evidence, not two rows.
    mappings = _drop_duplicate_rows(mappings, log)

    # Zone 3 (OPTIONAL, opt-in) — assign each measure its RDTII Raw Score (0/0.5/1) + Impact.
    # Off by default (settings.scoring_enabled) so the mandatory discover→extract→map flow stays
    # lean (fewer LLM calls on a rate-limited key); the caller (CLI flag / dashboard toggle) can
    # turn it on per run. Scoring runs AFTER mapping and never alters the mapping results.
    if do_score and mappings:
        log(f"[score] scoring {len(mappings)} measures (LLM={llm.name})")
        scoring.score_mappings(mappings, llm=llm, log=log)

    # A draft or a repealed instrument is not evidence, whatever it says.
    mappings = _drop_instruments_with_no_force(mappings, log)

    # Core evidence or extended reference (pipeline/role_step.py). After the force filter, so that
    # the row kept for an indicator is one that stays. What a reviewer moved earlier stays moved.
    if role_step.wanted(llm):
        _t = time.perf_counter()
        role_step.mark_roles(mappings, llm, log)
        log(f"[timing] evidence roles {time.perf_counter() - _t:.1f}s")
    mappings = evidence_role.with_reviewer_moves(mappings)
    evidence_role.promote(mappings)

    # Absence findings: for an indicator left with no accepted measure, the provisions that show
    # the measure is not imposed. After the force filter, because dropping a draft can empty an
    # indicator; tagged like any row, never scored by the LLM (an absence has
    # one possible score). See pipeline/absence.py.
    if settings.absence_findings:
        _t = time.perf_counter()
        for m in mappings:
            m.finding = FINDING_MEASURE
        absent = []
        if run_reach.can_say_absent(reach):
            absent, _rep = absence.find_absences(
                run_id, indicators, provisions, mappings, shortlists, llm, docs=docs,
                doc_tags=doc_tags, gaps=grading_gaps, with_score=do_score, log=log)
        else:
            log("[absence] skipped: this run did not read enough to say what is absent")
        if absent:
            _tag_discoveries(absent, log)
            mappings.extend(absent)
        log(f"[timing] absence step {time.perf_counter() - _t:.1f}s")

    # indicators with no evidence still need an explicit placeholder row (blank = penalty)
    placeholders = _no_evidence_placeholders(run_id, economy, indicators, mappings, log,
                                             provisions, grading_gaps)
    if settings.absence_findings:
        absence.annotate_plain_rows(placeholders, docs, provisions, shortlists, do_score)
        for m in placeholders:
            m.finding = m.finding or (FINDING_NOT_ASSESSED if m.law_name == "Not assessed"
                                      else None)
    mappings.extend(run_reach.withhold(placeholders, reach))

    # Working translation of Law Name + Verbatim Snippet, for a reviewer who does not read the
    # statute language. LAST, and after the placeholders, on purpose: it reads the final row
    # set and writes only its own two fields, so nothing that decided a mapping, a confidence
    # or a score ever saw a translation. Skipped without a call when the economy already
    # legislates in the target language. See pipeline/translate.py. (`do_translate` is
    # resolved at the top of the run, because the result-cache key needs it too.)
    if do_translate and mappings:
        _t = time.perf_counter()
        translate.translate_mappings(mappings, llm=llm, log=log)
        log(f"[timing] translation {time.perf_counter() - _t:.1f}s")

    for m in mappings:
        db.save_mapping(m)

    if settings.keep_originals and not use_samples and not pdf_path and reuse_documents is None:
        from . import originals
        try:                      # for the reviewer's check only: no result depends on it
            originals.collect(mappings, log)
        except Exception as e:  # noqa: BLE001
            log(f"[originals] skipped ({type(e).__name__}: {e})")

    elapsed = round(time.perf_counter() - t0, 3)
    auto = sum(m.review_status == "auto_accepted" for m in mappings)
    review = sum(m.review_status == "pending_review" for m in mappings)
    quar = sum(m.review_status == "quarantined" for m in mappings)
    log(f"[done] {len(mappings)} mappings in {elapsed}s — auto={auto} review={review} quarantine={quar}")

    meta = RunMeta(
        run_id=run_id,
        economy=economy,
        pillars=pillars,
        indicators=only or [],
        started_at=started,
        finished_at=_now(),
        processing_time_seconds=elapsed,
        docs_discovered=len(docs),
        docs_fetched=fetched,
        documents=docs,
        provisions_extracted=len(provisions),
        mappings_produced=len(mappings),
        ocr_provider=ocr.name,
        llm_provider=llm.name,
        model_version=llm.model_version,
        ocr_reports=ocr_reports,
        cost=meter.report(),
        reach=reach,
    )
    log(f"[cost] {meta.cost.get('total_usd', 0):.4f} USD"
        + ("" if meta.cost.get("total_is_complete") else
           f"  (floor — unpriced: {', '.join(meta.cost.get('unpriced', []))})"))
    db.finish_run(meta)
    result = RunResult(meta=meta, mappings=mappings)
    # A run the portal cut short is never replayed as the answer: the next click must ask again.
    if settings.result_cache_enabled and run_reach.can_say_absent(reach):
        try:
            # Same configuration, same key, same file: a new live run replaces the old one.
            cache_f.write_text(result.model_dump_json(), encoding="utf-8")
            n = _prune_result_cache()
            if n:
                log(f"[cache] removed {n} stored result(s) from older code or past their TTL")
        except Exception:  # noqa: BLE001 — caching is best-effort
            pass
    return result
