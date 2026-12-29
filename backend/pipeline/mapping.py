"""ZONE 2d — provision → RDTII indicator mapping (retrieval-grounded).

For each indicator we retrieve candidate provisions, then ask the LLM to grade
ONLY what it was given (verbatim snippet + the indicator's legal test), forbidding
any conclusion not supported by the snippet. The model returns structured signals;
we never let it invent law text, article numbers, or URLs — those are carried from
extraction, not generation. That separation is the core anti-hallucination control.
"""
from __future__ import annotations

import collections
import hashlib
import os
import re
import threading
import time

from ..config import settings
from ..providers import get_llm_provider
from ..providers.llm_base import LLMProvider, LLMTerminalError
from ..rdtii import get_indicator, siblings
from ..rdtii.place_words import names_place
from ..schemas import DiscoveryTag, EvidenceMapping, Provision
from . import confidence, grade_cache, retrieval_budget, screen
from .retrieval import Retrieved, retrieve


def _select_retriever(indicators, provisions, top_k, llm, log):
    """Decide the Zone-2 retriever. Returns a precomputed {indicator_id: [Retrieved]}
    dict when LightRAG should drive retrieval, else None → the caller uses the per-indicator
    hybrid retriever. Honours settings.retriever (auto|hybrid|lightrag).

    auto = LightRAG when it is installed, a real (non-mock) indexing LLM + key are available,
    and the corpus is large enough to benefit (live-crawl scale, >= lightrag_min_provisions);
    else the built-in hybrid retriever. hybrid = always hybrid. lightrag = force LightRAG on
    every run (any corpus size) — handy for a demo. With a funded/local LLM the KG build is
    reliable; on a starved free key retrieve_all degrades to hybrid on ANY failure (never
    crashes), so enabling it is always safe."""
    mode = (settings.retriever or "auto").lower()
    if mode == "hybrid":
        return None
    from . import retrieval_lightrag
    has_key = bool(settings.openrouter_api_key or settings.openai_api_key or settings.gemini_api_key)
    base_ok = (retrieval_lightrag.available() and has_key
               and getattr(llm, "name", "mock") != "mock" and provisions)
    if not base_ok:
        return None
    if mode == "auto" and len(provisions) < settings.lightrag_min_provisions:
        # small corpus → grade-all on the hybrid path already covers everything; skip KG cost
        return None
    log(f"[retrieval] using LightRAG graph-RAG ({len(provisions)} provisions)")
    return retrieval_lightrag.retrieve_all(indicators, provisions, top_k=top_k, llm=llm, log=log)

_SYSTEM_HEAD = (
    "You are a legal-evidence grader for the UNESCAP RDTII 2.1 framework (Pillar 6 = "
    "cross-border data; Pillar 7 = domestic data protection). Decide whether ONE provision "
    "satisfies ONE TARGET indicator. The sibling indicators are close, so two errors are "
    "equally bad: OVER-ASSIGN (the snippet only MENTIONS the topic) and MISS (its operative "
    "rule DOES satisfy the target but you reject it because it also touches a neighbour).\n\n"
    "Steps:\n"
    "1. OPERATIVE RULE — one sentence: what binding rule does the snippet enact? Ignore "
    "definitions/recitals. It may enact several rules (a restriction AND an exception); note each.\n"
    "2. TARGET TEST — check the rule(s) against the TARGET's legal_test, OBEYING its "
    "'Distinguish from…' notes. satisfies_target=true ONLY for operative effect, not topical "
    "overlap or a bare definition.\n"
    "3. BETTER SIBLING — set better_sibling to a sibling id ONLY if NO rule satisfies the target "
    "AND a sibling clearly fits (the target is a mislabel). If the target is satisfied even "
    "partially, leave it null — one provision may map to several indicators. Sibling OVERLAP is "
    "expected and correct for localisation rules: a rule that data must be stored AND processed "
    "(or used, analysed) in the country, or must be stored there AND must not be provided abroad, "
    "is BOTH P6-I1 AND P6-I2; 'store it here, and transfer abroad only after a security "
    "assessment' is BOTH P6-I2 AND P6-I4 — RDTII scores such rules under both, so whichever is "
    "the target, satisfies_target=true and better_sibling=null. But a rule that ONLY fixes where "
    "data or a copy is stored is P6-I2 alone, not P6-I1. NEVER use better_sibling to force "
    "one-indicator exclusivity.\n"
    "4. relevant = satisfies_target AND better_sibling is null.\n"
    "5. legal_match (0..1): 1.0 = rule IS exactly this test; 0.7 = satisfies, minor wording gap; "
    "0.5 = one element of a multi-part test; <=0.3 = mention only (then satisfies_target=false).\n"
    "6. SCOPE — 'sectoral' means the instrument binds ONLY a narrow regulated sector (e.g. only "
    "licensed banks, telcos, insurers, healthcare providers). Scope matters ONLY for the "
    "comprehensive-framework indicator P7-I1 (a sectoral rule is NOT a general framework): there, "
    "flag scope_flag='SECTORAL_NOT_NATIONAL' and lower scope_alignment. For the LOCALISATION, "
    "storage, retention and government-access indicators a sectoral instrument STILL fully "
    "satisfies the test (e.g. a health-sector law banning records being held abroad is a valid "
    "P6-I1 answer) — keep scope_alignment HIGH and do NOT set scope_flag. A law of GENERAL "
    "application that binds every company, "
    "taxpayer or employer (e.g. a Companies/Corporations Act, Income Tax Act, Employment Act) is "
    "NATIONAL in scope — do NOT flag it sectoral. Note that the storage/retention indicators "
    "(P6-I2 local storage, P7-I3 minimum retention) are satisfied by requirements to keep records "
    "IN-COUNTRY or retain them for a minimum period — including business, accounting, tax and "
    "employment RECORDS — even though those records are not themselves labelled 'personal data'. "
    "Measures applying ONLY to GOVERNMENT data do NOT satisfy (RDTII excludes them).\n"
    "7. CITATION — the snippet may be a whole multi-subsection section. If the operative rule "
    "you relied on sits in ONE identifiable subsection/paragraph, set subsection to its bracketed "
    "citation copied VERBATIM from the snippet (e.g. '(2)' or '(3)(a)'). If it spans the whole "
    "section, several non-contiguous subsections, or the snippet has no subsection numbering, set "
    "subsection to null — never invent a subsection number the snippet doesn't literally show.\n"
    "8. LANGUAGE \n"
    "The snippet is the AUTHORITATIVE statute text and may NOT be in English; its language "
    "is given in <SNIPPET_LANGUAGE>. Read and reason over it AS WRITTEN. Do not translate it "
    "back to us, do not restate it, and never rewrite it into English: the verbatim text is "
    "what gets cited, and a translation would make the citation false. Your OUTPUT is a "
    "different matter — operative_rule and rationale must be written in ENGLISH whatever the "
    "snippet language, because the submission is English. `subsection` is the exception: copy "
    "it character-for-character from the snippet, keeping its own numbering and punctuation "
    "(Chinese drafting uses the full-width forms, not (1)(2)). A provision is judged on what "
    "it ENACTS, never on the language it is in — do not lower legal_match because the text is "
    "not English, and do not raise it because a word happens to resemble an English one.\n"
    "CONSERVATIVE DEFAULT: judge only the snippet; if you are unsure the rule truly meets the "
    "test, set satisfies_target=false (a precise MISS beats a wrong OVER-ASSIGN).\n"
    "rationale <=300 chars, EXACT format: 'This [section] [prohibits/requires/permits/"
    "establishes] [what]. Maps to [indicator] because [one-sentence legal logic].'\n\n"
    # NOT added here: "describe THIS snippet; never reuse an example's wording". Measured
    # 2026-09-27, it made deepseek-v4-flash accept 2 of 36 PDPA 7.1 gradings where the plain
    # prompt accepted 9 — and 7.1 has no second-pass check to fall back on. Copied example
    # rationales (28 of 51 kept 6.2 rows on 2026-09-26, none in 7.1) are replaced by the
    # checker's own rationale in `_grade` instead.
    # `operative_rule` IS A SPEED LEVER, AND MUST NOT BE CUT WITHOUT MEASURING FIRST.
    # Measured 2026-09-15 on the V100 host: decode costs 10 ms per output token and a typical
    # answer is 152 tokens, so generation is 1.45 s of a 2.22 s call — output length, not the
    # 3,900-token prompt, is what a call actually costs. Nothing downstream reads
    # `operative_rule`: it appears in this contract and nowhere else in the codebase, so
    # dropping it would cut roughly 12% off every first-time grading call for free.
    #
    # "For free" is the part that needs proving. It is STEP 1 of a nine-step chain that ends in
    # the verdict, so it is plausibly a reasoning scaffold rather than documentation, and
    # removing it could move `satisfies_target` on the borderline rows this prompt exists to
    # get right. `tools/replay_grade.py` answers that without a crawl. The repo has been here
    # before: three of the four P7-I3 rules that READING the refusals suggested were wrong.
    "Return ONLY this JSON: {operative_rule:str, satisfies_target:bool, better_sibling:str|null, "
    "relevant:bool, legal_match:0..1, scope_alignment:0..1, scope_flag:str|null, "
    "subsection:str|null, rationale:str}\n\n"
    "WORKED EXAMPLES (real RDTII items with verified answers — TARGET :: SNIPPET → JSON):\n"
)

