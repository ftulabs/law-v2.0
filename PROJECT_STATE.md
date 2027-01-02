# VeriTrade — Project State

**The file to read first, in any session, before doing anything else.**
It carries what a new session cannot re-derive from the code: what the panel actually
requires, what has been decided and why, what is measured, and what is still owed.

`CLAUDE.md` explains how the system is BUILT. This file records where the PROJECT stands.
When the two disagree about a fact, this file is the newer one — fix CLAUDE.md, don't fork it.

---

## How to keep this file useful

1. **Read** §1–§3 at the start of a session. That is the briefing.
2. **Update** at the end of a session: tick what you finished, add what you learned, record
   any decision that a future session would otherwise re-litigate.
3. **One line per item.** A checklist entry is a claim, a file path and a status — not a
   narrative. If it needs a paragraph it needs a `docs/` page, and this file links to it.
4. **Prune on a schedule.** Whenever §5 (Recently done) exceeds ~15 lines, delete everything
   older than the last two milestones: it is already in git history. Whenever an entry in §4
   stops being true, delete it rather than annotating it — a stale warning is worse than none.
5. **Never record a number without where it was measured.** "SG needs k=40" is an opinion.
   "SG prov-recall 1.000 at k=40, `logs/sweep_final.json`, 2026-08-19" is a fact.

---

## §1 The panel's rules — verified against `Finalist Orientation/` (2026-08-27)

Source of truth: `Finalist Orientation/Finalist Orientation_Slide.pdf` + `Meeting notes.docx`.
Read them before trusting any restatement, including this one.

| | |
|---|---|
| **Country list** | **8**: China, India, Indonesia, Lao PDR, Mongolia, Russian Federation, Thailand, **Timor-Leste** |
| **Mandatory** | Singapore, Malaysia, Australia (always, in addition to the 8) |
| **Minimum coverage** | **6 economies**: the 3 mandatory + **at least 3** from the list of 8. More scores higher, but "quality over breadth" |
| **Language** | at least 3 of the new countries must be non-English / non-standard formats; **Timor-Leste carries a bonus** for difficulty |
| **Pillars** | 6 and 7 mandatory; further RDTII domains score extra (C1b) |
| **Live test** | **15 Oct, sealed**, announced at the start of the hour, "draws from any listed country, any pillar" → **11 possible economies** |
| **Second pass** | the tool must re-process **already-downloaded** documents without re-fetching — the live test may require it |
| **Engines** | declared on 30 Sep are **frozen**; at least **one must be open-weight** |
| **Code freeze** | 30 Sep · **Grand Finale** 15 Oct, Bangkok |
| **Deliverables (30 Sep)** | submission Word doc · evidence workbook (13 Round-1 columns **+ Language of Source**) · working UI + 5-min walkthrough · public repo at a release tag, Apache 2.0, deployable from its own docs in under 30 min |
| **On 15 Oct only** | live-test evidence files, a comparable output from the **second** engine, and the live-test short note |

**Rubric** (100): C1a jurisdiction 15 · C1b domains 15 · C1c language 10 · C2a mapping
consistency 10 · C2b citation fidelity 10 · C3a audit / human-in-the-loop 10 · C3b UI+export 5 ·
C4a handover 8 · C4b no vendor lock-in 7 · C5 live test 10 (discovery 6 + engine swap 4).

> **Corrected in code 2026-08-28, finished 2026-08-30.** The old `LIVE_TEST_NINE` listed nine
> economies including Viet Nam and Kazakhstan, which are on no list the panel published, and
> omitted Timor-Leste, which is on it and carries the bonus. The "final-round instructions"
> quoted in that constant's comment appear in no document in this repo; the orientation material
> is gitignored, so it was never opened and the list was inferred instead. The code now has
> `FINAL_ROUND_LIST` (the panel's 8) and `LIVE_TEST_POOL` (those 8 + the mandatory 3).
> **Viet Nam and Kazakhstan are removed outright** — enum, UN names, aliases, portal lanes,
> language profiles, native query terms, map polygons and tests. Timor-Leste has all of those.

---

## §2 Where the run actually stands

| Economy | Lane | Corpus built | Labels | Budget measured | End-to-end |
|---|---|---|---|---|---|
| SG | portal adapter, verified | yes (14,610 prov) | yes | **cap 80** (prov+law recall 1.000 from k=40) | 2026-08-28 · **7/7** at 760 calls |
| AU | portal adapter, verified | yes (18,262) | yes | **cap 450** — genuinely needs the depth (1.000 only from k=300) | 2026-08-28 · **8/8** |
| MY | portal adapter, verified | yes (14,903) | yes | **cap 150** (law recall 1.000 from k=80; prov flat 0.875 at every k) | 2026-08-28 · robots carve-out landed: 489 → 5,931 provisions |
| CN | `cn_portal` adapter, verified (+ `search.cac.gov.cn` browser-lane pass) | eval, 10 docs / 251 prov (10 shells, 3 dead links) | yes | no | **2026-08-30 · 8/9 answer-key indicators** |
| IN | 5 lanes, unverified | eval, 11 docs / 222 prov (**20 failed: link rot + robots**) | yes | no | **2026-08-30 · 7/8** |
| MN | 1 lane, unverified | eval, 4 docs / 397 prov | yes | no | **2026-08-30 · 6/8** |
| TH | `th_law_api` adapter, verified | eval, 6 docs / 206 prov | yes | no | **2026-09-26 · 135 rows** (PDPA 28/41, CCA ๒๖ auto) · not scored vs key |
| ID | `id_bpk` adapter + stealth browser (BPK Cloudflare challenge) | eval, 11 docs / 252 prov | yes | no | **2026-09-27 · 35 docs, 138 rows** · not scored vs key |
| LA | `la_gazette` adapter, verified | eval, 2 docs / 226 prov | yes | no | **no** |
| RU | `pravo.gov.ru` adapter (current redaction) | eval, 3 docs / **2 prov** ⚠ garant blocks, IPS unreachable | yes | no | **2026-09-26 · 99–114 rows** (152-FZ art. 18 → 6.2 auto) · not scored vs key |
| **TL** | `tl_gazette` adapter, verified | no | **impossible** (no database sheet) | no | reachable only |

"Labels" = rows parsed from the panel's own databases by `backend/eval/ground_truth.py`
(223 rows / 10 economies / 90 indicator-pairs). "eval" corpora are seeded from the panel's own
citations by `backend/corpus/catalogue_database.py` — an EVALUATION corpus, never discovery: the
live pipeline imports nothing from `backend/corpus`, and a test pins that. SG/AU/MY are built
from their real portal enumerators and are the only ones whose numbers are self-contained.

---

## §3 Open work — the checklist

Priority order. `[ ]` not started · `[~]` in progress · `[x]` done (move to §5 and prune).

### Next direction — set by the team 2026-12-19 (order: C first, then B, then A)

> **Reviewed the same day — read [`docs/next-direction-2026-12.md`](docs/next-direction-2026-12.md)
> before acting on C/B/A below.** It proposes the stored corpus (`docs/precompute-corpus.md`,
> L4–L6 unwired) as the backbone for all three, a measurement phase first, and lists four
> decisions the team still owes. The C/B/A order below is the team's original; the review's
> phase order is NOT yet approved.
>
> **Decided 2026-12-19:** the hackathon is over — this is now a research harness for a paper,
> so §1's panel rules are history, not constraints. **All paid LLM grading is ON HOLD** (cost);
> near-term work is the zero-API part of the plan. Periodic runs + corpus store go on the Sager
> host (the whole machine is off Tailscale since ~2026-12-15, not just `cloudflared`; the team
> restarts it). Grading moves to the team's own `ml` host, which now serves `Qwen4-35B-A3B` —
> `.env` still names the old model and must be fixed before any local-grader run.
>
> **Paper constraints (read `research/PROGRESS.md` — a private repo nested at `research/`):**
> the product side opens answer-key labels for **pillars 6 and 7 only**; pillars 8, 9, 12 are
> held out and every other pillar is unassigned, so neither is parsed, whatever item C below
> says about "extend `ground_truth.py` first". Harness freeze (`harness-v1` tag) is the first
> week of January 2027; submission 28 January. Every new component needs an off switch for
> ablation. The DTRI benchmark is already built under `research/benchmark/`. Plan re-cut:
> `docs/next-direction-2026-12.md` §7.

- **All twelve pillars, one indicator at a time (team decision 2026-12-30).** One row per provision
  stays; a provision that only mentions the subject goes to that indicator's extended reference.
  Measured 2027-01-01. **Pillars 6-7**, measures of the dev split found in the nine graded economies:
  217 of 362 (RU 19/28, AU 13/21, IN 37/60, MN 3/7, TH 42/66, MY 22/38, ID 35/74, SG 15/21, CN 31/47);
  LA ran end to end for the first time (25 documents, 61 accepted: 32 main, 29 reference; no key to
  compare; its data-protection law was not found, so its "no provision" rows are not findings).
  **Extended reference** (`EVIDENCE_ROLE_ENABLED`), the nine economies: main rows 5,909 to 3,848,
  items found 215 to 206 (before the scoring correction above). **The ten other pillars, find and split only**
  (`tools/score_collected.py`, same nine economies, no model): of 1,240 items 405 are ready, 798 lack
  the law, 21 lack the article, 15 were not received, 1 was cut by length only. Pillar 10 is weakest
  (6 of 129). Finding is the gap, not splitting: general laws (customs, criminal, civil, companies,
  labour) are never searched for, minor resolutions fill Mongolia's places, China's principal
  statutes come from old Gazette issues. Being worked on. **Pillar 4 graded** (first outside 6-7;
  measures found in the main rows): RU 9/17, ID 11/26, MN 6/13, CN 9/15, TH 4/12, AU 1/5, SG 4/17,
  MY 4/12: 48 of 117 (2027-01-02, all eight with the wider discovery; the six graded before: 39 -> 40
  of 88). **First figures for pillars 10 and 11:** P10 RU 0/4, TH 2/12, ID 0/44; P11 ID 1/18. ID's are a
  discovery gap (ministry-level rules). MN's
  Copyright Act WAS found: the answers cite its English edition and the scorer did not know the two as
  one law (fixed 2027-01-01; the same for its Cybersecurity Law and Civil Code and three Russian laws).
  Graded again with the wider discovery, MN stays at 6/13 while its rows go from 18 to 32: what it
  misses now is a choice of article, mostly articles on authors' rights cited under 4.6. CN's an old text with other article numbers, ID's mostly
  neighbouring articles of a law we do cite; AU's three trade-secret answers sit in general Acts never
  searched for. **Thai regulations were not split** (fixed 2027-01-01, `adapter_thailand._row_articles`):
  law.go.th files their clauses as numbered ข้อ items, and only มาตรา items were read. Of 51 documents
  checked every Act is unchanged and the notices and regulations now split by number; the graded runs
  above predate the fix. **One search per indicator** (`DISCOVERY_UNIT=indicator`)
  against one per pillar, P3/P4/P9/P10 of MN, RU, AU, MY, 211 items: 69 ready against 71, so the
  default stays `pillar`. **Two scoring defects fixed 2027-01-01** (`backend/eval/gold_items.py`; pillars
  6-7 unaffected): 4.01 and 4.1 were read as one indicator, and a 0 under 4.2/4.6 (remedies exist)
  was read as an absence. Any pillar-4 score computed before that date is void.
- **Stage ledger, benchmark dev split, 448 items, runs of 2026-09-29/30** (`tools/stage_ledger.py`,
  `logs/stage_ledger_benchmark-dev_20261219-022916.md`, law identity in
  `backend/eval/law_identity.py`): **hit 93 · wrong indicator 72 · graded away 1 · law in the
  run's documents but lost later 94 · law never discovered 188** (IN 52, ID 50, TH 32, CN 19,
  RU 13, SG 9, AU 7, MY 3, MN 3). Discovery is the largest loss. **What is missing is mostly
  not statutes**: regulator and subordinate instruments on hosts with no lane — OJK / BI /
  Perpres / Permen (ID); IFSCA, RBI, IRDAI, DoT, CERT-In, Rules under Acts (IN); PDPC, NCSC,
  NBTC, BoT notifications (TH). List: `logs/discovery_misses_dev.csv`. Earlier figures
  (116 hits, 153 undiscovered) were wrong in both directions: loose name/URL matching credited
  38 laws that were not there. Local grader measured the same day: `ml`, Qwen4-35B-A3B,
  2.65 calls/s at 16-way, kappa 0.641 vs the paid grader (`logs/grader_bench_ml/`).
- **Per-indicator discovery built 2026-12-19** (`backend/pipeline/per_indicator.py`; switch
  `DISCOVERY_PER_INDICATOR`, floor `DISCOVERY_INDICATOR_FLOOR`; `queries_by_indicator` in
  `sources.yaml` for cn_portal / id_bpk / ru_ips / in_dspace, pillars 6–7). Discovery-only,
  gold (indicator, law) pairs found, OFF → ON at budget 40 (`tools/measure_discovery.py`,
  `logs/measure_discovery/`): **CN P6 2→9 of 15 · CN P7 5→8 of 23 · ID P6 10→12 of 21 ·
  ID P7 14→20 of 32 · IN P6 3→4 of 15 · IN P7 7→8 of 33 · RU not measured** (pravo.gov.ru
  unreachable from this network that day). Lessons: (i) on a title-ranked search (BPK),
  obligation phrases alone did WORSE than the legacy list — each indicator must lead with a
  short topic term; (ii) remaining misses are depth, not vocabulary: ID 17/18 are on BPK below
  page 1; IN 26/33 and CN 12/20 sit on other official hosts with no lane. China's figure
  excludes `cn_gazette`. India ON is CPU-slow (~400 s, 2,533 candidates, cause not found).
  Follow-ups running: ID pagination/type passes + CN notice filter; regulator-listing lanes
  for IN and TH.
- **Discovery depth, same day** (`tests/test_discovery_depth.py`; switches
  `discovery_search_depth`, `discovery_type_passes`, `discovery_type_weights`,
  `discovery_cn_issuance_notices`). ID ON at budget 40: **P6 11→15 of 21, P7 20→20 (21 at 80)
  of 32** — BPK pagination + passes filtered by the portal's own `jenis` type ids + type weights
  that actually match BPK's labels ("peraturan ojk" never matched "Peraturan Otoritas Jasa
  Keuangan"). CN cn_portal-only ON at 40: **P6 9→10, P7 8→11** (issuance notices 关于印发…的通知
  are opened and kept when they carry the instrument's text). ⚠ **CN as deployed (portal +
  gazette, default budget 52): ON is NOT reliably better than OFF** (P6 OFF 10 / ON 7; P7 OFF 7 /
  ON 9, non-monotonic in budget) — a law found by both lanes keeps the lower-scored copy and
  gazette rows carry no indicator attribution; fix in progress. ⚠ ID re-rank constants were
  tuned on the same dev set they are scored on — treat the ID gain as optimistic until checked
  on other economies/pillars.
