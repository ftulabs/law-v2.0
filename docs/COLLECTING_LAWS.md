# Collecting laws and articles for a benchmark

What the discovery and splitting code offers on its own, without a language model. Everything
here reads official portals only, keeps to their `robots.txt`, and costs nothing.

## The one command

```bash
python tools/collect_laws.py --economy ID --out outputs/laws
```

It searches the economy's portals for pillars 6 and 7, downloads what it finds, reads scans, and
divides each law into its articles. It writes `ID_laws.csv` (one row per law), `ID_provisions.jsonl`
(one line per article, exact wording, with its page) and `ID_discovery.log`.

| Need | Command |
| :--- | :--- |
| Only the list of laws | add `--discover-only` |
| Only one topic | `--pillar 7` |
| Split files you already have | `--files a.pdf b.html --economy ID` |
| Every law in force, not a search | `python -m backend.corpus.cli catalogue --economy MY`, then `build --economy MY` |

Economy codes: SG AU MY CN IN MN TH RU ID LA TL.

## Read `split_state` before using an article number

| Value | Meaning | As a citation |
| :--- | :--- | :--- |
| `units` | divided at the law's own numbered articles | yes |
| `whole` | a short text with nothing numbered | cite the document |
| `passages` | a long text, no numbering found, cut by length | **no**: the labels are ours |
| `not received` / `failed` | the file did not arrive or could not be read | nothing to cite |

## What to know before trusting the list

- **A law in the list was found by a search. It is not a judgement that it answers an indicator.**
  A benchmark whose laws come only from this list cannot measure discovery: it would contain
  nothing the tool misses. Take the reference laws from another source and use this for their text.
- A search that a portal did not answer is counted and printed. A list made on such a day is short.
- Text is the portal's present version. The date is in `amendment_date` where the portal gives one.
- Known gaps: Timor-Leste's gazette index stops at 2012; Laos is read for about 20 of 89 pages;
  Thailand's gazette index cannot be read by a program; some Bank of
  Thailand and older Indian PDFs carry broken fonts; three Indian telecom Rules exist in Hindi only.
- A law may be printed in several files (Australian volumes, Indonesian parts). Read it with
  `backend.pipeline.volumes.fetch_body` and `read_document`, as this tool does; calling
  `fetch.fetch_to_cache` and `extraction` directly gives the first file only.
- Indonesia's portal has no consolidated texts. What amended or replaced a law is collected beside
  it, and the `validity_note` column says so; withdrawn Indian texts are marked the same way.
- `flk.npc.gov.cn`, `data.gov.in` and `irdai.gov.in` forbid crawling and are never requested.

## Time

Most economies take 5 to 25 minutes the first time and far less after, because downloads are kept
in `data/cache`. Australia is longer: a large Act comes in up to seven volumes. China's two listing
sources are read once in full (NPC about 19 minutes); fill them beforehand with
`python -m backend.pipeline.adapter_cn_gazette --warm`, then
`python -m backend.pipeline.adapter_cn_listing --warm` (about an hour together). India's first search took about two hours on
2026-12-25 and four minutes for one pillar once its texts were stored. Run one economy at a time.

## Keeping a stored library current

`python -m backend.corpus.cli refresh --economy SG` searches the portals again, asks the source of
every law it finds or already holds for its text, splits it, and stores a new version only where
the articles differ. No language model and no paid service is used. `--due` does the countries whose
turn it is; `--limit 3` tries the first three laws.

- The previous version is kept, marked as replaced. A failed download, a page that is not a law or a
  law with a volume missing replaces nothing, and a law today's search misses is never deleted.
- An administrator follows it under **Law library** in the dashboard: what is stored for each
  country, what the last check found, what could not be checked, "Check now", "Stop this check",
  and a schedule (off until turned on). One check runs at a time, in a process of its own.
- An analysis run within 24 hours of a check reads the same downloads without asking the portal.
  Later it asks again, but a file that has not changed is not extracted twice.

## Switches, for ablations

Set in `.env` or the environment.

| Variable | Off means |
| :--- | :--- |
| `DISCOVERY_REGULATOR_LANES=false` | statutes only: no regulators' own publications, no Australian instruments |
| `DISCOVERY_CN_LISTINGS=false` | China without the State Council library and the NPC texts |
| `DISCOVERY_LANE_QUOTAS=false` | all sources compete for one budget |
| `DISCOVERY_SOURCE_BASE_DOCS=false` | every economy gets the common budget |

## Measuring a whole run

`tools/measured_run.py` runs an economy end to end with a grader; `tools/stage_ledger.py` then says,
for every reference item, at which stage it was lost. `tools/measure_not_discovered.py` repeats
discovery and splitting alone for the items an earlier run never found.