# ── example 0: the Chinese-language demonstration, one per prompt version ──────────────────
# It is placed FIRST and left in the original Chinese on purpose: it DEMONSTRATES the language
# rule of step 8 (reason over the snippet as written, answer in English, never rewrite the
# snippet) instead of only stating it.
_EXAMPLE_ZH = {
    # v1 — China, Personal Information Protection Law art.40 → 6.2 local storage. RETIRED from
    # the default on 2026-12-19: it is a gold answer (the panel and the benchmark both cite PIPL
    # art.40 under 6.2 and 6.4), so the prompt carried one of the answers it is scored on. Kept
    # only so the old prompt can be re-run for ablation (GRADER_PROMPT_VERSION=v1).
    "v1": (
    "P6-I2 :: '关键信息基础设施运营者和处理个人信息达到国家网信部门规定数量的个人信息处理者，"
    "应当将在中华人民共和国境内收集和产生的个人信息存储在境内。确需向境外提供的，应当通过国家"
    "网信部门组织的安全评估。' → {\"operative_rule\":\"Requires critical-information-"
    "infrastructure operators and large-scale personal information processors to store "
    "domestically collected personal information inside China, with export permitted only "
    "after a state security assessment\",\"satisfies_target\":true,\"better_sibling\":"
    "null,\"relevant\":true,\"legal_match\":1.0,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"subsection\":null,\"rationale\":\"This Article requires "
    "personal information collected in China to be stored within the territory. Maps to P6-I2 "
    "because the operative rule fixes the STORAGE location in-country; the export route it "
    "leaves open is separately a P6-I4 conditional flow.\"}\n"
    ),
    # v2 — China, Several Provisions on Automobile Data Security Management (Trial) 2021,
    # art.11 → 6.2 local storage. Same teaching value as v1 — a Chinese snippet, a storage
    # mandate with a security-assessment export route (the 6.2 + 6.4 overlap) — and checked on
    # 2026-12-19 against both gold sources (`gold_items.load_gold_items("panel")` and
    # `("benchmark")`, every economy, every indicator, law names and URLs): no gold item cites
    # it. It also shows that the data need not be personal ("important data").
    "v2": (
    "P6-I2 :: '重要数据应当依法在境内存储，因业务需要确需向境外提供的，应当通过国家网信部门会同"
    "国务院有关部门组织的安全评估。' → {\"operative_rule\":\"Requires important data to be "
    "stored inside China, with export permitted only where business needs make it truly "
    "necessary and after a state security assessment\",\"satisfies_target\":true,"
    "\"better_sibling\":null,\"relevant\":true,\"legal_match\":1.0,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"subsection\":null,\"rationale\":\"This Article requires important "
    "data to be stored within the territory. Maps to P6-I2 because the operative rule fixes the "
    "STORAGE location in-country; the export route it leaves open is separately a P6-I4 "
    "conditional flow.\"}\n"
    ),
}

_EXAMPLES_REST = (
    # 1 — Armenia, Law on Protection of Personal Data 2015, Art.27 → 6.4 (NOT a ban)
    "P6-I4 :: 'Personal data may be transferred to other country by the data subject's consent... "
    "may be transferred to other state without the permission of the authorised body, where the "
    "given State ensures an adequate level of protection of personal data.' → {\"operative_rule\":"
    "\"Permits cross-border transfer on the data subject's consent or where the destination state "
    "ensures adequate protection\",\"satisfies_target\":true,\"better_sibling\":null,\"relevant\":"
    "true,\"legal_match\":0.95,\"scope_alignment\":1.0,\"scope_flag\":null,\"rationale\":\"This "
    "Article permits cross-border transfer on consent or destination adequacy. Maps to P6-I4 "
    "because transfer stays possible once a condition is met — conditional flow, not a ban (P6-I1).\"}\n"
    # 2 — Kazakhstan, Law No.94-V 2013, Art.12(2) → 6.2 local storage.
    #     Kazakhstan is NOT a supported economy (removed 2026-08-30, it is on no list the panel
    #     published). This stays because it is a worked example of a legal test, not a country
    #     declaration: it is the clearest short provision that separates "store it here" (6.2)
    #     from "run servers here" (6.3), and the prompt's behaviour is measured. Swapping it for
    #     a provision from a supported economy would mean re-validating the grader to gain
    #     nothing a reader of this file could see.
    "P6-I2 :: 'Personal data shall be stored by the owner and/or operator, as well as by a third "
    "party in a database located in the territory of the Republic of Kazakhstan.' → {\"operative_"
    "rule\":\"Requires personal data to be stored in a database located in Kazakhstan\",\"satisfies"
    "_target\":true,\"better_sibling\":null,\"relevant\":true,\"legal_match\":0.95,\"scope_"
    "alignment\":1.0,\"scope_flag\":null,\"rationale\":\"This Article requires personal data to be "
    "stored in a domestic database. Maps to P6-I2 because it is a local-storage obligation, not "
    "mandated local servers/infrastructure (P6-I3).\"}\n"
    # 2b — negative phrasing of local storage (ban-worded) → 6.2 STILL true, no better_sibling
    "P6-I2 :: 'The operator of the register must not hold or take the records, or process or "
    "handle information in the records, outside the country.' → {\"operative_rule\":\"Prohibits "
    "holding, taking or processing the records outside the country\",\"satisfies_target\":true,"
    "\"better_sibling\":null,\"relevant\":true,\"legal_match\":0.9,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"rationale\":\"This Section prohibits holding or processing the records "
    "outside the country. Maps to P6-I2 because forbidding offshore holding is the same obligation "
    "as requiring in-country storage; it also satisfies P6-I1 but that never displaces this "
    "target.\"}\n"
    # 3 — China, ride-hailing rules, Art.5 → 6.3 infrastructure
    "P6-I3 :: 'Any applicant... shall... ensure that the database of the network service platform "
    "is connected to the regulatory platform..., locate its servers within the territory of "
    "Mainland China; and maintain network security management systems.' → {\"operative_rule\":"
    "\"Requires ride-hailing operators to locate their servers within Mainland China to operate\","
    "\"satisfies_target\":true,\"better_sibling\":null,\"relevant\":true,\"legal_match\":0.9,"
    "\"scope_alignment\":1.0,\"scope_flag\":null,\"rationale\":\"This Article requires operators to "
    "site servers domestically. Maps to P6-I3 because mandating local physical infrastructure goes "
    "beyond where data is stored (P6-I2).\"}\n"
    # 4 — Bhutan, Code of Practice for Info Security/Cybersecurity 2024 → 7.2 cybersecurity
    "P7-I2 :: 'For remote access, the licensee must ensure connections have strong encryption...; "
    "develop a policy on cryptographic controls...; restrict data flow to one-way... to mitigate "
    "cybersecurity risks.' → {\"operative_rule\":\"Requires strong encryption, cryptographic "
    "controls and network-security measures to mitigate cybersecurity risks\",\"satisfies_target\":"
    "true,\"better_sibling\":null,\"relevant\":true,\"legal_match\":0.9,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"rationale\":\"These Sections require encryption, cryptographic controls "
    "and network-security duties. Maps to P7-I2 because these are cybersecurity obligations, not "
    "personal-data protection (P7-I1).\"}\n"
    # 5 — Singapore, Criminal Procedure Code 2010, s39 → 7.5 government access
    "P7-I5 :: 'A police officer or an authorised person investigating an arrestable offence may... "
    "access, inspect and check the operation of a computer... to search any data contained... and "
    "to make a copy of any such data.' → {\"operative_rule\":\"Empowers police to access, search "
    "and copy data on a computer when investigating an arrestable offence, on the officer's own "
    "authority\",\"satisfies_target\":"
    "true,\"better_sibling\":null,\"relevant\":true,\"legal_match\":0.9,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"rationale\":\"This Section gives police power to access, search and copy "
    "personal data with no warrant or court order required. Maps to P7-I5 because the access is "
    "not conditioned on authorisation by an independent judicial body.\"}\n"
    # 5b — the SAME indicator refusing the SAME subject matter, because a judge stands in the
    # way. 7.5 measures the ABSENCE of judicial oversight, so this pair is the only way to show
    # where the line falls; every other example in this block is an acceptance, and an
    # acceptance-only block taught the old reading, under which an economy scored worse for
    # HAVING due-process safeguards.
    "P7-I5 :: 'A Magistrate may, on application and on being satisfied that there are reasonable "
    "grounds, issue a warrant authorising a police officer to search the premises and seize any "
    "personal data found there. No search under this section may be carried out except under the "
    "authority of a warrant issued by a Magistrate.' → {\"operative_rule\":\"Allows search and "
    "seizure of personal data only under a warrant issued by a Magistrate\",\"satisfies_target\":"
    "false,\"better_sibling\":null,\"relevant\":false,\"legal_match\":0.3,\"scope_alignment\":1.0,"
    "\"scope_flag\":null,\"rationale\":\"This Section permits access to personal data only on a "
    "Magistrate's warrant. Does not map to P7-I5 because the indicator asks for access WITHOUT "
    "the authorisation of an independent judicial body, and that authorisation is mandatory "
    "here.\"}\n"
    # 6 — India, Digital Personal Data Protection Act 2023, s10 → 7.4 DPO/DPIA
    "P7-I4 :: 'The Significant Data Fiduciary shall (a) appoint a Data Protection Officer...; (b) "
    "appoint an independent data auditor...; (c) undertake... Data Protection Impact Assessment.' "
    "→ {\"operative_rule\":\"Requires a Significant Data Fiduciary to appoint a DPO and data "
    "auditor and conduct a DPIA\",\"satisfies_target\":true,\"better_sibling\":null,\"relevant\":"
    "true,\"legal_match\":0.95,\"scope_alignment\":1.0,\"scope_flag\":null,\"rationale\":\"This "
    "Section requires appointing a DPO and conducting a DPIA. Maps to P7-I4 because it imposes the "
    "DPO/DPIA accountability duties, distinct from the general framework (P7-I1).\"}"
)