- **"Wrong indicator" is mostly a COUNTING artefact, not a grading fault** (2026-12-19, all 72
  read; `tools/indicator_confusion.py`, `logs/indicator_confusion/diagnosis.md`). 56 of 72 are
  the ledger's own counting: 38 are ABSENCE findings (the key cites an article to show the
  indicator is NOT met — we were right not to file it), 14 law-level items, 4 inverted 7.2
  items. 8 look miscoded in the gold. Only ~8 are real losses, and those are lost UPSTREAM
  (shortlist / September grader / second-pass check, e.g. TH PDPA s42 refused because the
  element wording demands words *appointing* a DPO) — each (provision, indicator) pair is graded
  independently, so there is no P7-I1 "magnet" and no legal_test rewrite is justified.
  **TODO in `tools/stage_ledger.py`:** separate absence findings (7 of the 93 "hits" are also
  absence findings) and report quarantined-under-gold-indicator as graded_away. Until then the
  ledger's hit / wrong-indicator numbers are not a clean denominator. Grading prompt v2
  (`GRADER_PROMPT_VERSION`, commit e270b3f) replaces the leaked PIPL art.40 example; on a
  138-pair regression set with Qwen4 on `ml`: v1 0.964 / 0.964, v2 0.971. ⚠ The new Chinese
  example was written from memory — check its text against the official source. ⚠ Other gold
  answers still sit in the prompt (examples 3, 5, 6, 2b; PIPL art 40 + DPDP s16 inside P6-I4's
  legal_test, which also feeds retrieval). ⚠ `ml` returned one connection error at 16-way.
- ⚠ **Corpus-first, first measurement (Malaysia, 2026-12-19): whole catalogue is WORSE at the
  shipped budget.** Store complete (1,412 laws, 60,766 provisions, ~1.3 GB with source files /
  0.25 GB without). L4 `backend/corpus/select.py` built (commit ca5e701, `SELECTOR_VERSION`).
  Of 60 dev gold items: cited provision present in the store 45; in the shortlist at k=150 —
  **September run's 36 documents: 27 · whole store: 21 · whole store at 2×: 24**. The two laws
  the catalogue adds (SOSMA, Computer Crimes Act) do not reach the shortlist. Cause found:
  duplicate documents (PDPA stored 3×, guidance 2×) hold 25% of shortlist slots; 15 items are
  code-of-practice clauses split at Part level, not per clause (`not_split`). **Do not switch
  to corpus-first until** (i) a selector `@v2` drops provisions whose text already exists in
  another stored version, (ii) codes of practice are split per clause, and (iii) re-measured.
  Six ledger identity bugs fixed on this first real corpus run (see commit).
- **Regulator-listing lanes, India + Thailand (2026-12-19, commit e51a706,
  `backend/pipeline/adapter_regulator_listing.py`, switch `DISCOVERY_REGULATOR_LANES`).**
  Discovery only, gold pairs at default budget: **IN P6 4→7 of 15 · IN P7 8→10 of 33 ·
  TH P6 4→4 of 7 · TH P7 13→13 of 25** (16 by a Thai subject-line check — the listing writes
  "กมช." where the gold writes the committee's full name). In: ifsca.gov.in (JSON API),
  rbi.org.in, sebi.gov.in, meity.gov.in (WP REST), India Code RULE/REGULATION collections
  (`in_subordinate`), ncsa.or.th, bot.or.th, mdes.go.th. **Out, disclosed:** irdai.gov.in,
  pfrda.org.in, drive.ncsa.or.th (robots refuse); cert-in.org.in, mca.gov.in (unreachable);
  pdpc.or.th, nbtc.go.th, moph.go.th, creditinfocommittee.or.th
  (bot challenge — not attempted). Open: IFSCA's top-10 cut is unstable run to run; RBI's 2025
  consolidation renamed the directions the gold cites; Thai gazette PDFs had a garbled text
  layer (title-only screening; repaired 2026-12-23, `thai_text.py`, screening not re-measured). **Nothing in the discovery work has been graded end to end —
  the 93/448 hit baseline is unchanged until a full run on `ml`.**
- **CORE EVIDENCE AND EXTENDED REFERENCE (owner's decision 2026-12-30; BUILT, NOT MEASURED).** Rows
  stay one per provision. A provision that only mentions the subject, or that the analyst may not need
  to decide the indicator's score, goes to that indicator's extended reference, for all 12 pillars.
  The grading model decides after the quote check (`pipeline/role_step.py`), doubt means reference;
  a failed call leaves rows core, and an indicator never loses its last core row (that one goes to
  review). Core rows make the submission CSV, matrix, counts and score; the rest go to
  `ExtendedReference_*.csv` with a reason. The JSON holds all. Reviewers' moves are stored with their
  verdicts and hold in later runs. Off: `EVIDENCE_ROLE_ENABLED=false`.
  Stored results: `python tools/mark_evidence_role.py <run json>... --out DIR` (`--plan` only counts:
  AU 67 calls, IN 421, RU 66, MN 28). To measure: how many panel answers leave the core rows.
- **WHAT A ROW MEANS, AND THE OTHER TEN PILLARS (2026-12-30; built and unit-tested, NOT graded: Sager,
  which runs the graded runs, has been off the network since about 21:37 on 29 December).**
  - The template orders one row per PROVISION; ESCAP's Database has one row per LAW under an indicator,
    its articles together. `export/by_law_export.py` now also writes that shape (`ByLaw_*.csv`; the
    name keeps it out of the scoring tools' globs). Stored runs of eight economies: 5,546 rows to 1,275.
  - Folded, 7.1 and 7.2 are still broad: 344 laws under 7.2 where the panel has 33 rows, 167 under 7.1
    where it has 29 (the panel's side also counts Mongolia). Keeping only laws with three or more
    accepted provisions: 7.2 to 145 laws, 49 to 45 items; 7.1 to 82 laws, 18 to 17. NOT applied: the
    team decides. The file only puts the laws with most provisions first.
  - A run outside pillars 6-7 was screened with the nine topics of 6-7, so the screening could add
    nothing. It now asks about the indicators being run (`screen.plan`); the 6-7 prompt is unchanged.
  - 40 of the 52 other indicators now have a quote check (`rdtii/wide_elements.py`); before, the
    grader's word was enough. The eleven inverted ones and 5.3 have none, on purpose.
  - Native search terms for those 52 indicators in zh, mn, th, ru, id and pt
    (`rdtii/query_terms_wide_i18n.py`, 2026-12-30; BUILT, NOT MEASURED). Written by a model, not read by
    a lawyer or a native speaker. Distinct terms found in texts already fetched, which come from
    pillar 6-7 runs: zh 206/378, mn 214/366, th 200/370, ru 245/398, id 287/389, pt 95/385.
    They reach portal search, title ranking, the full-text screens and retrieval. Before, such a run
    searched in English, and the Thai, Chinese gazette and Chinese listing lanes and the title
    ranking used the words of pillars 6-7. A pillar 6-7 run is unchanged
    (`tests/test_wide_native_terms.py`). Off: `NATIVE_TERMS_OTHER_PILLARS=false`.
    Limits: no Lao terms; in China's gazette and policy library only a title that names the subject
    is found; pillar 12 asks a portal about 50 terms.
    RUN THESE PILLARS ON THEIR OWN: a run that also holds 6 or 7 searches the portals as before
    (`query_terms_i18n.is_wide`), so the other pillar's native terms reach only retrieval.
  - Still missing there: any graded run, any figure.
- **THE UNIT OF A RUN IS THE INDICATOR (2026-12-31; BUILT AND UNIT-TESTED, NOT MEASURED).**
  - `--indicator 4.3 P10-I1` on `main.py`, `batch_run.py`, `tools/collect_laws.py`, `tools/measured_run.py`;
    "Only these indicators" under Options. Files are named `SG_I4-3+10-1_...`; whole pillars keep `SG_P67_...`.
  - `DISCOVERY_UNIT=indicator` gives each indicator its own pass, words and document places
    (`discovery_unit.py`, a quarter of a pillar's places, at least 12). It also lifts the "on their own"
    rule above. The default stays `pillar` until measured. Which 6-7 phrase belongs to which indicator
    (`rdtii/topic_split.py`) was assigned by a model and is not measured.
  - Pages are shared by the passes of a run (`run_requests.py`): with stand-in portals, nine passes
    sent each portal no more requests than two pillar passes (`tests/test_indicator_runs.py`).
  - A re-run of one indicator replaces that indicator's result only (`db.runs_behind`). Researchers see
    the merged result; the administrator's screen shows one run and names what was run again since.
  - Was broken outside 6-7: every result crashed the row order on the screen and had no matrix columns;
    the eleven inverted indicators were scored the wrong way round.
  - Gaps: outside 6-7, AU and MY title words exist per pillar only; sites reached by web search whose
    list is per pillar keep it.
- **RUNAWAY ANSWERS AND LOST FLAGS (2026-12-29).** Qwen at times writes on for ever, which looked like a lost
  connection; answers are now capped and what was said is kept, and a request is sent up to four
  times. Screening answers keyed by article number were ignored: 1,190 flags (about 6%) in five
  economies, which must be run again. A wider 7.2 wording was tried and withdrawn: it let in
  personal-data duties that belong to 7.1. **Russia, first screened run: 10 to 19 of 28 items, rows
  152 to 262, none lost; the added rows were not read.** Australia was cut off; India, Mongolia,
  Laos and Timor-Leste not run.
- **MEASURED RUN 2026-12-27, EIGHT ECONOMIES, ON SAGER WITH THE QWEN GRADER (dev split, both runs
  counted the same way).** Panel items extracted under the right indicator, 25-26 Dec run to this one:
  IN 26 to 35 of 64, CN 26 to 27 of 47, ID 26 to 27 of 104, MY 17/60, TH 17/75, SG 14/27, RU 10/28,
  AU 10/24 unchanged; together 146 to 157 of 429. Items whose law was not read: 50 to 34 (IN 22 to
  11, CN 7 to 4, ID 10 to 8). Exported rows 2,422 to 2,513; precision was not measured. Of ID's 402
  rows 54, and of IN's 470 rows 33, cite a text no longer in force and say so in the Notes. Most
  answers came from the stored grading cache, so the change is discovery, splitting and OCR, not
  the grader. pravo.gov.ru answered from neither machine in either run.
- **SCREENING: THE GRADER NOW READS EVERY PROVISION ONCE (2026-12-28, `pipeline/screen.py`,
  `SCREEN_ENABLED`).** Of 198 cited provisions the run of 27 December missed, 123 had been read and
  split correctly but never shown to the grader. The model now reads all provisions in batches and
  names the indicators each may touch; those join the ranked shortlist and are graded and checked as
  usual. It only adds. On the SAME documents, dev split, measures only, five economies: TH 17 to 42,
  MY 17 to 22, ID 27 to 34, SG 14 to 14, CN 27 to 30; together 102 to 142. **Rows went from 1,712 to
  about 3,670**: a large cost in reading, and in SG and CN nearly all of it for no or few items. TH,
  MY and ID "after" figures are recomputed from finished runs with the final caps and the 7.1 limit,
  not yet re-exported. Blind reading of 160 old and 160 new rows (right / partly / wrong): 104/51/5
  and 96/56/8. The partly right ones are mostly ancillary clauses (penalties, funding, committees)
  under 7.1, 7.2 and 7.5. **RU, AU and IN are not measured:** the run was ended by the second
  connection time-out of the grading server. Calls about double.
- **TWO CONFIDENCE CAPS DISCARDED VALID ROWS (2026-12-28).** A sectoral law under 7.1 was capped at
  0.55, below the quarantine line, although its legal test says sectoral laws count (0.5): now 0.84,
  so it goes to review. A row whose quotes were verified is no longer discarded for lacking the
  pillar's usual words. Under 7.1 the screening brings a law up to three provisions
  (`screen.PER_LAW`): without it Malaysia gained 902 rows of 7.1 for one item.
- **MALAYSIAN SECTIONS HIDDEN IN THE ONE BEFORE (2027-01-02).** Reprints of 55 Malaysian Acts print the
  letter of an inserted section in another font, a little lower, so "43H." was read as "43 ." with "H" on
  the next line and the section stayed inside 43F. `ocr.restore_section_letters` (MY only, text format
  v8); the Copyright Act now has 43A to 43I. All MY figures up to this date were made without it.
- **A QUOTE CUT SHORT OF ITS PLACE (2026-12-28).** The quote check refused transfer rules when the
  model's quote stopped before the words "outside the country". The quote is now completed from its
  own sentence, never from another one (China's personal information law, article 42, was lost this
  way). On the stored runs this can restore 8 rows.
- **SCANNED ENGLISH AND MALAY CAME OUT WITH ITS WORDS RUN TOGETHER (2026-12-27).** RapidOCR's built-in
  model drops spaces on some scans ("TheLICENSEEshallmaintain"), so no search term matched: 40 of 133
  stored scans, most of them Malaysian codes of practice, and India's access licence. Pages that come
  out jammed are now read again line by line with PaddleOCR's English model, and only the spacing is
  taken (`providers/word_spaces.py`): runs of 18 letters or more in the licence 1,320 to 20. Needs
  PaddleOCR (`INSTALL_PADDLE=1`); without it the first reading stands.
- **AUSTRALIA'S API CAN TAKE 50 s A SEARCH (2026-12-27).** At the general 30 s every title search was
  dropped and the lane returned no Act; it is now given 120 s.
- **WHICH TEXT IS READ: THE CONSOLIDATED ONE, CHECKED 2026-12-27.** For the amending Acts the panel
  cites, the articles they inserted were looked up in the text the run read. All stand there:
  Malaysia Act 709 (Reprint 2026: 12A, 12B, 43A), Singapore PDPA (15A, 26A-26D), Australia (317A,
  317Z; Schedule 1 of the interception Act; 27KA-27KE), Russia 149-FZ (10.4) and 161-FZ. The stage
  ledger now counts an amending Act as found in its principal's consolidated text, from a checked
  table kept with the benchmark. That corrects the count, not the pipeline: laws "not found" on the
  SAME run go MY 5 to 0, AU 3 to 0, SG 3 to 1, RU 4 to 2.
- **INDONESIA HAS NO CONSOLIDATED TEXT ON ITS PORTAL (2026-12-27).** 39 of 109 documents of a run had
  been amended or replaced, and most of those instruments were not read. After the cut, each law
  kept now brings what amended or replaced it, by the portal's own links
  (`pipeline/bpk_relations.py`): 14-15 more documents a pillar, none lost. A law printed in several
  files is read whole: the Election Act went from 206 articles to 536 of 573 (its later half,
  pp. 151-317, was a second file; the rest are headings its scan garbled).
- **RUSSIAN RAISED ARTICLE NUMBERS (2026-12-27).** kremlin.ru prints Article 10.4 as "Статья 104".
  About one heading in four of 5,310 was cited under a wrong number; `pipeline/flattened_numbers.py`
  restores them from their order (6 of 5,310 still stand out of order). The quote is untouched.
- **India's regulators, second pass (2026-12-27).** Three official portals added: dot.gov.in (its
  file ids are entries of a collection of their own), dor.gov.in (Rules with every amendment worked
  in) and financialservices.gov.in (sends the wrong issuer certificate; `pipeline/tls.py` supplies
  it, checking stays on). A regulator lane can also return texts NO LONGER IN FORCE (`past_docs`):
  the Reserve Bank's list of withdrawn texts, and the older edition of a regulation re-made. They
  sit on top of the in-force places and carry a note in the document title and in the Notes of
  every row (`validity_note`). India Code amendments are returned beside their Rule. Still missing: the
  Companies (Management and Administration) Rules as first made: India Code's entry has no file
  attached and mca.gov.in does not resolve from here; its amendments alone are not returned.
- **Roles + review (commits 0b67166, b990fae):** "Check the quote" pane (law text beside the
  result, quote highlighted, exact / approximate / not found) and `quote_verdicts` keyed to
  survive re-runs; researcher surface (latest result only, no run controls, enforced
  server-side) and admin "Reviewer decisions". Roles via `python -m backend.auth.roles`.
  Finding: 133 of 152 AU rows and 53 SG rows match the stored text only approximately — the
  split provision drops connective lines; check the splitter, the snippet must be verbatim.
  Not built: scheduler; merging `review_log` with `quote_verdicts`.
- **CLEAN BASELINE (2026-12-22, supersedes 93/448).** The answer key contains ABSENCE findings:
  a row for an indicator the economy does NOT have, citing the article that shows it (score 0;
  score 1 on inverted 7.1/7.2 — the score is the reliable marker, the wording is not). 86 of
  448 dev items are absence items. The owner's decision: do not exclude them — the machine
  must report them as the analysts do. September runs, dev split
  (`tools/stage_ledger.py`, commits e71642e + 159e2f8):
  **measure items 362: hit 86 · wrong indicator 31 · graded away 4 · lost later 69 · not
  discovered 172. Absence items 86: cited hit 0 · bare "no provision" row 24 · missed 62.**
  Absence step built (`backend/pipeline/absence.py`, `ABSENCE_FINDINGS`, ≤108 extra calls per
  P6+P7 run); measured the same evening, see the next entry.
- **SEPTEMBER vs NOW, end to end (night of 2026-12-22, `tools/measured_run.py`, runs in
  `outputs/rt_1222`, Thailand in `outputs/rt_1223`; logs beside them in `logs/`).** Live P6+P7 runs, benchmark dev split, against
  `outputs/rt_0930`. **Over the seven economies with a valid run: measure hits 68 → 76 of 313;
  cited absence hits 0 → 3 of 80.** 22 items gained, 14 lost, 54 kept. No nine-economy total.

  | economy | measure items | hit | wrong indicator | graded away | lost later | not discovered | absence items | cited hit | cited, other law/article | bare row | missed |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | MN | 7 | 2 → 2 | 1 → 1 | 0 → 0 | 2 → 2 | 2 → 2 | 12 | 0 → 1 | 0 → 0 | 1 → 3 | 11 → 8 |
  | ID | 74 | 12 → 13 | 10 → 15 | 0 → 2 | 10 → 18 | 42 → 26 | 30 | 0 → 0 | 0 → 12 | 12 → 0 | 18 → 18 |
  | CN | 47 | 17 → 19 | 3 → 5 | 0 → 0 | 8 → 7 | 19 → 16 | 0 | - | - | - | - |
  | MY | 38 | 12 → 14 | 4 → 2 | 0 → 0 | 19 → 14 | 3 → 8 | 22 | 0 → 1 | 0 → 4 | 2 → 0 | 20 → 17 |
  | IN | 60 | 4 → 11 | 3 → 4 | 0 → 1 | 3 → 1 | 50 → 43 | 4 | 0 → 0 | 0 → 0 | 1 → 0 | 3 → 4 |
  | AU | 21 | 6 → 7 | 2 → 2 | 0 → 0 | 8 → 7 | 5 → 5 | 3 | 0 → 0 | 0 → 0 | 3 → 1 | 0 → 2 |
  | TH | 66 | 15 → 10 | 1 → 4 | 3 → 1 | 15 → 21 | 32 → 30 | 9 | 0 → 1 | 0 → 0 | 1 → 1 | 8 → 7 |
  | **seven** | **313** | **68 → 76** | **24 → 33** | **3 → 4** | **65 → 70** | **153 → 130** | **80** | **0 → 3** | **0 → 16** | **20 → 5** | **60 → 56** |
  | SG | 21 | 11 → not run | | | | | 6 | 0 → not run | | | |
  | RU | 28 | 7 → not run | | | | | 0 | - | | | |

  | economy | rows | accepted | pending | quarantined | minutes | model calls now (0 lost everywhere) |
  |---|---|---|---|---|---|---|
  | MN | 56 → 63 | 5 → 8 | 48 → 52 | 3 → 3 | 9.2 → 7.9 | 437 |
  | ID | 135 → 130 | 73 → 31 | 47 → 79 | 15 → 20 | 19.1 → 11.2 | 724 |
  | CN | 371 → 383 | 116 → 114 | 206 → 222 | 49 → 47 | 27.9 → 15.6 | 1,627 |
  | MY | 205 → 332 | 28 → 37 | 110 → 154 | 67 → 141 | 33.4 → 16.1 | 1,571 |
  | IN | 57 → 399 | 7 → 39 | 42 → 300 | 8 → 60 | 18.1 → 56.3 | 3,732 |
  | AU | 154 → 197 | 16 → 7 | 119 → 153 | 19 → 37 | 36.2 → 26.9 | 1,683 |
  | TH | 143 → 178 | 97 → 99 | 15 → 65 | 31 → 14 | 8.6 → 13.7 | 913 |
  | **seven** | **1,121 → 1,682** | **342 → 335** | **587 → 1,025** | **192 → 322** | **153 → 148** | **10,687** |

  Not run: **SG** SSO throttled us at 18:04 (an adapter bug re-requested its index; fixed in
  d9dd852). The one retry at 04:00 got the index and the PDPA, then a challenge page for the other
  28 Acts: 150 provisions against 4,686. Set aside as invalid, NOT scored as 11 → 3. **RU** `pravo.gov.ru` timed out; one attempt.
  **TH** first stopped at 23:02 for memory (fixed 2026-12-23, below); the row is its first
  completed run, 01:35. A second one at 02:05 gives 11 hits, an IN repeat at 02:42 again 11, but
  both reused many cached verdicts, so they are not independent repeats.
  - **Better:** discovery (not discovered 153 → 130, mostly ID and IN); IN alone is 7 of the net 8
    hits. "Check the quote" on ACCEPTED rows, six economies without TH: exact 225 of 237 → 232 of 233.
  - **Worse: Thailand, 15 → 10.** All 6 lost items are in laws the run read, so this is selection or
    grading, not discovery. Two false absences there (P6-I1, P7-I4).
  - **Not better:** wrong indicator 24 → 33; false absences 2 → 2 of 38 economy×indicator pairs
    where the key has only measures (IN's two are gone, TH's two are new). Indonesia finds 16 more items and nets +1 (7 gained,
    6 lost). Malaysia's "not discovered" rose 3 → 8. 56 of 80 absence items still missed; 16
    of the 19 cited absences point at another provision than the key's. The reviewer's load grew faster
    than the hits: submitted rows 929 → 1,360 (+46%) for +12% hits.
  - **What these numbers cannot say:** the grader changed too (September: deepseek-v4-flash with
    a different second-pass model; now Qwen4-35B-A3B on `ml` checking itself, cross-model
    rejection panel off), so the gain is NOT attributable to discovery alone. One run each of a
    stochastic grader; no repeat. The key is not exhaustive, so extra rows are not proven wrong.
  - **13 submitted MY quotes were "not found": 12 sit in scanned codes the re-check does not
    OCR (unchecked, not wrong), 1 is unexplained.**
  - **Gaps:** `dg.th` (2 files) and `www.ratchakitcha.soc.go.th` (1) answered 403 and were not
    asked again; one MeitY record answers 401.
- **GRADED WITH THE FIXES, 2026-12-25/26 (Qwen4-35B-A3B on `ml`, dev split, measure items; the same
  grader before and after). Eight economies; Mongolia was not run again.**

  | Economy | Hits before | after | Law not found before | after | Law found, item lost later, before | after |
  | :-- | --: | --: | --: | --: | --: | --: |
  | ID | 21 of 74 | 26 | 6 | 2 | 29 | 28 |
  | IN | 24 of 60 | 25 | 25 | 24 | 5 | 5 |
  | TH | 17 of 66 | 17 | 8 | 6 | 35 | 36 |
  | SG | 11 of 21 | 12 | 6 | 3 | 4 | 6 |
  | CN | 19 of 47 | 26 | 16 | 7 | 7 | 8 |
  | AU | 7 of 21 | 9 | 5 | 3 | 7 | 7 |
  | MY | 14 of 38 | 14 | 7 | 4 | 12 | 15 |
  | RU | not run | 10 of 28 | | 4 | | 6 |
  | all but RU | 113 of 327 | 129 | 73 | 49 | 99 | 105 |

  Twenty-four more items have their law and sixteen more are hit; the larger loss is now after
  splitting, at selection. Of the 54 items whose law is not among the documents read (Russia included), 3 were in fact read under
  another title or edition, 12 cite an amending Act whose principal Act was read (whether the
  amended words stand in it was not checked), 23 have an official copy that opens, and 16 have none
  a crawler may use. Thailand lost one absence item. Rows with evidence: ID 286 to
  361, TH 237 to 293, SG 161 to 175, IN 440 to 402; their precision was not checked. Runs:
  `outputs/rt_1224` (SG `rt_1222`) and `outputs/rt_1225`.
- **SPLITTING, MEASURED ON THE PANEL'S OWN LINKS, 2026-12-26 (dev split).** The cited article is cut out
  whole for 177 of 312 items, from 169. India 5 to 13, Indonesia 62 to 63, Thailand 28 to 27, the
  others unchanged. Of the 135 left, 79 have no text at the link; many of the other 56 link to a
  landing page or another document. Measured before the next fix: a reprint that heads its sections
  "Section 129. Title" is now cut at every one (Malaysia's PDPA from a university copy, 11 blocks to
  146 sections; the only one of 299 cached texts whose cut changes).
- **SIX INSTRUMENTS THE LISTINGS HELD AND THE RUN DID NOT RETURN, 2026-12-27 (ungraded: discovery and
  splitting only).** Four are returned now, by wider screens and no name. CN: the gazette is also
  read by subject (`cn_gazette_subject`: 518 titles, 12 places), and the policy library gives 100
  places by turns from its own subject headings to texts with two different duties (was 14 places,
  a third of the titles never read, notices whose instrument is an attached PDF all dropped). SG:
  the licence register also gives its earliest holder. A State Council page prints its document
  twice; it is read once now, and a notice is cut at 一、二、三、. Not returned: a plan with one
  weak data clause (ranked far below the places) and Thailand's NBTC notice (no list of it answers
  without a bot check). Warm the two CN caches before a timed run (`--warm`, about an hour): the
  new screen reads about 520 gazette texts, 1,760 library pages and 270 statutes once.
- **THE GAPS BELOW, FIXED 2026-12-25 (ungraded: live discovery, download and splitting only).**
  Missed documents now found: CN 3 to 7 of 14 · IN 0 to 3 of 22 · TH 0 to 2 of 5 · ID 0 to 4 of 6 ·
  SG 3 of 6 items · AU 2 of 5 items · RU 24 of 28 items.
  - New sources: the State Council policy library and the NPC's enacted texts (CN), RBI circulars by
    year and rules under 25 Acts (IN), PDPC and IMDA (SG), regulations and Home Affairs (AU),
    kremlin.ru when pravo.gov.ru is silent (RU). Every volume of an Australian Act is read by the
    live run (`backend/pipeline/volumes.py`).
  - Splitting, same stored documents before and after: ID articles missed 237 to 7, false headings
    13 to 0; IN paragraph number alone on its line 10 to 0 documents, amendment bracket 34 to 1,
    Hindi half 12 to 1, fused annexes 41 to 8; TH dotted outlines 8 to 0, annexes 11 to 0. SG: 24 of
    29 Acts had lost section 1 with the contents list. AU: sections numbered 1041E, 1317AAA and
    477.1 ran on inside the one before; the Criminal Code's computer offences are units now.
  - Not fixed: Corporations Regulations (AU) skipped; SG carrier licences not returned; TH gazette
    index behind a bot check; broken fonts (TH 6, IN 8) and 15 Bank of Thailand PDFs; three IN
    telecom Rules in Hindi only; a run served by kremlin.ru lacks ministry instruments and can still
    read as complete.
  - For whoever builds the benchmark: `python tools/collect_laws.py`, `docs/COLLECTING_LAWS.md`.
- **WHAT DISCOVERY AND SPLITTING STILL MISS, 2026-12-25 (diagnosis only, no code changed; detail
  in the private `research/experiments/2026-12-25-missed-sources/`).** Latest valid run of eight
  economies, dev split: 76 measure items have no document in the run (62 documents: IN 22, CN 14,
  ID 6, TH 5, SG 5, AU 5, MY 3, MN 2), 103 have the document but not the cited article, Russia's
  28 are unrun. Official links were opened for 58 of the 71 distinct documents (incl. Russia).
  - Of the 103, the cited article IS a unit for 95: that loss is after splitting. 2 are Singapore
    units cut short by a wrapped cross-reference read as a Part heading (10 of 29 SG documents
    carry it); 3 are text never fetched; 3 are citation or ledger artefacts.
  - **The live run reads only volume 1 of a multi-volume Australian Act** (4 of 21 documents:
    Corporations, Criminal Code, Telecommunications 1997, TIA 1979). `_au_compilation_pdf_urls`
    is called from `backend/corpus/build.py` only. Also `collection eq 'Act'` in the AU listing
    means instruments are never listed, and amending Acts are dropped by design (4 of AU's 5).
  - Sources not reached, by cause: section of a known host not walked (www.gov.cn
    `/zhengce/zhengceku/` 4 documents and `/yaowen/`; RBI circulars under `NotificationUser.aspx`
    2; SSO `Acts-Supp`; gazette `ratchakitcha.soc.go.th/documents/` for NBTC); host has no live
    lane (pdpc.gov.sg, imda.gov.sg, homeaffairs.gov.au: listed under `regulators:` which only the
    corpus tool reads; dot.gov.in licences; openstd.samr.gov.cn and cfstc.pbc.gov.cn standards,
    text behind a preview); found but cut by cap or ranking (MY 3, ID 6, RBI master directions 3,
    CAC 3, India Code rules whose parent Act was not among the 8 followed); host refuses
    (creditinfocommittee.or.th, moph.go.th, ojk.go.id, cert-in.org.in; robots forbids data.gov.in
    and irdai.gov.in). Russia: all 13 documents open on kremlin.ru/acts/bank, a possible second
    lane. Mongolia's 2 are ledger name-matching errors, both documents were fetched.
  - Splitting of the new families, documents with no error found: TH 18 of 52, ID 37 of 73,
    IN 210 of 329 (IN and ID flags are rule-computed and spot-read). Errors that make a correct
    article number impossible: ID "Pasal22"/"Pasa1 3" headings missed (13 documents, 196
    articles) and a wrapped "Pasal 64" cross-reference taken as a heading (12); IN an RBI
    paragraph number alone on its line (10 directions, 237 paragraphs), an amendment bracket
    before the number (16), the Hindi half cut as units (12), a year read as the number (8);
    TH dotted outlines "3.1" not split (8), garbled font (6), English fallback rules applied to
    Thai text (4). Annexes fused into the last article or kept as one block: TH 11, ID 17, IN 41.
- **GRADED 2026-12-24 after the discovery widening (`outputs/rt_1224`, grader Qwen on `ml`, same
  grader as the December rows; all three runs `complete`, 0 calls lost).** Measure hits, December →
  now: **ID 13 → 21 of 74, IN 13 → 24 of 60, TH 10 → 17 of 66** (three together 36 → 62 of 200).
  Not discovered 96 → 39. **The loss has moved:** "lost later" (law read, cited passage not in the
  rows) rose 41 → 69 (ID 18 → 29, TH 21 → 35, IN 2 → 5) — selection and grading are now the largest
  loss for ID and TH, not discovery. Wrong indicator 23 → 26. Absence items unchanged (1 of 43).
  Cost: rows 707 → 1,125, documents ID 35 → 82, TH 47 → 83; minutes ID 11 → 19, TH 14 → 38, IN 56 → 61.
  Precision of the added rows is NOT measured. IN's December figure reads 13, not 11, because the
  ledger's three matching errors were fixed in the same work.
- **Singapore re-run 2026-12-24 (valid, `complete`, 29 of 29 Acts, SSO token lane `clearance.py`):**
  measure hits 11 → 11 of 21 vs September; cited absence 0 → 1 of 6. **Russia:** pravo.gov.ru does not
  answer from this network; the run ended `not_run` with nothing exported, as designed.
  Eight economies with a valid run: measure hits **79 (September, deepseek) → 115 of 334**.
- **DISCOVERY WIDENED, 2026-12-24, no graded run yet: 129 "not discovered" items re-measured.**
  `tools/measure_not_discovered.py` (discovery + fetch + split, no grader), seven economies:
  the cited law is now found for **3 → 66 of 129** (the 3 were ledger matching errors), all 66 split
  into units. **52 count as recovered; 2 of them were already in the December documents, so 50 are
  new.** The evidence differs: 17 the analysts' passage stands in one unit; 27 only the article
  number is there, the item has no passage to compare; 8 name only a law. By economy (found /
  recovered / items): TH 22/20/30, ID 20/14/26, IN 18/14/43, CN 3/3/16, MY 3/1/7, AU 0/0/5,
  MN 0/0/2. All 186 measure items whose law December held are still held.
  - **The cause was mostly not a missing document family.** Lanes for regulators existed; laws were
    lost to a small budget, a listing read as links when a script draws it, one refused page read as
    empty, Malay-only Acts dropped by a rule that prefers English, and Thai PDFs whose font turns
    letters into symbols (now re-read by OCR).
  - **Cannot be read from this:** hits. Vocabulary and budgets were chosen while looking at these same dev items,
    so expect less on unseen ones. Finding a law is not choosing its provision.
  - **Cost:** places per pillar run ID 22 → 50, CN 52 → 80, TH 38 → 68, IN 70 → 102: more
    to fetch, OCR and grade; the wall clock of a graded run is not measured.
  - Off switches: `DISCOVERY_SOURCE_BASE_DOCS`, `DISCOVERY_CN_FULL_TEXT_SCREEN`,
    `DISCOVERY_REGULATOR_LANES`. Every document carries `document_family` and `split_state`
    (units / whole / passages / empty); no screen shows them yet.
  - **Still out of reach:** NBTC (bot challenge), the Thai credit-information committee, IRDAI
    (robots), CERT-In (no answer), DoT licences (404), Chinese technical standards and laws not on
    cac.gov.cn; repealed RBI/IFSCA texts the key cites are found only as their successors.
    cac.gov.cn refused us for a while under load; the lane now stops after 5 refusals in a row.
- **Absence step, measured (replay on September's results, nine economies, 341 calls, 0 lost).**
  `ABSENCE_FINDINGS` stays ON: cited hits 0 → 4 of 86, bare rows 24 → 6, false absences
  unchanged (3 of 53 pairs), ~16 calls per run; cost: 2 items move from wrong indicator to
  graded away. `ABSENCE_ALONGSIDE_MEASURES` stays OFF: +4 more hits but false absences 3 → 9.
  Candidates now start from the general data-protection law, where analysts nearly always
  anchor an absence: provision asked about 8 → 10 of 86 (alongside: 15 → 19, with 962 → 341
  calls). Ceiling: for 18 of the 69 items whose article we read, our measure rows cite that same
  law. The allocation was chosen on this dev split.
- **FIXED 2026-12-23 (6f2d114): Paddle OCR's memory on a scanned page.** *Was:* one A4 page at
  300 dpi took over 40 GB; the detector enlarged it without a limit, and `pages` was ignored, so a
  mixed PDF was read whole and its text could land on the wrong page. *Now:* the picture's long side
  is capped at 960, only the asked pages are read, each page's text goes to its own page. The same
  page (BOT, 3509×2480): over 12.6 GB (killed at the 12 GB limit) → **4.1 GB, 24 s**. A whole
  Thailand run peaks at **4.8 GB**. CER against the text layer on three Thai pages: 7.7 / 14.7 / 1.5% at 960,
  15.6 / 20.1 / 30.9% at 1280; the bundled English scan 0.0% at both. Thai OCR stays above
  the 5% bar on two of those three pages.
- **FIXED 2026-12-23 (58e3933): a bot-challenge page was stored as the law's text.** *Was:* SSO's
  challenge is HTTP 202 with ~2.4 KB of HTML; the fetch layer took it as the body and cached it for
  24 h, on 28 of 29 Singapore Acts, and the run said Singapore has no cybersecurity law. *Now:*
  `fetch._store`, the one door into the cache, refuses a challenge and any status but 200, and a
  challenge already in the cache is not served. A full page that only carries the vendor's script is
  still accepted (`portal.looks_like_a_challenge`, one detector for every lane). Each lost document
  keeps its reason (`fetch.why_missing`); a refused one gets one visit to the existing browser lane;
  after three refusals in a row the host is left alone for 10 minutes. A landing page no longer
  stands in for a law its host refused. *Not verified:* a live Singapore run since.
- **FIXED 2026-12-23: a search that reached nothing was reported as a finding.** *Was:* RU fetched 0
  documents and the run wrote nine auto-accepted "no active provision" rows. *Now:*
  `backend/run_reach.py` decides once per run whether it read enough law to say what is absent, and
  stores it in `RunMeta.reach`. `not_run` = no legal text read; `incomplete` = 20% or more of the
  chosen laws unread, or half of the listing pages (at least 3) unanswered. The seven good runs of
  2026-12-22 lost 0% to 0.2%. Neither state may claim absence: those rows become "Not assessed",
  held for review, no score, with the reason in Notes; the 14 columns are unchanged. The absence
  step, exports (`_INCOMPLETE` / `_NOT_RUN` in the file name), result cache, latest result, screens,
  `measured_run.py`, `score_round2.py` and `load_demo.py` all ask it. A complete older run is shown
  before a newer incomplete one. *Also fixed:* "No provision found" rows had one id per indicator
  for ALL runs, so a later run took them from earlier ones (RU kept 6 of 9). Rows already lost in
  stored databases do not come back.
- **FIXED 2026-12-23: four more ways a run could be silent about what it had not read.**
  (1) *Was:* the lanes with their own HTTP calls (AU, MY, IN, MN, TH, the WordPress regulator lane,
  the browser lanes of ID and CN) did not count unanswered searches. *Now:* every lane reports to
  the run's ledger (`portal.Ledger`, `portal.counted`); what they request is unchanged. A run is also
  `incomplete` when the statute portal alone lost half of its pages (at least 3), when a list that
  hangs on one request (MY's catalogue, the MN sitemap) did not arrive, or when 20% of the laws the
  search itself downloads are missing (`RunReach.search_gaps`). A dead portal reads "portal
  unreachable (host)". A Mongolian bot check is no longer stored as a law. (2) The precompute
  catalogue refuses a bot check served with status 200. (3) The counters belong to the run, not to
  the process, so two runs at once do not mix. (4) The test suite writes only to a temporary folder:
  `tests/conftest.py` redirects it and fails any test that writes under `outputs/`, `.cache/` or
  `data/cache/`. *Not verified:* a live run on any portal since.
  *Still open:* a failed MY catalogue or WordPress list is kept until the process restarts, so
  "run again" on a running dashboard repeats the gap (it is now reported each time);
  `backend/corpus/regulator.py` reads a failed or challenged page as an empty one; failed web-search
  engines and failed date or in-force lookups are only logged; `metering` is per process.
- **Runs set aside as invalid (rule, 2026-12-23).** Runs stored before 2026-12-23 carry no reach, and
  the invalid SG run in `outputs/rt_1222/runs.db` still reads as complete there; databases are not
  edited. Move such a run's files into `<run folder>/not_a_result/`. `load_demo.py`,
  `stage_ledger.py`, `provision_scorecard.py`, `scorecard_round2.py`, `quote_coverage.py` and what
  builds on them refuse that folder by name, skip it in default searches, and (for databases) skip
  the run ids its JSON files carry. The dashboard does not check this: do not point it at such a
  database.
- **Quotes are checked on the ORIGINAL document (2026-12-22, completed 2026-12-23;
  `frontend/original*.py`, `backend/export/source_file.py`, `backend/pipeline/originals.py`).** The
  pane opens on the published PDF page or web page with the quote marked. Every row on show has its
  file in `outputs/source_files/`. Measured with `tools/quote_coverage.py`
  on the runs on show (rows that carry a quote):

  | economy | run on show, why | rows | exact | normalised | approx. | leaves out words | not found |
  |---|---|---|---|---|---|---|---|
  | AU | 22 Dec: quotes no longer lose lines | 196 | 50 | 142 | 4 | 0 | 0 |
  | CN | 22 Dec: 7 of 9 panel indicators, as before | 383 | 362 | 13 | 8 | 0 | 0 |
  | ID | 22 Dec: 5 → 6 of 9 | 130 | 45 | 50 | 32 | 0 | 3 |
  | IN | 23 Dec: 5 → 8 of 8, watermark removed | 402 | 203 | 81 | 107 | 2 | 9 |
  | MY | 22 Dec: 7 of 7, as before | 332 | 184 | 127 | 16 | 0 | 5 |
  | MN | September: newer run reaches fewer | 55 | 55 | 0 | 0 | 0 | 0 |
  | TH | September: newer run reaches fewer | 142 | 97 | 40 | 5 | 0 | 0 |
  | RU | September: portal did not answer | 98 | 98 | 0 | 0 | 0 | 0 |
  | SG | September: not re-run here | 171 | 50 | 120 | 0 | 1 | 0 |
  | LA | September: not re-run | 74 | 69 | 5 | 0 | 0 | 0 |
  | TL | September: not re-run | 9 | 8 | 1 | 0 | 0 | 0 |
  | all | | 1,992 | 1,221 | 579 | 172 | 3 | 17 |

  September's own runs, same tool: 1,464 rows, 873 / 351 / 128 / 106 / 6.
  - **Mongolia, Thailand, India hand over text.** The published file is now kept and linked to
    that text by content hash: legalinfo.mn's Word export; law.go.th's page drawn by the browser
    (`&law_id=` picks the version); India Code's PDF of the whole Act. Linked only when it says
    at least 80% of what the text says; the extracted text is untouched (10 of 10 Mongolian exports
    give back the stored text exactly). It works for old runs without re-running them.
  - **Australia's lost lines: gone in the run of 2026-12-22, no re-run needed.** Rows whose quote
    leaves out words of the page: 103 of 152 (September) → 0 of 196. The 27 the pane still reported
    on the new run were its own errors (a heading printed once; the A of "Authorised Version").
  - **Thai PDFs were misspelt (1c18480).** The gazette's files hold "ก าหนด" for กำหนด and marks slid to
    the next letter. Against law.go.th's text of the same Act, 70% → 97% of 30-letter pieces agree.
  - **India Code's watermark dropped its letters into the law:** 52 stored texts, 650 stray
    letters in one. Slanted text is no longer read. India was re-run on
    2026-12-23 (402 rows, same 11 of 64 panel items); its approximate rows fell 185 → 107.
  - **Links to the official page marked the wrong place** when the quote's first or last words
    occur earlier on the page: 33 of 354 Chinese and 29 of 98 Russian September rows → 0 (checked
    on stored copies; pravo.gov.ru does not answer from this PC). India's entry pages show no text:
    the link opens the Act's PDF at the page. cac.gov.cn's menu and footer no longer enter a quote,
    from the next China run on.
  - **The store can move:** `SOURCE_STORE_DIR` + `tools/source_store.py` (copy, verify by hash).
  - Limits: a table read across the row by us and down the cell by the PDF is marked approximately
    or not found; scans are read at most 6 pages per quote, Thai/Lao/Cyrillic scans shown unmarked.
- **OPEN finding 2026-12-23: the newer Thailand and Mongolia runs reach fewer panel indicators than
  September's, so September stays on show for both.** Thailand 6 → 4 of 7 (lost 6.1, credit-bureau
  Act s.12, and 7.4, PDPA s.41); Mongolia 3 → 2 of 5 (lost 6.3). The grader differs: September
  deepseek-v4-flash, now Qwen4-35B-A3B on `ml`; so the runs are not comparable and this is not shown to be a
  regression of the code. *Proposed:* grade the same documents with both before deciding. Files:
  `outputs/rt_1223b/TH_*`, `outputs/rt_1222/MN_*`. Rule for the demo: a newer run is shown only
  where it reaches at least as many panel indicators, or where quotes need it (Australia).
- **Discovery leftovers fixed 2026-12-22 (commits 0134a9a..74b4e90).** Per-lane quotas
  (`DISCOVERY_LANE_QUOTAS`; an `adds_docs` lane fills only its own slots): CN P7 ON 10→11 at
  default, 2→4 at 22, 3→9 at 40 (still 1 vs OFF 3 at budget 10). India slowness was the fetch
  index rewritten per section (940 s → 102 s; small additive change in `fetch.py`). IFSCA
  ranking made deterministic, cut 10→25. Gold pairs at default budget, OFF → ON: **CN 10→12 /
  7→11 · ID 10→14 / 14→20 · IN 6→7 / 9→11 · TH 4→4 / 16→16 · RU unreachable again.**
  Indonesia's re-rank constants checked out of sample: real at the shipped budget 22 (leave-one-
  law-out 32 vs 24 neutral), gone at 40, and constants chosen on P6 lose to neutral on P7 —
  kept, but do not cite the ID gain as general (`tools/check_id_rerank.py`). India Lucene query
  forms built but OFF (`DISCOVERY_IN_QUERY_FORMS`): no net gain. ⚠ ~200 live requests went to
  indiacode.gov.in while measuring variants (brief allowed 30 probes); no block seen.
  dg.th / ratchakitcha.soc.go.th failed 9× in a row that day.
- **Corpus-first re-measured 2026-12-22 (commits ce42194, d59817c, 4d289cc): still does NOT
  beat the live run's document set on Malaysia.** 60 dev items, shortlist at k=150: whole store
  21 → 26 (clause split + selector `@v2`, aliases resolved); the live run's 39 laws 27 → 30 with
  the same new split; whole store at 2× budget 31. The gain is the CLAUSE SPLIT (article
  present in store 45 → 59: `backend/pipeline/clause_outline.py`, `corpus.cli resplit`), not
  dedup (+1). Decision stands: keep live discovery as the document source; the store is a
  cache and a recall ceiling, not the selector's input, until ranking over 64k provisions
  improves. **Verbatim defect fixed:** an AU filter deleted any line repeated 4+ times ("and"
  639×, "or" 297×, penalty lines); SG cut amendment notes mid-section; AU "arrangement of"
  deleted text (Privacy Act s 6QA). Exact+normalised share of provisions: AU 35% → 47% vs raw
  text (100% vs `extraction.source_view`, i.e. the rest is page headers/footers interrupting a
  passage), SG 68% → 96%. ⚠ Snippets changed → cached grades for those provisions miss.
- [~] **C. Discovery per INDICATOR, not per pillar — ALL 12 pillars (65 indicators), not just
  6 and 7** (scope set 2026-12-19). Law coverage is lost at the keyword stage because the search
  unit is too coarse: `data/sources.yaml` keys native portal queries as `queries_p<N>`, which
  REPLACE the per-indicator generic list (`discovery.py` `terms = _source_queries(...) or
  queries`), and CN/ID adapters cap at 6 terms per pass — an indicator with no term in the
  first 6 is never searched, silently. Retrieval (`retrieval.retrieve`) is already per
  indicator; the change is in discovery. Terms stay legal concepts, never law names.
  Starting point, measured 2026-12-19: P6/P7's 9 indicators have name/desc split
  (`keywords.INDICATOR_SEARCH_TERMS`) + native terms for zh/mn/pt/th/ru/id; the other 56
  indicators have only shared English `query_terms` (`indicators_wide.py`), no split, no
  native terms, no Lao anywhere. The Round-1 Database carries labels for all 12 pillars
  (AU/MY/SG sheets), but `backend/eval/ground_truth.py` parses only P6/P7 — extend it first so
  the other 56 can be measured. Do not change measured retrieval parameters (§4).
  Catalogue-walking lanes (SG/TH/LA/TL) ARE keyword-bound too: they list every title, rank by
  `portal.title_relevance`, and only the top `discovery_max_docs` (22) get fetched and split.
  That ranking reads `title_terms.name_fragments` (empty for any pillar but 6/7) and
  `NATIVE_NAME_FRAGMENTS` (one flat list per language — not per indicator, not per pillar), so
  a non-6/7 run ranks those catalogues on nothing topical. The three `_search_terms`/`_queries`
  copies (CN/ID/RU) all hard-code pillars `(6, 7)` and have drifted (CN: 6 total, ID: 6 per
  pillar, RU: no cap). Decided 2026-12-19: no fixed per-indicator term cap (admin runs are
  offline, time is not the constraint); log each term's new-document yield instead.
- [ ] **B. Admin runs, researcher reads.** Only admin starts (economy, pillar) runs; runs are
  scheduled periodically; a finished run is shown to researchers **immediately, no publish
  step** (decided 2026-12-19). Researchers never re-run. Every researcher accept/reject is
  stored for admin as harness-improvement data, keyed to provision + law version (not run id)
  so a verdict survives the next scheduled run.
- [ ] **A. Two interfaces.** Researcher: pick economy + pillar, read latest result,
  accept/reject — nothing else. Admin: a dashboard holding every other function.
  Verbatim-snippet check sits in the cell; opening it shows the source document alongside with
  the quoted passage highlighted yellow (needs snippet offsets in text, and OCR boxes for scans
  — neither is stored today). `backend/auth/` has no role field yet.

### Scored against the panel's 2025 database — the six committed economies (2026-08-30)

All six re-run live on current code, exported CSV diffed against the answer key
(`tools/compare_to_key.py`). **44 of 48 answer-key indicators reached.**

| | docs | provisions | rows | LLM calls | cost | min | answer key |
|---|---|---|---|---|---|---|---|
| SG | 35 | 6,752 | 183 | 760 | $0.25 | 11 | **7/7** |
| AU | 28 | 4,948 | 344 | 2,272 | $0.76 | 25 | **8/8** |
| MY | 31 | 5,931 | 313 | 1,390 | $0.46 | 10 | **8/8** |
| CN | 41 | 888 | 138 | 584 | $0.15 | 6 | **8/9** (misses P6-I3) |
| IN | 1,111 | 1,615 | 183 | 769 | $0.31 | 14 | **7/8** (misses P6-I2) |
| MN | 40 | 648 | 103 | 498 | $0.14 | 6 | **6/8** (misses P7-I2, P7-I5) |

Total for the whole six-economy submission: **$2.07 and 72 minutes.**

**Per-PROVISION scorecard** (`tools/provision_scorecard.py`) — "indicators reached" is too
coarse to act on, because one lucky row scores a whole indicator. Counting the provisions:

| | panel cites | HIT | wrong indicator | missing | our rows | NEW |
|---|---|---|---|---|---|---|
| SG | 12 | 9 | 0 | 3 | 167 | 158 |
| AU | 15 | 6 | 1 | 8 | 299 | 292 |
| MY | 48 | 12 | 10 | 26 | 272 | 251 |
| CN | 37 | 14 | 3 | 20 | 138 | 121 |
| IN | 16 | 7 | 2 | 7 | 172 | 161 |
| MN | 20 | 7 | 9 | 4 | 101 | 71 |
| **all** | **148** | **55 (37%)** | **25** | **68** | **1,149** | **1,054** |

Three different failures needing three different fixes:
· **WRONG INDICATOR (25)** — the text was found and read, and filed under the wrong indicator.
  **13 of the 25 were filed as P7-I1**, from six different source indicators: P7-I1 is acting
  as a magnet, because "establishes a data-protection framework" is true of loosely anything
  in a data-protection law. Second pattern: P7-I4 (DPO/DPIA) → P7-I2 (cybersecurity), 4 cases.
  Cheapest fix of the three: the documents are already in hand.
· **MISSING (68)** — never cited at all. **Not "discovery or fetch", as this file said until
  2026-08-31**: `tools/missing_ladder.py` splits the label into the five failures it conflates,
  and **44 of the 68 were already in the corpus**, extracted and citable. Run the ladder before
  acting on this column.
· **NEW (1,054)** — seven rows for every one the panel cites. Audited 2026-08-30 by a different
  model with a control group (`tools/audit_rows.py`): **roughly half do not survive an
  independent reading**, and the failure is concentrated, not spread — P6-I1 83% refused,
  P6-I3 80%, P6-I2 67%, against P7-I2's 28%. Gates shipped 2026-08-31; see §5.

Corpus-side retrieval (k = the whole corpus, so this is the ceiling chunking and ranking
impose once the documents are in hand — it does NOT include discovery):
MN prov 0.857 · ID 0.778 · TH 0.714 · CN 0.571 · IN 0.143 (20 of 27 documents never
downloaded) · LA 0.000 (linkage maps no cited law to the corpus — open).

### The missing 68, by where they actually fall out (`tools/missing_ladder.py`, 2026-08-31)

| | not catalogued | fetch failed | not split | article absent | **in corpus** |
|---|---|---|---|---|---|
| before the day's fixes | 2 | 8 | 10 | 4 | **44** |
| after | **0** | 8 | **1** | 4 | **55** |

What remains upstream is eight fetch failures that are the panel's own link rot (HTTP 404) or
hosts answering nothing at all from this network (`www.mca.gov.in`, `upload.indiacode.nic.in` —
both time out on robots.txt *and* on the document, so a robots override would buy nothing).
Everything else is retrieval or grading, which is where the budget below bites.

- [ ] **MN P7-I2 and P7-I5, CN P6-I3, IN P6-I2** — four named misses, each now a specific
      question rather than a general worry. Worth reading the four before any broad change.
- [ ] LA corpus-side recall is 0.000 because linkage links none of its cited laws to the
      corpus, though `link_all` reports 5 of 6 linked. Diagnose before trusting any LA number.

### Owed right now — asked for on 2026-08-28, not yet done
1. [x] **Country list corrected** (2026-08-28) — `FINAL_ROUND_LIST` / `LIVE_TEST_POOL` /
       `NOT_ON_PANEL_LIST` in `backend/schemas.py`, followed through `ECONOMY_UN_NAME`,
       aliases, `frontend/livetest.py`, `tools/readiness.py` and both test files.
       Timor-Leste gained a UN name, aliases, a Portuguese language profile, Portuguese seed
       query terms and a gazette lane (`mj.gov.tl/jornal`, probed 2026-08-28: HTTP 200,
       server-rendered, no WAF). Readiness now rates it **reachable**.
2. [~] **Committed set for 30 Sep: SG · MY · AU + China · India · Mongolia** (decided
       2026-08-28), **plus Russia if it can be made to work**. Six is the minimum; RU is seven.
       RU status after probing 2026-08-28 — **fetch solved, discovery open**:
       · `pravo.gov.ru` robots.txt forbids NOTHING, and its IPS returns whole documents at
         `?doc_itself=&nd=<id>&page=1&rdk=0` (13.8k chars measured). Encoding is **cp1251**,
         including the query string; `?docbody=&nd=<id>` is a frameset holding 586 chars of
         chrome, so the obvious URL looks fine and contains no law.
       · `publication.pravo.gov.ru` is a DEAD END for bodies, and the old "build the lane on
         the sitemap" plan is wrong: the sitemap lists only index/calendar pages, and
         `/Document/View/<id>` carries metadata only (854 chars). Bodies are under `/File`,
         which that host's robots.txt disallows.
       · **Open:** the IPS search reports a result count but injects rows client-side — plain
         HTTP and a default browser render both yield zero `nd=` ids. Try the list frame's own
         XHR, or the rubricator browse. Do NOT chase the answer key's URLs: 24 of the panel's
         28 Russian references are commercial mirrors (garant, consultant), one is official.
       · **2026-09-26 — principal Federal Laws now discovered** (`adapter_russia.py`). The
         2026-09-25 run's 44 documents held no 152-ФЗ: `a1` is the TITLE field and the terms
         were text phrases (3/5 answered 204); no `sort=` meant oldest-first; nothing asked
         for type Федеральный закон; and `rdk=0` is the ORIGINAL text (152-ФЗ without art.
         18.1 or the art. 18 part 5 localisation rule). Measured after, discovery only (no
         grader run): P6 = 22 docs with 149-ФЗ and 152-ФЗ ranked 1–2 at their current
         redaction; P7 = 22 docs with 149-ФЗ, 152-ФЗ, 187-ФЗ, 144-ФЗ in the top 6. 152-ФЗ
         extracts to 30 article provisions incl. 12, 18 (part 5 verbatim), 18.1, 22.1.
         Still open: Government resolutions/orders extract as ONE whole-document provision
         (numbered points, no "Статья"); 126-ФЗ "О связи" (7.3 retention) is not reached.
3. [x] **Budget re-validated on real output** (2026-08-28), `tools/compare_to_key.py`.
       Live SG/MY/AU, both pillars, exported CSV diffed against the panel's own laws:

       | | provisions | LLM calls | cost | minutes | rows | answer-key indicators |
       |---|---|---|---|---|---|---|
       | SG | 6,752 → 6,752 | **3,083 → 760** | $1.08 → **$0.25** | 27 → 11 | 129 → 183 | **7/7 → 7/7** |
       | AU | 4,948 → 4,948 | 2,272 → 2,272 | $0.84 → $0.76 | 29 → 25 | 139 → 344 | 6/8 → 8/8 |
       | MY | 489 → 5,931 | 400 → 1,390 | $0.20 → $0.46 | 7 → 10 | 47 → 313 | 1/8 → 8/8 |

       **Only SG is a test of the budget.** Same corpus both times, three quarters of the
       calls removed, answer-key coverage unchanged and 42% more rows exported. AU's cap does
       not bind at its corpus size, so it ran the *same* 2,272 calls — its 6/8 → 8/8 is
       somebody else's improvement, not this one. MY's corpus went from 489 provisions to
       5,931 when the `lom.agc.gov.my` robots carve-out landed, so its jump is the carve-out.
       Attributing either to the budget would be taking credit for another change.

### Decisions owed by the team (blocking)
- [ ] **Which further economies**, if any, beyond the six committed above. Timor-Leste carries
      a bonus and has nothing built; TH/ID/LA have labels but no lane and no corpus.

### Coverage (scores C1a, C1c)
- [x] **Evaluation corpora built for all seven Round-2 economies** (2026-08-30),
      `python -m backend.corpus.cli catalogue --economy CN --from-database && … build`.
      They are seeded from the panel's citations, so they measure retrieval and extraction —
      never discovery. What building them immediately exposed, per economy:

      | | docs | provisions | chars/doc | chars/provision |
      |---|---|---|---|---|
      | MN | 4 | 397 | 182,000 | 1,303 |
      | IN | 7 | 224 | 57,300 | 1,649 |
      | TH | 6 | 103 | 76,300 | 1,439 |
      | LA | 2 | 452 | 43,800 | 188 |
      | CN | 19 | 261 | **1,966** | 127 |
      | ID | 7 | **7** | 3,465 | 3,465 |
      | RU | 2 | **2** | 1,150 | 1,150 |

      (SG/AU/MY, built from their portals, run 55k–102k chars/doc and 880–1,157 chars/provision.)
- [x] **Article splitters for the four civil-law drafting styles** (2026-08-30) —
      `ARTICLE_PATTERNS` in `extraction.py`: Indonesian **Pasal**, Russian **Статья**, Thai
      **มาตรา**, Portuguese **Artigo N.º**, each written against a real document fetched that
      day and each line-anchored, because most occurrences are cross-references (Thai: 18 of
      76 are headings; Indonesian: 24 of 39). Thailand went from 2 whole-document blocks to
      206 article-level provisions. Portuguese is the one pattern that is case-SENSITIVE:
      "Artigo" opens an article, "artigo" cites one. `tests/test_civil_law_splitting.py`.
- [x] **Fetch fixed where it was ours to fix** (2026-08-30). Three changes, all general:
      · a refusal now escalates to the stealth browser even with `crawl_browser` off
        (`fetch_browser_on_block`) — bpk.go.id refused httpx AND Scrapling with 403 and served
        the browser the same page in full, and `sources.yaml` had said so since 21 August
        while nothing acted on it;
      · a known landing page is followed to the instrument (`_BODY_ROUTES`): bpk
        `/Details/<id>` → the `/Download/…pdf` it links;
      · a fetch failure records WHICH KIND it was instead of "fetch failed" for everything.
      **Indonesia went from 0 usable provisions to 252** (three real statutes, Pasal-labelled).
- [x] **A landing page can no longer masquerade as a provision** — `build._looks_like_a_shell`
      marks a version `shell`, not `split`, when one whole-document block is all that came out
      of under 8,000 characters. `load_provisions` filters on `split`, so a shell cannot enter
      retrieval, a budget or a recall figure. It caught 10 in China, 3 in Indonesia, 2 in India
      and 1 in Russia that had all been counted as built documents.
- [ ] **Most of what is still missing is NOT ours to fix, and that is the finding.** Across
      all seven, the failure taxonomy is now: **13 × HTTP 404 (the panel's own link has
      rotted)**, **11 × robots.txt forbids the path** (mca.gov.in, irdai.gov.in, pfrda.org.in,
      ifsca.gov.in, pbc.gov.cn, ojk.go.id), 4 × 403 the browser could not clear (garant.ru),
      4 × other. So an evaluation corpus can never be complete from the answer key alone —
      each economy needs its own portal adapter. India is the clearest case: 20 of 27
      instruments, almost all link rot or robots.
- [ ] One Thai PDF extracts as `(cid:N)` mojibake — a broken font encoding, the
      `legacy_encoding_risk` hazard the language profile names. OCR would read it; the text
      layer must be rejected first.
- [ ] Indonesian labels show `Pasal 3O` / `Pasal 4O` — a text-layer misread of 30/40. Left
      alone deliberately: Indonesian articles really do carry letter suffixes ("Pasal 28J"),
      so a rule that rejected them would lose real citations to catch a cosmetic one.
- [ ] Portal adapter for RU. Fetch is solved (`pravo.gov.ru/proxy/ips/?doc_itself=&nd=<id>`,
      cp1251, frameset trap documented), but discovery injects rows client-side and has no
      adapter yet — Phase 2 gave TH/ID/LA/SG/CN/TL their own lanes and deliberately left RU for
      Phase 3, since its problem is not the search engine TH/ID/LA shared.
- [ ] CN principal statutes (PIPL / CSL / DSL) only PARTLY survive `cac.gov.cn` being
      unreachable now. Phase 2's `cn_portal` adapter added a second, browser-cleared lane
      (`search.cac.gov.cn`, full-text search by name) that reaches CSL with production query
      terms (2025-12-29 amended text, live 2026-09-08) even in a run where the front/section
      lane was simultaneously blocked by `cac.gov.cn` robots.txt flakiness. PIPL is reachable
      by the same search endpoint standalone (rank #1 on its own name) but is NOT reached in a
      real run: `queries_p6` lists it 13th and the search pass caps at 6 terms
      first-come-first-served. DSL surfaces only a topically-adjacent commentary, not the Act
      page. Fix is query reordering / raising the cap in `data/sources.yaml`, not new code.
- [ ] MY: one cited provision never reaches the shortlist at ANY budget (prov-recall flat
      0.875 from k=40 to k=450, `data/retrieval_budget.json` curve). Depth is not the fix —
      find out which provision and why the ranker cannot see it.

### Cost and reliability (scores C5, and stops burning the shared key)
- [x] Circuit breaker + honest failure classification in the grading loop (2026-08-27).
- [x] Per-economy retrieval budget, measured not hand-tuned (`tools/measure_budget.py`).
- [ ] Re-measure the budget for CN/IN/MN/TH/ID/LA/RU **once their corpora exist** — until then
      they correctly keep the conservative default and pay the old call count.
- [ ] **Prompt caching for the grading call.** The SYSTEM prompt is 2,525 tokens, identical on
      every call — 64% of input cost. ~968 calls on a Singapore pillar-6 run = 2.4M repeated
      prompt tokens. Nothing about recall changes; it is pure refund.
- [ ] Second-pass mode the panel explicitly asks for: re-run engines over already-downloaded
      documents without re-fetching. Check whether the corpus cache already satisfies this.
- [ ] Engine declaration for 30 Sep: pick the frozen pair, one of them open-weight, and record
      each one's measured cost and latency here.

### Submission mechanics
- [ ] Evidence workbook: indicator IDs must be written **as text** — entered as numbers,
      "12.10" collapses to "12.1". Verify the exporter does this.
- [ ] 30-minute clean-machine deploy, walked by someone who did not build it (C4a, 8 points).
- [ ] 5-minute UI walkthrough recording (C3b).

---

## §4 Decisions and traps a future session must not re-litigate

- **A concurrency number measured with IDENTICAL prompts is fiction.** `tools/sweep_local_
  concurrency.py` first sent one repeated request per level and reported 429 calls/min at 64
  threads on the V100 host; acting on it made a real run SLOWER (191.6s against 151.4s, mean
  latency 30.6s against 6.0s). vLLM's prefix cache — **77.7% hit rate, read off `/metrics`** —
  had been serving the whole repeated prompt, so the sweep timed a cache. Re-measured with 144
  DISTINCT prompts the knee is 32. It is not `max_num_seqs` (64) either: the binding limit is
  `max_num_batched_tokens` (8192) against a ~3,900-token grading prompt, so about two prompts
  prefill per scheduler step. The shared SYSTEM prefix is 64% of the prompt BY DESIGN, which is
  exactly why the error was so large. (`backend/providers/llm_local.py` carries both tables.)
- **Retrieval parameters are measured, not tuned.** `hybrid_alpha=0.65`, `retrieve_max_top_k`,
  `retrieve_fraction`, `retrieve_per_law_k=0` come from sweeps against the panel's Database.
  Two counter-intuitive results are settled: a law-level prefilter makes recall WORSE, and
  `per_law_k=3` degenerates into one-provision-per-law. Re-measure before touching:
  `tools/sweep_retrieval.py` then `tools/validate_retrieval.py`. (`docs/retrieval-redesign.md`)
- **A measured budget IS the shortlist depth; an unmeasured economy keeps the global default.**
  Superseded 2026-08-31 the earlier rule "a budget may only ever NARROW a shortlist". Written
  that way — `min(n, cap, max(floor, 5% of n))` — the heuristic stayed in charge and a
  measurement could only ever shrink a shortlist, so Singapore's measured k=450 would have been
  overridden by `ceil(5% x 6,752) = 338` on a real crawl and the measured number never tested.
  The asymmetry behind the old rule still holds and is why the DEFAULT is generous: spending
  too much costs money, spending too little costs a submission row nothing downstream can
  notice is missing. (`backend/pipeline/retrieval_budget.py`)
- **Recall against the panel's labels is counted PER PROVISION, three ways, and the three
  differ enormously.** One bit per indicator saturates on the first hit (Malaysia read 7/8
  against 72 cited provisions). Every cited provision counts documents that never fetched, so
  no depth can move it (India: 1/16, of which 15 never arrived). The number a shortlist budget
  is derived from is `prov_recall_available` — cited provisions the corpus actually holds.
  India is 1/1 and 1/16 simultaneously and both are true. (`backend/eval/harness.py`)
- **A `--live` re-run measures the OLD code unless you pass `--fresh`.** `batch_run.py` has a
  result cache keyed on (economy, pillars, config): a six-economy re-run on 2026-08-31 finished
  in six seconds, exported every CSV, JSON and master file, and exited 0. The only sign was one
  `[cache] result cache hit` line per economy. Reporting those numbers as "after the fix" would
  have been reporting the numbers from before it.
- **The budget table is generated, never hand-edited.** `tools/measure_budget.py` writes it
  with the recall it observed and the date. A hand-typed cap is an opinion wearing a number.
- **"Chapter N" is not a provision target.** `harness.section_key()` returns None for
  structural headings, so a Chapter label can never match and would only depress measured
  recall with no pipeline at fault. `ground_truth._ARTICLE_RE` deliberately excludes it.
- **The deployed site's API keys come from `${VERITRADE_BASE}/.env` ON THE SAGER BOX**, not
  from this repo's `.env`. They are now written there by `deploy/redeploy.sh` from the
  repository secrets (`gh secret set OPENROUTER_API_KEY`), because a key that lives on one
  machine is a key nobody can see rot: the deployed one was revoked, the dashboard still
  reported the engine "ready" (it only ever asked whether a key EXISTS), and every run failed
  with 401 "User not found" while local runs were fine on a different file. The deploy now
  makes one real call against the running container, so a dead key is a red deploy.
- **The shared OpenRouter key has a $20/day cap** (checked 2026-08-27: $18.32 already spent
  that day, $1.68 left). It reports exhaustion as HTTP 403 "Key limit exceeded", which is NOT
  a dead key. `GET https://openrouter.ai/api/v1/key` answers the question in one call.
- **A failed run is not an empty economy.** If grading calls fail, the run still exports a CSV.
  The breaker now says so in the log ("coverage is INCOMPLETE"); never read a zero-row run as
  "this economy has no such law" without checking the `[error]` lines first.
- **Never write a translation into `Verbatim Snippet` or `Law Name`.** The snippet IS the
  citation; a translated snippet is a false citation. Translations live in 2 extra columns.
- **7.1 and 7.2 have INVERTED polarity** in the RDTII scoring rubric — a comprehensive /
  dedicated horizontal framework scores 0. Roll-up takes MIN for those, MAX otherwise.
- **`OUTPUT_TEMPLATE_31MAY.xlsx` mislabels P7-I2** as "purpose limitation". It is
  **cybersecurity**. Ignore that "Indicator Reference" sheet.
- **Streamlit on Windows: `pkill -f "streamlit run"` does not kill it.** Stale code keeps
  serving 8501. Stop it with PowerShell `Stop-Process` and verify by the port-8501 owner.
- **All UI work goes through the `ui-ux-pro-max` skill** before interface code is written.
  Do not reintroduce the retired parchment/serif "Legal Dossier" look.

---

## §5 Recently done

- [x] **PDF text that is not what the page prints** (2027-01-01). (1) A PDF carries two tables for a
      font; in 24 of the 71 collected Malaysian PDFs the one used for copying text is wrong: capitals
      come out small, and in the Communications and Multimedia Act and its Commission Act BOTH "1"
      and "2" come out as one hidden character. "16. (1) The Commission" was read as "16. (?) the
      Commission", so the splitter missed the section. `pipeline/pdf_fonts.py` corrects the table
      from the font's own encoding, and only where the two agree on most letters. Commission Act:
      36 -> 65 units, every section 1 to 55 present; Langkawi Yachting Companies Act: 46 -> 149.
      Capitals also bring back "FIRST SCHEDULE": paragraphs of a schedule had been cited as
      sections. None of the 1,604 PDFs of SG, IN, ID, AU and TH is affected.
      (2) Thai cybersecurity notices: one to six pages in a broken font, bound with a readable
      annex, passed the whole-file check and were quoted as noise. The check is now per page and
      only those pages go to OCR. (3) A section headed "Schedule" ("Schedule / 7. (1) …") was lost.
      (4) The first pillar-4 run of Mongolia stopped on an article numbered "19¹": Python calls
      "¹" a digit and cannot read it as a number.
      Malaysian and Thai runs graded before this date used the damaged text.

- [x] **Discovery outside pillars 6 and 7: the principal law of each KIND of law** (2027-01-01).
      Of the laws the answers cite for nine pillars, about two thirds were never collected. Search
      words name an indicator's SUBJECT, and AU, MY and MN match law NAMES only, so a Corporations,
      Customs or Competition Act could not be found. `rdtii/law_kinds.py` now says for every
      indicator which kinds of law carry its measure and what each kind is called in every statute
      language (no numbers, years or addresses); `pipeline/law_kinds.py` looks those names up in
      the portal's own list and ADDS the best match, never displacing a law. Amending, repealed
      and draft texts are refused; of several texts of one law the newest wins. New lists read:
      SG subsidiary legislation by letter, all AU Acts, all ~90 pages of the Lao gazette, and for
      CN the Ministry of Justice's database of regulations in force (xzfg.moj.gov.cn, 603) beside
      the NPC's texts: a CN law kept from an old Gazette print is now read in its present wording.
      `DISCOVERY_LAW_KINDS=other` (default) leaves pillars 6 and 7 as they were.
      **Measured by collecting only (no grading) on 57 pillar-economy pairs, 801 cited items:
      ready 244 -> 428, law not found 531 -> 367, no item lost.** Completed the same evening for the
      nine economies on every pillar outside 6-7 (India: pillar 4 only), against the earlier run on
      the same 71 pairs, 1,145 items: **ready 392 -> 642, law not found 718 -> 486**, two items lost
      (ID, pillar 12). With the two pairs not measured before: 664 of 1,224.
      **ID, 2027-01-01:** names added for the electronic-systems, industrial-empowerment, domestic-
      product and importer-number rules; four pillars collected again: pillar 2 18 -> 30 of 51,
      pillar 9 24 -> 34 of 49, pillars 3 and 10 unchanged (14 and 2), no item lost; all pairs 686 of
      1,224. The first repeat of pillar 2 had LOST 31 laws: BPK sent its check page for some
      searches and the adapter dropped them with one log line. An unanswered search is now asked
      once more after 60 s and what stays unanswered is counted (`adapter_indonesia.search_twice`,
      `_ASK_AGAIN_AFTER`). In the run that gave 30 the site refused nothing, so the second asking
      is proven by tests only. Earlier ID runs may carry such gaps.
      **Scoring, 2027-01-01:** two Chinese laws were renumbered by revisions of 2025 (Anti-Unfair
      Competition Law 9 -> 10, 21 -> 26; Cybersecurity Law 21 -> 23, 28 -> 30, 37 -> 39, 40 -> 42).
      We read the present text, so right answers were scored as misses. `stage_ledger.gold_key` now
      takes the present number from a checked table and no longer accepts the old one. CN pillars
      6-7 30 -> 31 of 47 (all nine economies 217 of 362); CN pillar 4 graded again with the wider
      search: 9 of 15 (3 before, on the superseded text and its numbers). What is still missing
      is mostly ministry-level rules, licences and guidelines (ID 10 and 11, TH 11, MY 8, 9 and 12). Laws per pair rise by about 10
      (AU from 9 to 17 on average). The names were adjusted while looking at these same items, so
      this is a development figure, not a held-out one. SG pillar 4 gains 17, of which 15 are
      three Acts the portal had refused in the earlier run (time-outs and HTTP 202); a law not
      received is now asked for once more at the end of `collect_laws.py`.
      Not solved: guidelines, licences, FDI policy and catalogues are not laws of a kind; the
      Civil Code and Criminal Law of CN are on no page we may read; MY's subsidiary legislation
      list answers with nothing; Eurasian Economic Union acts are in no RU lane. India gains
      nothing on pillar 4 and pays for it: its unit is the section, so 2,080 became 3,336.
      Scoring trap: `score_collected.py` needs all four splits (`heldout_pillar` too), or MN
      pillar 4 reads 6 ready instead of 14 on the same files.

- [x] **Laos: the gazette's scans are read and cut by article** (2026-12-31). Every law of the
      LA run gave 0 provisions: no installed engine reads Lao. Of its 25 PDFs, 19 are scans, 3
      have an unusable text layer (2 legacy font, 1 junk) and 3 are English translations (which
      were lost too: they were sent back to OCR for not being in Lao). Free Tesseract (`lao+eng`)
      is now picked for LA where installed: `--build-arg INSTALL_TESSERACT_LAO=1`, or the image
      `veritrade:lao` built on Sager from `veritrade:arm64`. About 5-6 s a page a core. New
      `lao_outline.py` cuts "ມາດຕາ N" and puts a misread number right from its neighbours (the
      quoted text stays as read). All 25 documents now give units; of the 22 read by OCR, 19 have no hole
      in their article sequence; the three with holes are 36ce (89-91), d287 (28) and the 1991
      Constitution, which reads badly (57 of 80). One page checked by hand: CER about 4%; the
      reader writes ໝ/ໜ as ຫມ/ຫນ and drops some tone marks, so Lao search terms must allow it.
      Not yet done: a graded LA run with the new image.
      Timor-Leste needs nothing: all 26 documents of its run gave provisions (3,818).

- [x] **China: State Council Gazette lane + a budget defect** (2026-09-29). A web run of CN
      pillar 6 graded THREE documents. (1) `discover_live` cut each portal bucket at
      `max_docs * 3` BEFORE dropping commentary/drafts, and 63 of cac.gov.cn's top 66 were news
      about the measures; the drop now runs first (commit ef9d54b). (2) cac.gov.cn never lists
      the panel's SECTORAL pillar-6 rules (ride-hailing, online lending, credit reporting, maps,
      online publishing), and flk.npc.gov.cn / sousuo.www.gov.cn / sousuoht.www.gov.cn all
      publish robots `Disallow: /`. New lane `cn_gazette` (`adapter_cn_gazette.py`) reads the
      gazette's own issue index on www.gov.cn (allowed), keeps decrees and issued rules (6,041
      instruments since 2000) and SCREENS THEIR TEXT: sentences tying data to the territory (P6)
      or carrying a protection/retention/access duty (P7). Screen v1 let customs rules through
      (goods 出境) and they pushed the Cybersecurity Law out of the run — v2 requires data as the
      subject (59 P6 positives) and the lane's scores stay below cac.gov.cn's named statutes.
      It declares `adds_docs: 30` so it does not compete for the shared 22 slots. POLITE: one request at a
      time, one per second (organisers' template; was four in parallel until 2026-09-29), so
      a cold cache is ~2 h — bounded per run by screen_budget_s, or warmed ahead with
      `python -m backend.pipeline.adapter_cn_gazette --warm`. Sager's cache is warm (~4
      requests per run).
      MEASURED on Sager against the panel's China rows, same code otherwise:
      P6 **2/15 → 8/15 rows, 2/4 → 4/4 indicators**, and the articles match the panel's
      (网约车 art.27, 网络借贷 art.27, 征信业 art.24, 地图 art.34 ×2); P7 4/23 → 4/23 (gained
      会计档案管理办法 art.14, lost 网络数据安全管理条例 art.12 at grading). Both pillars in
      ONE run (the web default) vs the 2026-09-27 run: P6 3/15 → 8/15 rows (PIPL arts.36/38/40
      arrive through the pillar-7 search), P7 4/23 → 5/23; 84 documents instead of 10,
      992 s wall clock, US$1.04. P6-I3 is the unstable one — 地图 art.34 was accepted in the
      pillar-6 run and not in the joint run, with the document present both times. Still missing:
      PIPL in a pillar-6-ONLY run (cac.gov.cn's P6 obligation phrases do not surface it), the
      technical standards (GB/T, JR/T — not in any gazette), and every 7.5 answer.
      `tests/test_cn_gazette.py` (real fixtures; 11 deliberate code mutations all caught).

- [x] **China discovery without instrument names** (2026-09-27). `cn_portal`'s query list
      carried ~17 titles of the panel's own answer-key instruments. Replaced by obligation
      phrases and measured same-day: 6/9 answer-key indicators either way, the same six.
      Three defects found on the way: every multi-word CN search term had searched nothing
      ("+" for a space is never answered; now %20); one TLS failure reading search.cac.gov.cn's
      robots.txt skipped the whole search pass (now read through the impersonating fetcher
      too); news headlines reached the CSV as whole-document rows (a Chinese title that does
      not end in an instrument type is now commentary — 29/29 panel titles pass). Law names
      lose display spaces and zero-width characters (the CN key match read 3/9 for a run that
      was really 6/9). Still title-like: IN `Listing Obligations Disclosure Requirements
      Regulations 2015`, MN `"харилцаа холбоо" тухай`, `банкны тухай` — not yet measured.

- [x] **Grading, checking and three more economies end-to-end** (2026-09-26/27). Grader
      `deepseek/deepseek-v4-flash`, reasoning off (28/28 on a 28-row real-row bench, $0.19/1k
      calls). Every accepted row outside 7.1 is re-read by `deepseek/deepseek-v4-pro-0813`, which
      must quote the statute's words for each element (`mapping.verify_mapping`, `VERIFY_MODEL`):
      on 42 labelled rows it kept 48/48 right and refused 31/36 wrong, and it writes the rationale.
      TH, RU and ID run end-to-end; the eight-economy run cost $1.68 (`outputs/rt_0926d`).
      Declared engines: A `deepseek/deepseek-v4-flash` (open weight), B `google/gemini-3.7-flash`
      (closed; Vals LegalBench 87.26%, 4th of 147, 22 Sep 2026; 28/28 on the bench). The live-test
      screen takes a per-engine API key, held for the session only. CI builds web + desktop only —
      iOS/Android removed (mobile is out of scope).
      Open: the flash grader drops a borderline panel answer in some runs (SG CPC s40 for 7.5 on
      2026-09-27, accepted 10/10 when graded alone); 7.1 row counts vary between runs.
- [x] **Grading verdicts are cached, and grading was the only stage that wasn't** (2026-09-15).
      Keyed on `(model_version, SYSTEM, user prompt)`; two consecutive live SG pillar-6 runs:
      **289.0s → 30.6s (9.4x), grading 113.7s → 0.1s, 320 calls → 0**, CSVs byte-for-byte
      identical. An ENGINE SWAP misses by construction, so the 15 Oct two-engine comparison
      re-grades everything and stays honest. The mock grader is never cached (it is free, and
      the offline demo's determinism must come from its code). A failed call is never stored.
      `backend/pipeline/grade_cache.py`, `tests/test_grade_cache.py`.
      **Shipped OFF (`GRADING_CACHE_ENABLED=false`) at the 2026-09-30 freeze.** Review found the
      hit count is NOT logged (`grade_cache.stats()` has no caller), the store has no expiry,
      and it is read even on fresh runs — "Search again", `--fresh`, every live-test pass — so a
      rehearsal on the 15 Oct machine would make engine A report near-zero time and cost. To
      turn it on by default: bypass reads when `use_result_cache=False`, log the hit count, and
      put cached calls in the run's cost table.
      Found wiring it: **the test suite was contaminating itself through the filesystem** —
      `test_crosscheck.py` pins three different answers to one model id for one prompt, so the
      first test's verdict was served to the rest. Off by default under test now
      (`tests/conftest.py`); it would have persisted between suite runs, which is worse.
- [x] **Three economies re-measured on pillar 6 through three different portal adapters**
      (2026-09-15, 28 min total, $0). SG **reproduces the panel's own citations exactly** —
      PDPA §26 → 6.4 and Companies Act §199(4) → 6.2. AU finds My Health Records Act s.77 under
      **both** P6-I1 and P6-I2, which is what `indicators.py` says the methodology requires.
      MY files PDPA 2010 §129 under 6.4 where the panel scores 6.1 — the documented deliberate
      disagreement, reproducing unchanged.

      | | docs | prov | calls | rows | disc | fetch | extract | retr | grade | total |
      |---|---|---|---|---|---|---|---|---|---|---|
      | AU P6 | 8 | 1,883 | 380 | 7 | 34.6 | 72.5 | 239.6 | 81.0 | 148.6 | 578s |
      | MY P6 | 9 | 2,670 | 536 | 12 | 10.3 | 20.3 | 307.5 | 111.4 | 198.0 | 650s |
      | SG P6 | 18 | 3,807 | 320 | 5 | 14.9 | 228.6 | 34.7 | 47.3 | 123.4 | 450s |

      **Four constants reproduce across all three and predict a run to within 4%:** cold
      extraction ~8.4 prov/s · cold retrieval ~0.21s per candidate per indicator (so it tracks
      **k**, not corpus size) · grading ~2.6 calls/s at 32-way · warm extraction 110-543 prov/s.
      `T ≈ discovery + docs×fetch + prov/8.4 + 0.21×k×indicators + calls/2.6` predicted AU at
      557s against 578 actual and MY at 668s against 650.

- [x] **The live query, profiled stage by stage** (2026-09-14, branch `perf/live-query-speedups`).
      Live SG pillar-7 against the 4x V100 host (`leader`, vLLM 1.2.2 TP4, Qwen3.6-35B-A3B).
      Where a warm run's time goes: **grading 151.4s (76%)**, retrieval 12.6s, extraction 9.1s,
      discovery 24.9s, fetch 0.0s. Cold: extraction **617.1s**, fetch 126.9s, discovery 112.4s.
      Shipped: grading concurrency 16 → **32** (3.36 vs 2.64 calls/s end to end); the BM25 index
      is built once per CORPUS instead of once per indicator (19.53s → 6.78s, rankings
      byte-identical, `tools/bench_bm25_cache.py`); web search now runs AFTER the portal lanes
      (it was spending 22s of a 24.9s discovery, and 90s of a 112.4s one, proving that every
      engine still answers 403/202).
      Measured and REJECTED, so they are not retried: parallelising the per-indicator
      retrievals is **1.00x** at 2/3/5 workers (the cross-encoder is torch and already saturates
      the cores — and it is **97.1%** of retrieval time, `tools/profile_retrieval.py`);
      cross-encoder thread/batch tuning is worth 4%, and 12 threads is WORSE than 6 on a
      12-core box.
- [x] **`sso.agc.gov.sg` throttles with an AWS WAF challenge, and the portal lane could not see
      it** (found and fixed 2026-09-14). A run returned **7 documents instead of 22 and 434
      provisions instead of 5,276**, exported a clean CSV and logged nothing — while the
      web-search lane in the SAME run reported its own 202s loudly. SSO answers a burst with
      HTTP 202 and 2,432 bytes of challenge JavaScript; `portal_get` read "202 with an EMPTY
      body is a throttle, 202 WITH content is a real response", which was true when written on
      2026-08-01 and false once the throttle grew a body. Now matched on the vendor's own
      client-side marker (AWS WAF / Cloudflare / Imperva) rather than on size, and on giving up
      it says the lane's coverage is INCOMPLETE. `tests/test_portal_challenge.py`.
      **Operational consequence for 15 Oct:** re-running discovery for the same economy trips
      this. The panel's own second-pass requirement (engine A then engine B over the SAME
      documents) is safe because it re-reads the cache, but a repeated FIRST pass is not.

- [x] **Phase 2 — ten of eleven economies now reach their own portal** (2026-09-08). Web search
      answers HTTP 403 from every engine (Serper spent, DuckDuckGo/Mojeek blocked), so six
      economies that depended on it entirely got a portal-native lane: Timor-Leste
      (`tl_gazette`), Laos (`la_gazette`), Thailand (`th_law_api`), Singapore (`sg_sso`), China
      (`cn_portal`), Indonesia (`id_bpk`) — shared mechanics in `backend/pipeline/portal.py`.
      Two shared-layer defects fixed along the way: a portal-enumerating adapter was being
      called once per query term instead of once per source, and the search circuit breaker
      now opens on consecutive failures even with a spent key configured.
      **Singapore, binding per this task's brief**: its live number was never measured before
      (SSO was throttling when its own task ran, 202/empty-body, so it was recorded
      unmeasured rather than carrying an August figure forward). Retried live here,
      2026-09-08: `sg_sso`'s own `search_sg_sso`, called directly with the pipeline's real
      crawl headers, enumerated **524/524 current Acts in 15.6s — NOT throttled**. (A first
      attempt using only a bare User-Agent got HTTP 403 on every window; that was a header
      mismatch in the check, not a portal throttle — confirmed by re-running with the real
      `discovery._headers()`.)
      **Step 3's eleven-economy table, run through the real `discovery.discover()` dispatch,
      each economy budgeted a few minutes** (this sandbox's outbound network to
      `html.duckduckgo.com` fails on every call — the same condition Task 8 hit — so any
      economy with even one `adapter: websearch` source in `data/sources.yaml` stalls in that
      loop before ever reaching its portal-native lane; LA/MN/TL carry no such source and
      finish fast):

      | econ | docs | net queries | seconds |
      |---|---|---|---|
      | AU | TIMEOUT | ~2 terms stuck | >220 |
      | CN | TIMEOUT | ~2 terms stuck | >240 |
      | ID | TIMEOUT | ~2 terms stuck | >220 |
      | IN | TIMEOUT | ~2 terms stuck | >220 |
      | LA | 22 | 0 | 48 |
      | MN | 22 | 0 | 19 |
      | MY | TIMEOUT | ~2 terms stuck | >220 |
      | RU | TIMEOUT | ~2 terms stuck | >220 |
      | SG | TIMEOUT (via `discover()`; `sg_sso` direct: 524 docs, 15.6s) | ~3 terms stuck | >260 |
      | TH | TIMEOUT | ~2 terms stuck | >220 |
      | TL | 22 | 0 | 185 |

      22 is `settings.discovery_max_docs`, not a portal ceiling — LA's own adapter enumerated
      400 documents before the cap. `tools/readiness.py` moves CN/ID/LA/SG/TH/TL to
      `EXTRACTED` (each backed by a live fetch+extract through the real chain, not just
      discovery: e.g. LA's Constitution PDF → 47 real provisions, this task, 2026-09-08; TH's
      Cybersecurity Act 2019 → 1 whole-document provision, `content_all` has no newlines so the
      line-anchored มาตรา splitter cannot fire, task 4). **None promoted to `MEASURED`** —
      neither grader is reachable (local server refuses connections, OpenRouter answers 401
      "User not found", revoked), so nothing this phase is scored.
      Per-economy limits disclosed in CLAUDE.md: TL's gazette index stops at 2012; LA's crawl
      sees ~20 of ~89 pages; TH's provisions were whole-document, not article-level
      (fixed 2026-09-26: the adapter now rebuilds each Act from `law/detail`'s per-มาตรา items, one article per line — PDPA มาตรา 28/41 are their own provisions); SG's four
      sort windows cover current Acts but not 5,843 subsidiary instruments; CN's section
      indexes don't paginate and PIPL misses the search pass's 6-term cap under real query
      ordering; ID reads page 1 of search results only. RU stays unsolved — Phase 3.

- [x] **Phase 1 — pre-retrieval failures made loud** (2026-09-07). Serper answered HTTP 400
      "Not enough credits" and `_serper()` returned `[]`, so a spent key read as an economy
      with no law; `data/cache/_search.json` held 890 entries last written 2026-08-31 with no
      TTL, and Singapore (websearch-only) was replaying them. Engines now raise
      `EngineUnavailable`, cache entries carry `fetched_at` + engine and expire after
      `search_cache_max_age_days=7`, and `discovery.explain_empty_discovery` emits the
      `[error]` pair. `tools/cache_gc.py` gives the 1.3 GB cache a lifecycle.
      `tests/test_websearch_diagnostics.py`, `test_empty_discovery.py`, `test_cache_gc.py`.

- **2026-09-06** **P7-I3 gates STAGED (not shipped), and a tool that checks a gate before it ships.**
  `tools/check_gates.py` scores a candidate gate against the three populations `replay_grade`
  uses, offline and with no LLM call, by joining `logs/audit_after_20260831.json` to the
  snippet each verdict was passed on (184 of 184 rows join). Two P7-I3 gates are staged in
  `tools/candidate_indicators.py`, NOT shipped — the file's own workflow says measure with
  `replay_grade.py` first and I had it backwards, so they were pulled back out of
  `indicators.py`. Screened offline: a retention DUTY and a period must both be present (catches 22 of the 34
  auditor refusals, harms 0 of 9 panel rows and 0 of 13 upheld), and a ceiling is not a
  minimum (2 of 34, 0 harm). 7.3 was the worst indicator we file — 13 of 47 upheld against the
  panel's 7 of 9.
  Three of the four rules READING the refusals suggested were wrong, and only measurement
  caught them:
  · "a literal duration must appear" refuses SG Employment Act s.95, a panel row — "keep for
    the period prescribed" delegates the length while keeping the duty. The duty/power split
    is the real line, not the presence of a number.
  · "a ceiling disqualifies" appeared to refuse 2 panel rows; that was the DETECTOR reading
    penalty boilerplate ("a fine not exceeding $10,000") as a retention ceiling, not a finding
    about the panel. Scoped to the retention context it is clean. The gate now warns the
    grader about that trap in as many words.
  · requiring a modal verb refuses AU Privacy Act s.20X, which sets retention periods in a
    TABLE and never says "must".
  **Blocked on a grader.** `replay_grade` needs an LLM and neither is reachable: the
  self-hosted `leader` serves nothing on 8090 (host pings over Tailscale, port refused),
  and OpenRouter answers 402 `Insufficient credits` for paid AND `:free` models alike.
  Note for whoever checks next: `GET /api/v1/key` reporting `limit_remaining: 20` does
  NOT mean there is money — that field is the DAILY SPEND CAP, and the balance it is
  drawn from is not in that response. Bring one grader up, then run:
      python tools/replay_grade.py --variant baseline  --indicators P7-I3
      python tools/replay_grade.py --variant candidate --indicators P7-I3
  Ship only if CONTROL and UPHELD hold while REJECTED falls.
- **2026-09-06** **P7-I5 gets no gate, and that is the result.** Both rules the 19 refusals
  suggested are refuted by the panel's own rows: "the object reached must be PERSONAL DATA"
  refuses 19 of its 24 (SG CPC s.39 "Power to access computer", AU DAT Act s.104 "Power to
  require information and documents" — none says "personal data"), and TIA s.110 "agencies may
  APPLY for stored communications warrants" is a panel row of exactly the procedural shape we
  were about to exclude. The panel's test is a state power to COMPEL access to information
  held by others. **The auditor is stricter than the scoring authority here, so P7-I5's
  measured 60% precision is itself suspect** — do not act on that number without re-reading.
- **2026-09-06** **`audit_rows.py` checked independence against the wrong thing.** It compared
  the auditor to `settings.openrouter_model`. Grading moved to a self-hosted model while
  `.env` still named an OpenRouter one, so auditing with the local grader would have passed a
  guard built to stop exactly that — silently, the system marking its own homework. It now
  reads `model_version` off the rows being audited. Qwen3.8-Flash-Next IS independent of the
  2026-08-31 export (mistral-small-3.2 graded it); mistral is not.
  `tests/test_audit_independence.py`, `tests/test_gate_check.py`.

- **2026-08-31** All six economies re-run live on the day's fixes (`outputs/after_fixes/`,
  `logs/rerun_20260831.log`). **$7.39 and 186 minutes**, against $2.07 / 72 min before.

  | | panel cites | HIT | wrong indicator | missing | rows exported |
  |---|---|---|---|---|---|
  | SG | 12 | 9 → 9 | 0 → 0 | 3 → 3 | 167 → 349 |
  | AU | 15 | 6 → 8 | 1 → 1 | 8 → 6 | 299 → 402 |
  | MY | 48 | 12 → 19 | 10 → 6 | 26 → 23 | 272 → 426 |
  | CN | 37 | 14 → 21 | 3 → 1 | 20 → 15 | 138 → 473 |
  | IN | 16 | 7 → 7 | 2 → 2 | 7 → 7 | 172 → 162 |
  | MN | 20 | 7 → 8 | 9 → 10 | 4 → 2 | 101 → 309 |
  | **all** | **148** | **55 → 72** | **25 → 20** | **68 → 56** | **1,149 → 2,121** |

  Cited provisions found rose 31%, misfilings fell, misses fell — and output volume nearly
  DOUBLED. China gained most (the `</html>` parser fix took its corpus from 335 to 765
  provisions); India moved not at all, because 15 of its 16 cited provisions are on hosts that
  answer nothing.
- **2026-08-31** **The confidence formula has never rejected a row.** Of 2,320 mappings, 199
  were quarantined and ALL 199 came from the two hard caps (82 scope, 117 topical); ZERO came
  from the weighted sum. `snippet_grounding` is 1.000 on every row ever scored — the snippet is
  copied out by extraction and the model never writes it, so the question has one possible
  answer and 20% of the weight is inert. `scope_alignment` is 1.0 on 94%, and the model self-
  reports `legal_match` 0.9 on 79%. The floor is ~0.71 against a 0.60 quarantine threshold: the
  two cannot meet. 1,801 of the 2,121 surviving rows land in "needs review", so that band
  flags 85% of the output and tells a reviewer nothing.
- **2026-08-31** Acceptance concentrates in the three indicators whose test is not checkable.
  Same corpus, same model, same shortlist: AU P7-I4 ("appoint a DPO / run a DPIA") accepted 3
  rows; P7-I5 ("government access to personal data") accepted 143, P7-I1 106, P7-I3 59. The
  difference is that P7-I4 asks a yes/no question about a named artefact. That is the shape the
  P6 gates took on 2026-08-31 and the shape P7-I5/I1/I3 still need.
- **2026-08-31** **The AU evaluation corpus is 53% amending instruments** — 9,684 of 18,262
  provisions whose text is "omit X, substitute Y", carrying the vocabulary of the law they amend
  while not being operative law. Australia publishes COMPILATIONS, so their effect is already in
  the principal Act: they are duplicate text. Every AU retrieval number measured on 2026-08-31
  is therefore measured against a corpus half of which the live pipeline never sees — including
  the cap of 450 that doubled the LLM spend. On the filtered corpus, AU P7-I5 ranks improve
  665 → 268 (DAT Act s.104) and 901 → 434 (TIA Act s.10), and the top 12 goes from 13 amendment
  Acts, Hazardous Waste, Fair Work and an "ANZ submission" to 12 of 12 on-topic.
  The LIVE path is clean — `discovery._drop_amendment_docs` already runs for SG/AU, and 0 of
  402 exported AU rows come from an amending instrument. This is an evaluation-corpus defect,
  so it corrupts measurements, not the submission.
- **2026-08-31** Localisation precision. All 24 auditor-refused P6-I1/I2/I3 rows read, grouped
  by fault, and three negative gates written against the groups: the thing restricted must be
  DATA (India's Chemical Weapons Convention Act was exported as a cross-border data ban), a
  storage rule must NAME A PLACE (six record-keeping duties silent on where), an infrastructure
  rule must NAME INFRASTRUCTURE (a ministry's functions read as a server mandate). The fourth
  group — a conditional regime filed as a ban — is deliberately left alone: a rule strong enough
  to catch it loses Malaysia's PDPA s.129, which the panel scores as a ban because its gazette
  whitelist is empty. Measured by `tools/replay_grade.py` over 107 exported rows, twice,
  identically: **CONTROL 11/11 held, UPHELD 8/8 held, REJECTED fell 4 → 14 of 24.**
- **2026-08-31** `tools/replay_grade.py` — re-grades rows already exported under a proposed
  definition, no crawl. The previous definition change was judged by re-running three economies
  (forty minutes, real money, recovered nothing) when a definition edit can only alter the
  grader's verdict on a provision it was already shown. Staging area: `tools/candidate_indicators.py`.
- **2026-08-31** **`www.gov.cn` emits a stray `</html>` in its page header.** lxml obeys it,
  treats the document as finished and discards the entire statute — no exception, no warning, a
  short and perfectly valid string. Nine Chinese documents recorded as "shell" were this,
  losing **25x to 155x** of text (Counter-Espionage Law, Network Data Security Regulation,
  Industrial and Telecom Data Protection Measures). `ocr._soup` now checks the yield against a
  regex estimate and retries with html.parser. **CN: shells 10 → 1, split 9 → 18, provisions
  335 → 765.** `EXTRACT_FORMAT_VERSION` → v5, because the cache key is the document's bytes and
  a rebuild kept serving the collapsed text.
- **2026-08-31** Two smaller honesty defects found while diagnosing it: a document yielding
  ZERO characters was recorded as state "split" (built successfully), and "SKIPPED by
  robots.txt" was logged both for a host that refuses us and for one whose robots.txt is
  unreadable because it answers nothing. The second cost half an hour of misdirected diagnosis.
- **2026-08-31** Retrieval budget re-measured per provision (`logs/budget_measure_20260831.txt`,
  `data/retrieval_budget.json`). Of the cited provisions THE CORPUS HOLDS, reached at k=450:
  **SG 12/12 · CN 26/29 · MN 20/20 · AU 10/21 · MY 25/55 · IN 1/1**. Three readings:
  · **SG's shipped cap of 80 was losing 2 of its 12** — provisions already in the corpus that
    the shortlist never reached. That is part of the 55 "in corpus but not in the submission".
  · **India's 1/16 on all cited provisions is not a retrieval failure at all** — 15 of the 16
    never fetched. Splitting the metric is what makes that visible; a cap chosen from 1/16
    would only have bought calls.
  · **AU and MY are a RANKING problem, not a depth problem.** AU goes 3/21 → 10/21 while k
    rises elevenfold and still loses half. Extending the ladder past 450 buys recall at a very
    poor rate; a better ranker is the lever.
  Recall was still rising at k=450 for five of six, so every "plateau" claim in the file now
  says so — `_derive` used to assert a plateau unconditionally, which was false for five.
- **2026-08-31** A measured cap now IS the depth. It was written `min(n, cap, max(floor, 5% of
  n))`, so the heuristic stayed in charge and a measurement could only ever SHRINK a shortlist:
  Singapore's measured k=450 would have been overridden by ceil(5% x 6,752) = 338 on a real
  crawl, and the measured number never tested. Cost of the correction across the six
  economies: **~6,300 → ~21,000 grading calls, $2.07 → ~$6–7 a submission.**
- **2026-08-31** `harness.evaluate` recorded **one bit per indicator** — did ANY cited provision
  arrive — and the retrieval budget was derived from it. On Malaysia that bit reads 7/8 while
  the panel cites 72 linkable provisions there, so it saturates long before recall does.
  `prov_recall_each` (all cited) and `prov_recall_available` (those the corpus holds — the one a
  depth budget can move) are added; the old bit is unchanged, because the shipped retrieval
  parameters were swept against it.

- **2026-08-28** The deployed site could not judge a single provision: its key lives in a file
  on the Sager box, hand-edited and re-checked by nothing, and it had been revoked. Keys now
  come from the repository secrets, the deploy proves one real call inside the running
  container, and `rotate-key.yml` replaces a credential without queueing behind the suite.
- **2026-08-28** Country list corrected to the panel's eight; Timor-Leste now exists in the
  codebase (code, UN name, aliases, Portuguese profile, seed query terms, gazette lane, map).
- **2026-08-28** Budget validated on exported CSVs (see §3.3). Two defects found doing it: a
  non-reentrant lock in the circuit breaker that deadlocked the run and hung CI for two hours,
  and `openpyxl` never declared in requirements, so a clean clone could not read the panel's
  workbooks at all.

Older milestones (2026-08-25, 2026-08-27) are pruned per the rule in "How to keep this file useful" — they are in git history.

---

*Last updated 2026-08-31.*