# ── grading-prompt versions ───────────────────────────────────────────────────────────────
# A version names one whole grading SYSTEM prompt (today: which example 0 it carries). It
# exists so a change can be ablated by re-running the old version on the same regression set
# (`tools/indicator_confusion.py grade --config v1`), and it is recorded on every mapping
# (`retrieval_log`, "grader prompt vN") so a run JSON says which prompt produced it.
#
# The grade cache needs no separate bump: its key is the full SYSTEM and user text, so any
# version that changes a word misses every verdict stored under another. Changing the version
# constant without changing the text reuses verdicts — correctly, because they are the same
# question.
#
# A wording change to a LEGAL TEST is not a prompt version: `Indicator.legal_test` also feeds
# retrieval's BM25, dense and cross-encoder queries, whose parameters were swept against its
# present wording. A grader-only wording change belongs here, as text the prompt adds, and
# must be measured on `tools/indicator_confusion.py` first. None is kept as of 2026-12-19: the
# wrong-indicator diagnosis found no pattern of five or more grader errors to justify one.
PROMPT_VERSIONS: dict[str, dict] = {
    "v1": {"example_zh": "v1"},     # the prompt as it stood until 2026-12-19
    "v2": {"example_zh": "v2"},     # example 0 is no longer a gold answer
}
DEFAULT_GRADER_PROMPT_VERSION = "v2"


def grader_prompt_version() -> str:
    """The version in force: `GRADER_PROMPT_VERSION` in the environment (ablation), else the
    default. An unknown name fails loudly — silently grading with another prompt would make an
    ablation measure nothing."""
    v = (os.environ.get("GRADER_PROMPT_VERSION") or DEFAULT_GRADER_PROMPT_VERSION).strip()
    if v not in PROMPT_VERSIONS:
        raise ValueError(f"unknown GRADER_PROMPT_VERSION {v!r}; known: {sorted(PROMPT_VERSIONS)}")
    return v


def grading_system(version: str | None = None) -> str:
    """The grading SYSTEM prompt of `version` (default: the version in force)."""
    cfg = PROMPT_VERSIONS[version or grader_prompt_version()]
    return _SYSTEM_HEAD + _EXAMPLE_ZH[cfg["example_zh"]] + _EXAMPLES_REST


#: The default prompt, for callers that import the constant (evaluation tools, bakeoffs). The
#: pipeline itself calls `grading_system()` so the environment override reaches it.
SYSTEM = grading_system(DEFAULT_GRADER_PROMPT_VERSION)


def _diverse_shortlist(indicator_id, provisions, global_k, per_law_k, log, also=None):
    """Per-indicator candidate shortlist, capped at `global_k`, that no verbose law can
    monopolise. We RESERVE each law's own top-`per_law_k` (round-robin: every law's #1 before
    any law's #2), so a short on-point Act (My Health Records s77) is graded even when a
    485-section Act would fill a pure global top-k; then we fill the rest of the budget with
    the globally-best provisions. Total never exceeds global_k — the per-law guarantee is
    carved OUT of the budget, not added on top (which had ballooned it to ~60/indicator).

    At AU's live-crawl scale (18-26 discovered laws x per_law_k=3 = 54-78 reserved slots)
    the reservation phase alone can exceed global_k=40, so it runs out of budget PARTWAY
    through a rank pass. Bug fixed here: within each rank pass, candidates used to be added
    in dict/declaration order (by_law.values(), i.e. discovery order) — so whichever law's
    #2/#3 pick happened to be enumerated LATE silently lost its reserved slot to an earlier
    law's lower-scoring pick, not because it was less relevant. Confirmed on a live AU P6
    run: My Health Records s77 ranked #2 within its OWN law for P6-I1 (0.455, a solid
    mid-range score) yet never reached the LLM — purely a document-processing-order
    accident. Sort each rank pass by score before spending the remaining budget, so a
    budget-exhausted cutoff is score-fair, not order-dependent."""
    from collections import defaultdict
    chosen: dict[str, Retrieved] = {}

    by_law: dict[str, list] = defaultdict(list)
    for p in provisions:
        by_law[p.doc_id].append(p)

    # 1. reserved per-law slots, round-robin so no law is starved (caps at global_k)
    if per_law_k > 0 and len(by_law) > 1:
        per_law = [retrieve(indicator_id, lp, top_k=min(per_law_k, len(lp))) for lp in by_law.values()]
        depth = max((len(lst) for lst in per_law), default=0)
        for rank in range(depth):
            at_rank = sorted((lst[rank] for lst in per_law if rank < len(lst)),
                             key=lambda r: r.score, reverse=True)
            for r in at_rank:
                if len(chosen) >= global_k:
                    break
                chosen.setdefault(r.provision.provision_id, r)

    # 2. fill the remaining budget with the globally-best provisions
    if len(chosen) < global_k or also:
        ranked = retrieve(indicator_id, provisions, top_k=global_k, also=also)
        for r in ranked:
            if len(chosen) >= global_k:
                break
            chosen.setdefault(r.provision.provision_id, r)
        # 3. what the screening picked beyond the budget, best first
        limit = screen.PER_LAW.get(indicator_id)
        held = collections.Counter(r.provision.doc_id for r in chosen.values())
        for r in ranked if also else ():
            p = r.provision
            if p.provision_id in chosen or p.provision_id not in also:
                continue
            if limit is None or held[p.doc_id] < limit:
                chosen[p.provision_id] = r
                held[p.doc_id] += 1

    out = sorted(chosen.values(), key=lambda r: r.score, reverse=True)
    laws = len({r.provision.law_name for r in out})
    top = out[0] if out else None
    log(f"[retrieve] {indicator_id}: {len(out)} candidates from {laws} law(s)"
        + (f" — best: {top.provision.law_name[:28]} {top.provision.article_section} ({round(top.score,2)})" if top else ""))
    return out


def _siblings_block(ind) -> str:
    # Format kept mock-parseable (id :: title — desc :: terms :: legal_test): the offline
    # grader reads field [2] (terms); a real LLM also gets each sibling's legal_test [3] to
    # distinguish it from the target.
    lines = []
    for s in siblings(ind.indicator_id):
        terms = " | ".join(s.query_terms[:4])
        lines.append(f"{s.indicator_id} :: {s.title} — {s.description} :: {terms} :: {s.legal_test}")
    return "\n".join(lines)


def _snippet_language(prov: Provision) -> str:
    """The language the LLM should expect, named the way a person would say it."""
    from ..providers.ocr_languages import profile_for
    return profile_for(getattr(prov.economy, "value", prov.economy)).language


def _user_prompt(ind, prov: Provision) -> str:
    return (
        f"<TARGET_INDICATOR>{ind.indicator_id} — {ind.title}</TARGET_INDICATOR>\n"
        f"<INDICATOR_QUESTION>{ind.description}</INDICATOR_QUESTION>\n"
        f"<INDICATOR_SCOPE>{ind.scope}</INDICATOR_SCOPE>\n"
        f"<LEGAL_TEST>{ind.legal_test}</LEGAL_TEST>\n"
        f"<QUERY_TERMS>{' | '.join(ind.query_terms)}</QUERY_TERMS>\n"
        f"<SIBLINGS>\n{_siblings_block(ind)}\n</SIBLINGS>\n"
        f"<LAW>{prov.law_name} — {prov.article_section}</LAW>\n"
        f"<SNIPPET_LANGUAGE>{_snippet_language(prov)}</SNIPPET_LANGUAGE>\n"
        f"<SNIPPET>{prov.verbatim_snippet}</SNIPPET>\n"
        "Follow steps (1)-(9). Decide independently whether THIS provision satisfies the "
        "TARGET; only reject for a better sibling if the target is a genuine mislabel. "
        "Return the JSON object only."
    )


def _build_notes(prov: Provision, scope_flag: str | None, topical_ok: bool = True) -> str | None:
    """Template 'Notes' — flag unusual cases: scope, off-topic snippet, OCR quality, etc."""
    parts = []
    if prov.validity_note:
        parts.append(prov.validity_note)
    if scope_flag:
        parts.append(f"{scope_flag}: sectoral instrument — verify before treating as national.")
    if not topical_ok:
        parts.append("OFF_TOPIC_SNIPPET: snippet contains none of the pillar's concept terms — "
                     "likely a mis-mapping; verify the provision actually concerns this indicator.")
    if prov.ocr.used:
        mc = prov.ocr.mean_confidence
        if prov.ocr.provider == "markitdown":
            parts.append("Text extracted from PDF via MarkItDown; verify wording vs source.")
        else:
            parts.append(f"OCR-extracted via {prov.ocr.provider}"
                         + (f" (mean conf {mc:.2f})" if mc is not None else "") + "; verify wording vs source.")
    # A non-English Verbatim Snippet is deliberate — it is the authoritative statute text, and
    # translating it would make the citation false. Say so in the row, so a reviewer reading the
    # CSV knows the foreign text is the answer and not an extraction failure.
    lang = _snippet_language(prov)
    if lang != "English":
        parts.append(f"Verbatim snippet is the authoritative {lang} text (not translated); "
                     f"the rationale is in English.")
    # MY snippets come from the official English PDF; the Malay sibling is authoritative
    url = prov.source_url or ""
    if prov.economy.value == "MY" and url.lower().endswith("e.pdf"):
        parts.append(f"Official English translation (bilingual source); authoritative Malay text: {url[:-5]}.pdf")
    return " ".join(parts) or None


_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"]


def _format_last_amended(amendment_date: str | None, law_name: str | None) -> str | None:
    """'Month Year' when the month is verified, else 'Year'; never invents a month.
    'Original' (portal positively shows the law was never amended) passes through verbatim —
    the judges' Q&A: never-amended laws get "Original", not a blank and not the enactment
    year."""
    d = (amendment_date or "").strip()
    if d == "Original":
        return "Original"
    m = re.match(r"^((?:19|20)\d{2})-(\d{2})", d)
    if m:
        month = int(m.group(2))
        if 1 <= month <= 12:
            return f"{_MONTHS[month - 1]} {m.group(1)}"
    if re.match(r"^(?:19|20)\d{2}", d):
        return d[:4]
    yr = re.search(r"\b(19|20)\d{2}\b", law_name or "")
    return yr.group(0) if yr else None


class _CallBudget:
    """Thread-safe cap on cross-check calls per run (grading runs on a thread pool)."""

    def __init__(self, n: int):
        self.n = n
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self.n <= 0:
                return False
            self.n -= 1
            return True


def _build_crosscheck(primary: LLMProvider, log):
    """(second, tiebreak, primary_model, budget) — the cross-model panel for borderline
    rejections, or (None, ...) when disabled. openrouter-only: the panel needs distinct
    models behind one gateway; mock/local/single-model providers can't supply independent
    second opinions, and mock must stay deterministic for offline runs."""
    if not settings.crosscheck_enabled or primary.name != "openrouter":
        return (None, None, "", None)
    # A free run stays free: the panel is made of other models, and paid ones would bill it.
    if str(getattr(primary, "model_version", "")).endswith(":free") and not all(
            m.endswith(":free") for m in (settings.crosscheck_model,
                                          settings.crosscheck_tiebreak_model)):
        log("[crosscheck] disabled: the grader is a :free model and the panel models are paid")
        return (None, None, "", None)
    try:
        second = get_llm_provider("openrouter", model=settings.crosscheck_model)
        tiebreak = get_llm_provider("openrouter", model=settings.crosscheck_tiebreak_model)
    except Exception as e:  # noqa: BLE001 — no key / bad model → run without the panel
        log(f"[crosscheck] disabled ({type(e).__name__}: {e})")
        return (None, None, "", None)
    return (second, tiebreak, primary.model_version, _CallBudget(settings.crosscheck_max_calls))


def _relevant(graded: dict) -> bool:
    rel = graded.get("relevant")
    if rel is None:
        rel = bool(graded.get("satisfies_target")) and not graded.get("better_sibling")
    return bool(rel)


def _borderline_rejection(graded: dict) -> bool:
    """A rejection worth an independent second opinion: the grader itself signalled the
    provision is legally close — it named a sibling (the P6-I1/I2 overlap failure mode) or
    scored a material legal_match despite rejecting. Clear misses (no sibling, ~0 match)
    are never re-asked."""
    return bool(graded.get("better_sibling")) or float(graded.get("legal_match") or 0.0) >= 0.3


def _crosscheck_rejection(ind, prov, xc, log) -> dict | None:
    """Independent cross-model panel on a borderline verdict, in EITHER direction.

    Each call is a fresh, context-free request — the model never sees the primary's answer or
    ours — so this is majority voting over independent judgments, not persuading one model.
    Returns the OVERTURNING model's full graded response when the panel goes 2-1 against the
    primary, else None (the primary verdict stands).

    Conservative on any doubt in BOTH directions: budget spent, call error, or a failover
    landing the "independent" vote back on the primary model all leave the primary verdict
    alone. That is deliberately not symmetric in effect — an unresolved borderline acceptance
    stays a row and an unresolved borderline rejection stays absent — because the alternative
    is letting an infrastructure failure silently change the submission.
    """
    second, tiebreak, primary_model, budget = xc
    if second is None or budget is None or not budget.take():
        return None
    primary_relevant = False
    user = _user_prompt(ind, prov)
    try:
        g2 = second.complete_json(grading_system(), user)
    except Exception:  # noqa: BLE001 — an opinion call must never crash the run
        return None
    if not g2 or g2.get("_parse_error") or second.model_version == primary_model:
        return None                      # no usable INDEPENDENT vote → primary stands
    if _relevant(g2) == primary_relevant:
        log(f"[crosscheck] {ind.indicator_id} | {prov.article_section}: second model agrees "
            f"— rejected 2-0")
        return None
    # 1-1 split → a third, distinct model decides
    if tiebreak is None or not budget.take():
        return None
    try:
        g3 = tiebreak.complete_json(grading_system(), user)
    except Exception:  # noqa: BLE001
        return None
    if not g3 or g3.get("_parse_error") or tiebreak.model_version in (primary_model,
                                                                      second.model_version):
        return None
    if _relevant(g3) == primary_relevant:
        log(f"[crosscheck] {ind.indicator_id} | {prov.article_section}: rejection upheld 2-1")
        return None
    log(f"[crosscheck] {ind.indicator_id} | {prov.article_section}: overturned 2-1 "
        f"({second.model_version} + {tiebreak.model_version} vs {primary_model})")
    g2["_crosscheck_note"] = ("Accepted by cross-model majority (2-1): the primary grader "
                              "rejected, two independent models satisfied the legal test.")
    return g2


# ── second pass: check an ACCEPTANCE by quotation ─────────────────────────────────────────
# Why a second pass at all. Reading every row of the 2026-09-25 SG/MY/AU runs, about half of
# the accepted 6.x, 7.3 and 7.5 rows were wrong — a bank's transfer of BUSINESS as a 6.4 data
# transfer, a court-warrant search as 7.5 access, a bail section as 7.5 — and the confidence
# score could not tell them apart: the grader's own legal_match was 1.0 on PDPA s14(1)(b) filed
# under 6.4, and the wrong rows scored 0.81-0.86 like the right ones. A number the model
# chooses is not evidence. A QUOTE is: it either sits in the snippet or it does not, and the
# code — not the model — decides which.
#
# Why this is not the acceptance vote reverted on 2026-08-27 (see the note in _grade). That
# vote asked the same question again and took a majority, so a blind spot in the legal test
# was ratified rather than cancelled. This asks a DIFFERENT question — show me the words for
# each element — and the element list is written from the legal test, so where the test is
# right the check is anchored to it rather than to a second opinion. The element lists live
# beside each legal test in rdtii/indicators.py (`verify_elements`).
VERIFY_SYSTEM = (
    "You CHECK a finding made by another grader. It said the provision below satisfies the "
    "TARGET indicator of the UNESCAP RDTII 2.1 framework. Do not re-decide from impressions: "
    "for EACH required element, copy the exact words from the SNIPPET that establish it, or "
    "null if the snippet contains no such words. Judge ONLY the listed elements: do not add "
    "requirements of your own, and do not refuse a provision because it also does something "
    "else.\n"
    "Rules for quotes: copy CHARACTER-FOR-CHARACTER from the SNIPPET, in the snippet's own "
    "language, at most 40 words, one contiguous span. Never paraphrase, translate, or quote "
    "the legal test or the element description. A heading, a table-of-contents line or a "
    "definition alone does not establish an element.\n"
    "verdict = true only if EVERY element has a quote. reason: one English sentence naming the "
    "missing element if verdict is false, else what the provision does.\n"
    "rationale (only when verdict is true, else null): at most 300 characters of English, "
    "'This [Article/Section] [requires/prohibits/permits/empowers] [what THIS snippet enacts — "
    "its own data, actor, place or period]. Maps to [indicator id] because [what your quotes "
    "show].' Write it from your quotes alone; a sentence that would fit any other provision is "
    "wrong.\n"
    "Return ONLY JSON: {\"elements\":[{\"element\":int,\"quote\":str|null}],"
    "\"verdict\":bool,\"reason\":str,\"rationale\":str|null}"
)


def _verify_prompt(ind, prov: Provision) -> str:
    elements = "\n".join(f"{i}. {e}" for i, e in enumerate(ind.verify_elements, 1))
    return (
        # No LEGAL_TEST here, on purpose. With it, the checker re-read the whole test and added
        # requirements the elements do not state — it refused 39 of SG's 59 PDPA rows for 7.1
        # for "not establishing access, rectification, erasure AND portability".
        f"<TARGET_INDICATOR>{ind.indicator_id} — {ind.title}</TARGET_INDICATOR>\n"
        f"<REQUIRED_ELEMENTS>\n{elements}\n</REQUIRED_ELEMENTS>\n"
        f"<LAW>{prov.law_name} — {prov.article_section}</LAW>\n"
        f"<SNIPPET_LANGUAGE>{_snippet_language(prov)}</SNIPPET_LANGUAGE>\n"
        f"<SNIPPET>{prov.verbatim_snippet}</SNIPPET>\n"
        "Return the JSON object only."
    )


def _norm_quote(s: str) -> str:
    # Whitespace and the extraction sentinels differ between what the model echoes and what the
    # snippet holds (line breaks inside a sentence, a page mark mid-section); quotes and dashes
    # get "smartened" on the way back. None of that is a different quotation.
    s = re.sub(r"[\x1e\x0c]\d*\x0c?", " ", s)
    s = s.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                                   "‑": "-", "–": "-", "—": "-"}))
    return re.sub(r"\s+", " ", s).strip().casefold()


# Paragraph enumerators — "(a)", "(ii)", "1." at a clause start. Models drop them when they
# splice a quote together ("may — issue a written order" for "may —\n(a) issue a written order"),
# and that is still the statute's wording.
_ENUM_RE = re.compile(r"\(\s*[a-z0-9]{1,5}\s*\)|(?<![\w.])\d{1,3}\.(?=\s)", re.I)
_QWORD_RE = re.compile(r"\w+", re.U)


def _in_order_cover(piece: list[str], hay: list[str]) -> float:
    """Best fraction of `piece`'s words found IN ORDER inside one window of `hay` no longer than
    1.5x the piece — so a quote whose words are scattered across a whole section does not pass."""
    import difflib
    n = len(piece)
    if not n or not hay:
        return 0.0
    width = max(n + 2, int(n * 1.5))
    best = 0.0
    firsts = {w for w in piece[:3]}
    for start in (i for i, w in enumerate(hay) if w in firsts):
        win = hay[start:start + width]
        sm = difflib.SequenceMatcher(None, piece, win, autojunk=False)
        best = max(best, sum(b.size for b in sm.get_matching_blocks()) / n)
        if best >= 0.999:
            break
    return best


def quote_in_snippet(quote: str | None, snippet: str) -> bool:
    """True when `quote` is really in `snippet`. Exact after normalisation, or — because models
    drop enumerators and occasionally swap two words — at least 90% of its words in order inside
    one short window. An ellipsis-joined quote is checked piece by piece, and a piece of under 3
    characters is not evidence of anything."""
    if not quote:
        return False
    hay = _ENUM_RE.sub(" ", _norm_quote(snippet))
    hay = re.sub(r"\s+", " ", hay)
    hay_words = _QWORD_RE.findall(hay)
    parts = [p for p in (re.sub(r"\s+", " ", _ENUM_RE.sub(" ", _norm_quote(x))).strip()
                         for x in re.split(r"\.\.\.|…", quote)) if p]
    if not parts:
        return False
    for p in parts:
        if len(p) < 3:
            return False
        if p in hay:
            continue
        words = _QWORD_RE.findall(p)
        # No-space scripts (Chinese, Thai, Lao) come back as one "word" per clause, so the
        # word-level fallback cannot help them; they must match exactly.
        if len(words) < 4 or _in_order_cover(words, hay_words) < 0.9:
            return False
    return True


_SENTENCE_END_RE = re.compile(r"[.;。；](?=\s|$)|\n\s*\n")
_SENTENCE_REACH = 400      # characters either side: Thai and Lao mark no sentence end


def _sentence_around(quote: str, snippet: str) -> str:
    """The snippet's own sentence that holds `quote`, or "" when the quote is not there word for
    word. Models quote the subject of a rule and stop before its place: "Pengiriman Data Pribadi
    yang dikelola oleh…" of a sentence that goes on "ke luar wilayah negara Republik Indonesia"."""
    words = [re.escape(w) for w in quote.split()]
    m = re.search(r"\s+".join(words), snippet, re.I) if words else None
    if not m:
        return ""
    before = snippet[max(0, m.start() - _SENTENCE_REACH):m.start()]
    after = snippet[m.end():m.end() + _SENTENCE_REACH]
    starts = [x.end() for x in _SENTENCE_END_RE.finditer(before)]
    end = _SENTENCE_END_RE.search(after)
    return before[starts[-1] if starts else 0:] + m.group(0) + after[:end.start() if end else None]


def _check_once(ind, prov: Provision, llm) -> tuple[str, str, dict]:
    """One checker call → (outcome, reason); outcome is one of
         "pass"     every element quoted, every quote really in the snippet, verdict not false
         "doubt"    every element quoted and found, but the checker still said false
         "absent"   the checker could quote nothing for some element (it answered null)
         "unfound"  quotes were given but at least one is not in the snippet
         "error"    no usable answer"""
    # Cached on the same terms as the grading call: this checker is a pure function of
    # (model, VERIFY_SYSTEM, this prompt) at temperature 0, and it is a SECOND call per row —
    # so leaving it uncached would have meant a "fully cached" run still paying for a third of
    # its calls. Measured on the sample corpus: 144 grading calls came free and 64 checker
    # calls did not, until this.
    user = _verify_prompt(ind, prov)
    # `llm` here is duck-typed — this function's own tests pass stubs that define nothing but
    # `complete_json`. An object that cannot name its model cannot produce a safe cache key
    # (two different models would collide on one entry), so it is simply not cached.
    version = getattr(llm, "model_version", None)
    provider = getattr(llm, "name", None)
    cached = (grade_cache.get(version, VERIFY_SYSTEM, user, provider)
              if version and provider else None)
    if cached is not None:
        g = cached
    else:
        try:
            g = llm.complete_json(VERIFY_SYSTEM, user)
        except Exception as e:  # noqa: BLE001 — a check must never crash the run
            return "error", f"check failed: {type(e).__name__}", {}
        if version and provider:
            grade_cache.put(version, VERIFY_SYSTEM, user, g, provider)
    if not g or g.get("_parse_error"):
        return "error", "check returned no parseable answer", {}
    quotes = {}
    for el in g.get("elements") or []:
        try:
            quotes[int(el.get("element"))] = el.get("quote")
        except (TypeError, ValueError, AttributeError):
            continue
    n = len(ind.verify_elements)
    reason = str(g.get("reason") or "")[:240]
    null = [i for i in range(1, n + 1) if not quotes.get(i)]
    if null:
        why = f"element {', '.join(map(str, null))} not shown by the text"
        return "absent", (f"{why}: {reason}" if reason else why), quotes
    unfound = [i for i in range(1, n + 1) if not quote_in_snippet(quotes[i], prov.verbatim_snippet)]
    if unfound:
        return ("unfound", f"quote for element {', '.join(map(str, unfound))} is not in the snippet",
                quotes)
    # A place element needs words that NAME a place. On the MN pillar-6 run of 2026-09-29 the
    # checker quoted "хадгалах хугацаа болон байршил" (storage period and location), "Улсын
    # мэдээллийн санд" (in the State database) and "бусдад дамжуулж болно" (may transfer to
    # others) for it — each really in the snippet, none naming a country. If the whole snippet
    # names no place either, nothing can be quoted: a refusal. Otherwise the quote may just be
    # too short, so it is a doubt, asked once more like any other.
    k = ind.verify_place_element
    # A quote cut short of the place is completed from its own sentence, never from elsewhere.
    if k and k <= n and not names_place(quotes[k]) and not (
            g.get("verdict") is True and names_place(_sentence_around(quotes[k], prov.verbatim_snippet))):
        why = f"element {k} names no place inside or outside the country: “{str(quotes[k])[:80]}”"
        return ("absent" if not names_place(prov.verbatim_snippet) else "doubt"), why, quotes
    shown = "; ".join(f"{i}: “{str(quotes[i])[:80]}”" for i in range(1, n + 1))
    if g.get("verdict") is False:
        return "doubt", reason or shown, quotes
    rationale = g.get("rationale")
    if isinstance(rationale, str) and rationale.strip():
        quotes = {**quotes, "_rationale": " ".join(rationale.split())[:300]}
    return "pass", shown, quotes


def verify_mapping(ind, prov: Provision, llm) -> tuple[bool | None, str]:
    """(verdict, reason). None means the check could not settle it and the caller must leave the
    primary verdict alone rather than read silence as a refusal.

    Measured on the 2026-09-25 SG/AU/MY rows, and each rule below is there because the simpler
    rule lost a panel answer:
      • a quote the code cannot find is NOT a refusal. AU's PDF extraction interleaves columns,
        so TIA Act s178 reads "may authorise the came into existence before…"; the checker quoted
        the sentence as it should read, and refusing on that deleted the panel's own 7.5 answer.
        Unverifiable is None.
      • "every element quoted, verdict false" is asked AGAIN before it counts. My Health Records
        s77 was refused for 6.2 on one call and passed on the next with the same quotes; a
        refusal that does not repeat is noise. One that does repeat — a court-warrant search
        quoted for 7.5, a "not exceeding 5 years" cap quoted for 7.3 — is a refusal.
      • an element the checker cannot quote at all is a refusal on the first call: that is the
        shape of nearly every wrong row read (a business transfer under 6.4, a filing deadline
        under 7.3), and it did not remove a panel answer on any of the three economies."""
    if not ind.verify_elements:
        return _Verdict(None, "no element list for this indicator")
    outcome, why, quotes = _check_once(ind, prov, llm)
    if outcome == "doubt":
        outcome2, why2, quotes2 = _check_once(ind, prov, llm)
        if outcome2 == "pass":
            return _Verdict(True, why2, quotes2)
        if outcome2 in ("doubt", "absent"):
            return _Verdict(False, why)
        return _Verdict(None, f"checker split: {why}")
    if outcome == "pass":
        return _Verdict(True, why, quotes)
    if outcome == "absent":
        return _Verdict(False, why)
    return _Verdict(None, why)


class _Verdict(tuple):
    """(verdict, reason) — unpacks as a pair — carrying the VERIFIED quotes of a pass, which is
    what `subsection_from_quotes` narrows the citation with."""
    def __new__(cls, verdict, reason, quotes=None):
        self = super().__new__(cls, (verdict, reason))
        quotes = dict(quotes or {})
        #: the checker's own account of the row, written from its quotes (see `_grade`)
        self.rationale = quotes.pop("_rationale", "")
        self.quotes = quotes
        return self


# A subsection marker opens a line or follows the section's own "N.—": "(2) Subject to…",
# "16I.—(1) A designated…". Paragraph letters "(a)" are deliberately not subsections.
_SUBSECTION_MARK_RE = re.compile(r"(?:^|[—–-]|(?<=[.;:]))[ \t]*\((\d{1,3}[A-Z]{0,2})\)[ \t]",
                                 re.M)


def _quote_position(quote: str, snippet: str) -> int | None:
    """Where in `snippet` the first words of `quote` start — whitespace-tolerant, enumerators
    dropped as in quote_in_snippet — or None."""
    words = _QWORD_RE.findall(_ENUM_RE.sub(" ", _norm_quote(quote)))[:6]
    if len(words) < 3:
        return None
    pat = r"\W+(?:\(\s*\w{1,5}\s*\)\W*)?".join(re.escape(w) for w in words)
    m = re.search(pat, snippet, re.I)
    return m.start() if m else None


def _with_subsection(label: str, subsection: str) -> str:
    """"Section 26" + "(2)" → "Section 26(2)". A label that ends by saying WHERE its number stands
    ("Paragraph 9 (Module 3)", "Section 12 (part 1 of 2)") takes it after the number."""
    m = re.search(r" \([A-Za-z]+ [^()]+\)$", label or "")
    return f"{label[:m.start()]}{subsection}{m.group(0)}" if m else f"{label}{subsection}"


def subsection_from_quotes(quotes: dict, snippet: str) -> str | None:
    """The one subsection every verified quote sits in, or None.

    Why: deepseek-v4-flash answers `subsection: null` far more than qwen did — on 2026-09-26
    the share of kept SG/MY/AU rows cited below section level fell from ~90% to ~15%, while the
    panel cites "Companies Act s199(4)", "PDPA s26(1)", "s11(3)". The quotes the check verified
    locate the operative words exactly, so the subsection is READ OFF the text rather than
    asked for. When the quotes fall in different subsections, the rule spans them and the
    citation stays at section level — never guessed."""
    marks = [(m.start(1), m.group(1)) for m in _SUBSECTION_MARK_RE.finditer(snippet)]
    if not marks:
        return None

    def _sub(q):
        pos = _quote_position(str(q or ""), snippet)
        before = [label for at, label in marks if pos is not None and at <= pos]
        return before[-1] if before else None

    # ALL quotes in one subsection, or no subsection. Measured 2026-09-26 on 87 SG/AU/MY rows
    # that qwen had cited below section level: this rule agreed with qwen on 26 of 26 it
    # answered and left the rest at section level. "Take the subsection of the LAST (operative)
    # element" answered 79 but disagreed on 10 — including Companies Act s199(4), the panel's
    # own 6.2 citation, derived as (3). A wrong subsection is a false citation; section level
    # is merely coarse, so coarse wins.
    subs = {i: _sub(q) for i, q in quotes.items()}
    found = {s for s in subs.values() if s}
    if len(found) == 1 and None not in subs.values():
        return f"({found.pop()})"
    return None


def _mapping_id(run_id: str, indicator_id: str, provision_id: str) -> str:
    h = hashlib.sha1(f"{run_id}|{indicator_id}|{provision_id}".encode()).hexdigest()[:12]
    return f"map-{h}"


def _checker_llm(llm, log):
    """The model for the second-pass check: `settings.verify_model` on OpenRouter, else the
    grader itself (a mock or a local model is never swapped for a paid remote one)."""
    model = (settings.verify_model or "").strip()
    try:
        from ..providers.llm_openrouter import OpenRouterLLM
    except Exception:  # noqa: BLE001
        return llm
    if not model or not isinstance(llm, OpenRouterLLM) or model == getattr(llm, "_chosen", None):
        return llm
    if str(getattr(llm, "_chosen", "")).endswith(":free") and not model.endswith(":free"):
        log(f"[verify] second-pass check on the grader itself: {model} is paid and the "
            "grader is a :free model")
        return llm
    log(f"[verify] second-pass check on {model}")
    return OpenRouterLLM(settings.openrouter_api_key, model)


def map_provisions(
    run_id: str,
    provisions: list[Provision],
    pillar: int | None,
    indicators,
    source_texts: dict[str, str] | None = None,
    doc_tags: dict[str, DiscoveryTag] | None = None,
    llm: LLMProvider | None = None,
    top_k: int = 5,
    min_retrieval: float = 0.05,
    log=lambda *_: None,
    gaps: dict | None = None,
    shortlists: dict | None = None,
) -> list[EvidenceMapping]:
    """Grade every (indicator, shortlisted provision) pair and return the accepted mappings.

    `gaps`, when given, is filled with {indicator_id: (calls that failed or were never sent,
    calls planned)} for every indicator that lost at least one call — so the caller can tell
    "graded and found nothing" from "could not grade", which the CSV must not conflate.

    `shortlists`, when given, is filled with {indicator_id: [Retrieved, best first]} — the
    provisions this run put in front of the grader, for the absence step (`absence.py`).
    """
    llm = llm or get_llm_provider()
    checker = _checker_llm(llm, log)
    prompt_version = grader_prompt_version()
    system = grading_system(prompt_version)
    log(f"[mapping] grading prompt {prompt_version}")
    source_texts = source_texts or {}
    doc_tags = doc_tags or {}
    mappings: list[EvidenceMapping] = []
    failures = 0

    # ── circuit breaker ───────────────────────────────────────────────────────────────────
    # Shared by every grading worker. `stop` is set the moment a failure is known to be
    # systemic; workers that have not started yet return immediately instead of repeating a
    # doomed call. Without this, an exhausted key produced 968 identical 403s and a run that
    # looked like "the economy has no such law".
    # RLock, not Lock, and the difference is a hang: the failure paths below count under the
    # lock and then call _trip(), which takes it again. A plain Lock is not reentrant, so the
    # 25th consecutive failure deadlocked the worker holding it and every worker behind it —
    # the run stopped dead with no error, which is a worse failure than the one this whole
    # mechanism exists to report.
    breaker = {"stop": threading.Event(), "lock": threading.RLock(),
               "ok": 0, "bad": 0, "skipped": 0, "reason": "", "hint": "", "kind": "",
               "verified": 0, "refused": 0, "unsettled": 0}

    def _trip(reason: str, kind: str, hint: str) -> None:
        with breaker["lock"]:
            if not breaker["reason"]:
                breaker["reason"], breaker["kind"], breaker["hint"] = reason, kind, hint
        breaker["stop"].set()

    # retrieval backend: LightRAG graph-RAG at scale, else built-in hybrid (citations
    # preserved either way — the grader below still judges the verbatim snippet).
    _t_retr = time.perf_counter()
    ranked_by_ind = _select_retriever(indicators, provisions, top_k, llm, log)
    crosscheck = _build_crosscheck(llm, log)

    # Coverage policy. A small corpus (a sample run, a single Act) → grade EVERY provision
    # against EVERY indicator so nothing relevant is missed: the rubric rewards coverage and
    # one provision may legitimately satisfy several indicators. A large corpus (full live
    # crawl) → a retrieval shortlist whose size SCALES with the corpus (retrieve_fraction of
    # the provisions, floor retrieve_top_k) instead of a fixed cap, so long Acts aren't
    # under-covered yet the run stays tractable.
    n = len(provisions)
    grade_all = ranked_by_ind is None and n <= settings.grade_all_max_provisions
    eff_top_k = top_k
    budget_note = ""
    if ranked_by_ind is None and not grade_all:
        # recall-safe shortlist: scale gently with the corpus but clamp to [floor, cap] so a
        # 1200-provision crawl grades ~40/indicator (not 360) — the rerank already front-loads
        # the relevant provisions, so a bigger shortlist only adds latency + cost, not recall.
        # The clamp is PER ECONOMY where it has been measured (retrieval_budget), because the
        # single fitted curve over-spends badly on the economies whose targets rank high.
        econ = str(provisions[0].economy.value if hasattr(provisions[0].economy, "value")
                   else provisions[0].economy) if provisions else None
        eff_top_k, budget_note = retrieval_budget.shortlist_size(econ, n, top_k)
    if ranked_by_ind is None:
        # The budget's justification goes at the END, after the shape of the work. Spliced
        # into the middle it ran straight into the corpus size — "…than the untuned default of
        # 6752 provisions x 9 indicators" — which reads as one clause and means nothing.
        if grade_all:
            log(f"[mapping] grade-all: every {n} provisions x {len(indicators)} indicators")
        else:
            log(f"[mapping] retrieval shortlist over {n} provisions x {len(indicators)} "
                f"indicators = {eff_top_k * len(indicators)} grading calls · {budget_note}")

    # ── build the (indicator, retrieved-provision) work list ──────────────────────────────
    work: list[tuple] = []
    screened: dict[str, set[str]] = {}
    if ranked_by_ind is None and screen.wanted(llm, n):
        _t_screen = time.perf_counter()
        screened = screen.screen(provisions, llm, log, indicators)
        log(f"[timing] screening {time.perf_counter() - _t_screen:.1f}s")
    for ind in indicators:
        picked = screened.get(ind.indicator_id) or set()
        # LightRAG candidates when available, else (or when it returned nothing for this
        # indicator — e.g. the KG build was rate-limited) fall back to the hybrid retriever
        # so a retrieval-backend hiccup never silently drops an indicator's mappings.
        candidates = ranked_by_ind.get(ind.indicator_id) if ranked_by_ind is not None else None
        if not candidates:
            if grade_all:
                # every provision is a candidate; keep its real retrieval score (so confidence
                # stays meaningful) where the retriever surfaced it, default 0 for the rest —
                # but grade them ALL rather than dropping any below a top-k or score floor.
                scored = {r.provision.provision_id: r
                          for r in retrieve(ind.indicator_id, provisions, top_k=n)}
                candidates = [scored.get(p.provision_id)
                              or Retrieved(provision=p, score=0.0, raw_context=p.verbatim_snippet, log=[])
                              for p in provisions]
            else:
                candidates = _diverse_shortlist(ind.indicator_id, provisions, eff_top_k,
                                                settings.retrieve_per_law_k, log, also=picked)
        for rank, r in enumerate(candidates, 1):
            if grade_all or r.score >= min_retrieval or r.provision.provision_id in picked:
                work.append((ind, r, rank))
                if shortlists is not None:
                    shortlists.setdefault(ind.indicator_id, []).append(r)

    # ── grade each pairing (one independent LLM call) concurrently ────────────────────────
    def _grade(item):
        ind, r, rank = item
        prov = r.provision
        if breaker["stop"].is_set():
            with breaker["lock"]:
                breaker["skipped"] += 1
            return ("SKIP", ind.indicator_id)
        user = _user_prompt(ind, prov)
        # A verdict already given by THIS model for THIS exact prompt. Checked before the call
        # and before the breaker's accounting, because a cache hit is neither a success nor a
        # failure of the provider — counting it as `ok` would let a fully-cached run hold the
        # breaker open on a dead endpoint.
        cached = grade_cache.get(llm.model_version, system, user, llm.name)
        if cached is not None:
            graded = cached
        else:
            try:
                graded = llm.complete_json(system, user)
            except LLMTerminalError as e:
                # The provider has told us the NEXT call fails the same way. Stop the run's
                # grading here rather than proving it 900 more times.
                _trip(str(e)[:200], e.kind, e.hint)
                return ("FAIL", f"{e.kind}: {e}"[:160], ind.indicator_id, prov.provision_id)
            except Exception as e:  # noqa: BLE001 — one rate-limited call must not crash a run
                reason = f"{type(e).__name__}: {e}"[:160]
                with breaker["lock"]:
                    breaker["bad"] += 1
                    # Nothing has EVER worked and we are this far in: the fault is systemic,
                    # not per-provision. Trip on the count rather than on any one error's
                    # wording, so a provider reporting its outage in prose we have never seen
                    # still stops.
                    if breaker["ok"] == 0 and breaker["bad"] >= settings.mapping_failure_breaker:
                        _trip(reason, "systemic",
                              "no grading call has succeeded — check the LLM provider, key and network")
                return ("FAIL", reason, ind.indicator_id, prov.provision_id)

        # An empty or unparseable response is a FAILED call, not a considered rejection.
        # Treating it as "not relevant" silently deleted known-good mappings: a reasoning
        # model whose thinking overran the token budget returned truncated/empty JSON, and
        # the row vanished with zero warnings (live case: Insurance Act 49Q → P6-I2 lost on
        # ~2/3 of runs). Route it through the failure path so it's counted and surfaced.
        # It also counts against the breaker: a model whose every answer is truncated is just
        # as systemically broken as one that refuses to answer, and costs the same money.
        if not graded or graded.get("_parse_error"):
            reason = "empty/unparseable LLM response (likely reasoning-token truncation)"
            with breaker["lock"]:
                breaker["bad"] += 1
                if breaker["ok"] == 0 and breaker["bad"] >= settings.mapping_failure_breaker:
                    _trip(reason, "truncation",
                          "no grading call has returned parseable JSON — raise "
                          "OPENROUTER_MAX_TOKENS or pick a non-reasoning model")
            return ("FAIL", reason, ind.indicator_id, prov.provision_id)
        if cached is None:
            # Only a REAL call counts toward the breaker, and only a real call is worth
            # storing. Re-writing a hit would rewrite an identical file on every run.
            with breaker["lock"]:
                breaker["ok"] += 1
            grade_cache.put(llm.model_version, system, user, graded, llm.name)

        # relevant = satisfies the target AND not a mislabel for a better sibling. Prefer the
        # model's explicit `relevant`; else derive it (real LLMs return satisfies_target/
        # better_sibling; the offline mock returns `relevant` directly).
        # Borderline REJECTIONS get an independent cross-model panel; an overturn replaces
        # `graded` with the accepting model's response.
        #
        # Voting on borderline ACCEPTANCES was tried (2026-08-27) to stop one sampling of one
        # model deciding whether a row existed, and REVERTED the same day once the run-to-run
        # instability was actually diagnosed. It was not sampling noise: it was two blind spots
        # in the indicator definitions, and each made a MAJORITY of models wrong in the same
        # direction. Voting on that does not cancel the error, it ratifies it — the reverted
        # code was observed removing the panel's own answer for Mongolia 6.4 ("acceptance
        # OVERTURNED 2-1" on the Personal Data Protection Law article 14) on two wrong votes.
        # A majority is only worth taking where the members fail INDEPENDENTLY; a shared
        # definitional gap is a common-mode failure and defeats the premise.
        #
        # The asymmetry that remains is therefore deliberate. An overturned rejection ADDS a
        # row a reviewer then reads; a wrongly-overturned acceptance silently deletes evidence,
        # and nothing downstream can notice it is gone.
        if not _relevant(graded):
            overturned = (_crosscheck_rejection(ind, prov, crosscheck, log)
                          if _borderline_rejection(graded) else None)
            if overturned is None:
                return None
            graded = overturned

        legal_match = float(graded.get("legal_match", 0.0) or 0.0)
        scope_alignment = float(graded.get("scope_alignment", 0.0) or 0.0)
        scope_flag = graded.get("scope_flag") or None
        rationale = graded.get("rationale", "")

        # Citation granularity (per-mapping, not per-extraction — the same section can be cited
        # at different subsections for different indicators, or as a whole for another). Only
        # trust a subsection the grader returns if it's a well-formed bracketed ref AND literally
        # appears in the snippet — same "carried from extraction, not generation" rule as the law
        # text itself applies to citations: never let the model invent a subsection number.
        subsection = (graded.get("subsection") or "").strip()
        check = None
        if settings.verify_enabled and ind.verify_elements:
            check = verify_mapping(ind, prov, checker)
            if not subsection and check[0] is True:
                subsection = subsection_from_quotes(check.quotes, prov.verbatim_snippet) or ""
            # The grader's rationale is replaced by the checker's on a pass. deepseek-v4-flash
            # copied worked-example rationales (31 of 1,204 kept rows on 2026-09-26 began with an
            # example's exact sentence) and wrote "requires appointing a DPO" for a
            # law-enforcement access rule; the checker writes from the quotes it just proved.
            if check[0] is True and check.rationale:
                rationale = check.rationale
        article_section = prov.article_section
        if subsection and re.fullmatch(r"(?:\(\w{1,4}\))+", subsection):
            first_group = subsection[:subsection.index(")") + 1]
            if first_group in prov.verbatim_snippet:
                article_section = _with_subsection(prov.article_section, subsection)

        xc_note = graded.get("_crosscheck_note")
        src_text = source_texts.get(prov.doc_id, prov.verbatim_snippet)
        grounding = confidence.snippet_grounding(prov.verbatim_snippet, src_text)
        ctx_before, ctx_after = "", ""
        if prov.char_span and src_text:
            s0, s1 = prov.char_span
            ctx_before = src_text[max(0, s0 - 300):s0]
            ctx_after = src_text[s1:s1 + 300]
        # Sectoral scope only disqualifies for the comprehensive-framework indicator (P7-I1); for
        # localisation/storage/retention/access a sectoral law is a valid answer, so don't cap it.
        apply_scope_cap = ind.indicator_id in confidence.SCOPE_SENSITIVE_INDICATORS
        # Topical guard: a snippet with no pillar concept vocabulary is almost certainly a
        # fabricated mapping (weak grader inventing a reading of off-topic boilerplate).
        # The guard is a word list, so words the checker quoted from the snippet outrank it: 36
        # rows with every element quoted ("kept at the registered office", "in Australia") were
        # discarded by it on the runs of 2026-12-27.
        topical_ok = (confidence.topical_grounded(prov.verbatim_snippet, ind.pillar)
                      or (check is not None and check[0] is True))
        breakdown = confidence.score(
            retrieval_score=r.score, legal_match=legal_match, grounding=grounding,
            scope_alignment=scope_alignment, scope_flag=scope_flag,
            apply_scope_cap=apply_scope_cap, topical_ok=topical_ok,
        )
        check_note = None
        if check is not None:
            verdict, why = check
            breakdown = confidence.apply_verification(breakdown, verdict, why)
            if verdict is False:
                check_note = f"Second-pass check refused: {why}"[:300]
            with breaker["lock"]:
                breaker["verified" if verdict else
                        "refused" if verdict is False else "unsettled"] += 1
        _last_amended = _format_last_amended(prov.amendment_date, prov.law_name)
        status = confidence.route(breakdown.final)
        if status.value == "auto_accepted":
            # A structured, parseable line — the dashboard's "results so far" panel renders
            # these live as they complete, so a researcher can start reading high-confidence
            # hits during the run instead of waiting for the whole thing to finish.
            log(f"[result] {ind.indicator_id} | {prov.law_name[:60]} — {article_section} | "
                f"{breakdown.final:.2f}")
        return EvidenceMapping(
            mapping_id=_mapping_id(run_id, ind.indicator_id, prov.provision_id),
            run_id=run_id, economy=prov.economy, pillar=ind.pillar, indicator_id=ind.indicator_id,
            law_name=prov.law_name, law_number=prov.law_number,
            last_amended=_last_amended,
            article_section=article_section, location_ref=prov.location_ref,
            verbatim_snippet=prov.verbatim_snippet, source_url=prov.source_url,
            mapping_rationale=(rationale or "")[:300], confidence_score=breakdown.final,
            discovery_tag=doc_tags.get(prov.doc_id, DiscoveryTag.KNOWN),
            coverage=("Sectoral" if scope_flag else "Horizontal"),
            notes=" ".join(filter(None, [_build_notes(prov, scope_flag, topical_ok), xc_note,
                                         check_note])) or None,
            review_status=status,
            provision_id=prov.provision_id, source_pdf_path=prov.source_pdf_path,
            raw_context=r.raw_context, raw_context_before=ctx_before, raw_context_after=ctx_after,
            confidence=breakdown, ocr=prov.ocr, model_version=llm.model_version,
            # "shortlist rank=" must stay LAST: the [rank] summary below and tools/stage_ledger
            # read it from there.
            retrieval_log=[*r.log, f"grader prompt {prompt_version}", f"shortlist rank={rank}"],
            scope_flag=scope_flag,
        )

    _retr_secs = time.perf_counter() - _t_retr   # retrieval + shortlist/work-list build
    _t_grade = time.perf_counter()
    # Ask the PROVIDER, not the setting. A cloud endpoint's ceiling is its rate limit; a
    # self-hosted pool's is its node count, and the two want different numbers. Falling back to
    # the setting keeps every provider that has no opinion behaving exactly as before.
    try:
        concurrency = int(llm.suggested_concurrency())
    except Exception:                    # noqa: BLE001 — a provider without the method is fine
        concurrency = int(settings.mapping_concurrency)
    # Say what the pool turned out to be. Twelve of the thirteen addresses configured on the
    # deploy host had left the network, and the run's only symptom was that grading took hours
    # — "slow" and "gone" are indistinguishable from the outside unless something says so.
    try:
        log(llm.pool_report())
    except Exception:                    # noqa: BLE001 — a provider without one says nothing
        pass
    workers = max(1, min(concurrency, len(work) or 1))
    if workers > 1 and work:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_grade, work))
    else:
        results = [_grade(it) for it in work]
    _grade_secs = time.perf_counter() - _t_grade
    attempted = len(work) - breaker["skipped"]
    log(f"[timing] mapping: retrieval/build {_retr_secs:.1f}s · LLM grading {_grade_secs:.1f}s "
        f"({attempted} calls, {workers}-way, {attempted/_grade_secs:.2f} calls/s"
        + (f", {breaker['skipped']} not attempted" if breaker["skipped"] else "") + ")"
        if work and _grade_secs > 0 else
        f"[timing] mapping: retrieval/build {_retr_secs:.1f}s · {attempted} grading calls")

    first_reason = ""
    planned = collections.Counter(ind.indicator_id for ind, _r, _k in work)
    lost: collections.Counter = collections.Counter()
    for res in results:
        if res is None:
            continue
        if isinstance(res, tuple) and res[0] == "SKIP":
            lost[res[1]] += 1
            continue
        if isinstance(res, tuple):  # ("FAIL", reason, ind, prov)
            lost[res[2]] += 1
            failures += 1
            first_reason = first_reason or res[1]
            if failures <= 3:
                log(f"[warn] LLM call failed ({res[1]}); skipping {res[2]}/{res[3]}")
            continue
        mappings.append(res)
    if breaker["reason"]:
        # The breaker tripped: the provider itself classified the fault, so report THAT rather
        # than guessing from the wording of an error string. This line is the difference
        # between "your key is broken" (it was not) and "your key's daily spend cap is used
        # up" (it was), and between one wasted call and nine hundred.
        skipped = breaker["skipped"]
        log(f"[error] grading stopped after {failures} failed call(s) — {breaker['kind']}: "
            f"{breaker['reason']}")
        log(f"[error] what to do: {breaker['hint'] or 'see the message above'}"
            + (f" · {skipped} of {len(work)} pairings were not attempted, so this run's "
               f"coverage is INCOMPLETE — it is not evidence that the economy has no such law."
               if skipped else ""))
    elif failures:
        # Surface the ACTUAL first-failure reason (auth vs truncation vs rate-limit) instead
        # of always blaming rate limits — a dead API key looks nothing like a 429.
        if "quota" in first_reason:
            hint = "the key's spend limit is used up — check the cap/reset window, or use another key"
        elif "401" in first_reason or "auth" in first_reason or "rejected" in first_reason:
            hint = "check the LLM key/provider"
        elif "truncation" in first_reason or "unparseable" in first_reason:
            hint = "responses truncated/unparseable — try raising OPENROUTER_MAX_TOKENS"
        else:
            hint = "possible rate limits — try a paid key or fewer pillars"
        log(f"[warn] {failures} of {len(work)} LLM call(s) failed and were skipped ({hint})")
    if gaps is not None:
        gaps.update({i: (n, planned[i]) for i, n in lost.items()})
    if breaker["verified"] or breaker["refused"] or breaker["unsettled"]:
        log(f"[verify] second-pass check on accepted rows: {breaker['verified']} quoted, "
            f"{breaker['refused']} refused (quarantined), {breaker['unsettled']} unsettled "
            f"(held for review)")
    # Where in the shortlist each surviving row came from — the evidence any change to the
    # shortlist size has to be argued from (see retrieve_max_top_k in config).
    for ind in indicators:
        ranks = sorted(int(m.retrieval_log[-1].rsplit("=", 1)[1]) for m in mappings
                       if m.indicator_id == ind.indicator_id
                       and m.review_status.value != "quarantined"
                       and m.retrieval_log and m.retrieval_log[-1].startswith("shortlist rank="))
        if ranks:
            log(f"[rank] {ind.indicator_id}: kept rows came from shortlist ranks "
                f"{','.join(map(str, ranks))} of {planned[ind.indicator_id]}")
    # most confident first
    mappings.sort(key=lambda m: m.confidence_score, reverse=True)
    return mappings
