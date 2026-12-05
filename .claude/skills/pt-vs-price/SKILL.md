---
name: pt-vs-price
description: Build a single-stock "analyst price targets vs actual price moves" report (markdown + interactive HTML) — how accurate the Street's targets were, whether targets follow or predict the price, raises vs cuts since the high, and a PDF-cited "what the broker notes said" timeline with clickable event markers. Combines the free Yahoo analyst history (yfinance upgrades_downgrades) with targets string-matched in the user's zsxq broker PDFs. Use when the user asks "how accurate are analyst targets on X", "PT vs price for X", "are the price targets on X too high", "build the PT report for X", "same report as Broadcom for X", or "/pt-vs-price X".
---

# PT vs price (single stock)

Scores every analyst price target on one stock against what the stock then did,
and explains the big moves from the broker notes in the local zsxq library.
Reference outputs: `reports/pt_accuracy/Broadcom_NASDAQ_AVGO_PT_vs_Price_<asof>.html`
(45 PDF-verified calls, deep events timeline) and
`reports/pt_accuracy/TempusAI_NASDAQ_TEM_PT_vs_Price_<asof>.html` (thin PDF layer,
Yahoo-heavy).

**Interpreter:** `/opt/anaconda3/bin/python3` for every script. Run from the
main project dir `/Users/x/projects/financial_agent`.

**No LLM API.** The agent reads the PDFs and writes the two JSON inputs; the
scripts only fetch prices, score, render and check.

## The code (all reusable, nothing per-ticker)

| Piece | What it does |
|---|---|
| `scripts/pt_ticker_report.py` | The generator. Loads prices + benchmarks + Yahoo analyst history (split-adjusted), merges the PDF-verified calls, scores each call (implied upside vs close before the call; 3/6/12m return; excess vs S&P 500 and a sector index; touched-PT; on-pace; rank IC), half-year cohorts, raises vs cuts by quarter and since the 12-month high, "do targets follow the price", "why targets sit above the price", consensus vs price 12 months later, Yahoo-vs-PDF agreement, the events timeline. Writes `.md`, `.html`, scored `.csv` and 3 PNG charts. |
| `scripts/pt_report_html.py` | The interactive HTML (Plotly 3.0.1, light/dark, phone layout): broker-coloured targets (circle = Yahoo, diamond = PDF), click a diamond → its PDF, click a numbered event circle → info box (bullets + sources, price around the date, target changes that week), multi-column sortable tables. |
| `scripts/pt_accuracy.py` | Shared helpers (`close_on_or_before`, `split_factor_after`, `UPSIDE_BOUNDS`, rating buckets). |
| `scripts/pt_context.py` | Non-PDF context: `moves` (every daily move ≥ 8% and every ≥ 25% swing, each paired with the 8-Ks filed in the 4 days before — items decoded, Exhibit 99 links — and Yahoo rating changes nearby; lists the moves with nothing nearby), `filings` (8-Ks + exhibits), `fetch URL --find …` (HTTP status + string-match a transcript / news page before citing it). Also `item_kind` / `KINDS` — the source-kind labels. |
| `scripts/pt_holders.py` | "Who owns it" section (on by default; `--no-holders` skips): top 13F institutions and funds with last-period change in shares and an *estimated* price for that change (average close over that quarter/month — 13F has no prices), and 12 months of Form 4 insider sales/purchases with real prices, largest sellers, chart. Standalone: `pt_holders.py TICKER`. |
| `scripts/pt_verify.py` | `scan` (full-text library search), `row` (build a verified row with canonical `pdf_url`), `check` (PT + prior PT string-match in the PDF), `check-events` (every number in every bullet / framing cell found in its source — PDF, web page that must return 200, or Yahoo analyst history ±days), `trace` (per-note hit counts + snippets for a list of concerns, one broker or all — evidence for the framing table). |
| `scripts/persist_pts.py --replace` | Tier-2 helper to store verified PTs in `db/stock_price_target.db`. |
| `.claude/skills/zsxq-company/scripts/find_company_reports.py` | Candidate PDFs by ticker / name (titles, summaries, cards). |
| `download/zsxq_downloader.py` | Pull the newest notes before searching. |
| `.claude/skills/zsxq-analyze/scripts/ocr_pdf.py` | OCR image-only notes (Apple Vision). Caches to `pdf_files.ocr_text` **only when run on the whole document** (no `--pages`); `pt_verify.py check` needs that cache. |

## Inputs to decide (state them, don't ask)

- **Ticker** (Yahoo form, US listings: `AVGO`, `TEM`).
- **Name** and **slug** — English name first, matching any existing report
  folder: `ls reports/company reports/pt_accuracy | grep -i <name>` (e.g.
  `TempusAI_NASDAQ_TEM`, `Broadcom_NASDAQ_AVGO`).
- **Sector benchmark** `--sector-bench` / `--sector-label` for excess returns.
  Defaults to `^SOX` (semis). Pick the closest liquid index/ETF: `XLV` health
  care, `XBI` biotech, `IGV` software, `XLF` financials, `XLY` consumer, `XLI`
  industrials, `^SOX` semis. Say which one you used.
- **As-of date** = last trading day (`--asof`).

## Workflow

### 1. Pull and find the broker notes

```bash
/opt/anaconda3/bin/python3 download/zsxq_downloader.py --query "<Company name>" --count 40
/opt/anaconda3/bin/python3 download/zsxq_downloader.py --query <TICKER> --count 40
/opt/anaconda3/bin/python3 .claude/skills/zsxq-company/scripts/find_company_reports.py "<name or ticker>" --limit 60
```

Titles and summaries miss sector notes and primers that mention the company
inside. When that returns fewer than ~5 company notes, also run the full-text
scan (minutes; read-only):

```bash
/opt/anaconda3/bin/python3 scripts/pt_verify.py scan "<Company name>" <TICKER> --since <IPO or 2 years back> --out <scratchpad>/hits.json
```

Also read the PT DB as a pre-pass (read-only; rows can be mis-tagged — verify
against the PDF): `price_targets` where `company_ticker` matches.

### 2. Read each candidate and record verified calls

For every note that states **this company's** rating and target:

- Read the cover / first pages (`fitz` text; if empty, OCR the whole document
  with `ocr_pdf.py --file-id <id>` so the text is cached).
- Date = the date printed in the note (filename suffix `-YYMMDD` is a good
  check; zsxq `create_time` is the upload date, often days later).
- Record rating, PT, prior PT (only if the note states it), currency.
- Skip: sector tables that list a target without the broker's own rating
  call on that date, "++"/not-rated entries, PTs for other tickers.
- Build each row with the helper so `pdf_name`/`pdf_url` are canonical:

```bash
/opt/anaconda3/bin/python3 scripts/pt_verify.py row <file_id> --date 2026-09-21 --broker "Goldman Sachs" --rating Neutral --pt 75 [--prior-pt 70]
```

Save the array as `reports/pt_accuracy/<Slug>_verified_pt_calls.json`
(sorted by date; optional `date_note`). Then:

```bash
/opt/anaconda3/bin/python3 scripts/pt_verify.py check reports/pt_accuracy/<Slug>_verified_pt_calls.json
```

Must print `N/N rows verified`. Fix or drop any ✗ row. Persist the verified
rows with `scripts/persist_pts.py --replace` (needs `ticker`, `company_name`,
`broker`, `rating`, `pt`, `ccy`, `file_id`).

A thin PDF layer (0–3 calls) is fine for the statistics — the Yahoo history
carries them — but not for the timeline: fill it from filings, calls and news
(step 3a). Say so in the events `note` and in the reply.

### 3. Curate the events timeline (`--events`, optional but expected)

Look at the price path (12-month high, big drawdowns/rallies, dates of the
verified notes). Write `reports/pt_accuracy/<Slug>_why_it_moved.json`:

```json
{"ticker": "TEM",
 "title": "From the October 2025 high to today — what the broker notes said",
 "peak": {"date": "2025-10-08", "price": 103.25},
 "note": "Caveats: how many notes exist, which stretch no PDF explains.",
 "events": [
  {"date": "2026-09-21", "title": "Short plain-English headline",
   "price_note": "close $77.84 the day before",
   "items": [{"text": "One paraphrased point; every number in it appears in the PDF.",
              "label": "Goldman Sachs, 2026-09-21", "file_id": "814824821558482",
              "pdf_url": "<from pt_verify.py row / zsxq_fts._pdf_url>"}]}
 ],
 "before_peak": {"title": "Were these risks visible before the high?",
                 "summary": "...", "items": [ ... ]}}
```

Rules:
- One event per dated catalyst (results, guide, initiation, financing,
  regulatory decision, a wave of raises/cuts). 3–10 events.
- Each bullet paraphrases one source. Numbers only from that source; prices
  in `price_note` come from Yahoo closes. Non-PDF sources (Yahoo analyst
  history) use `"url"` instead of `file_id` and must be HTTP-checked (200).
- Don't attribute a sentence that belongs to another company in a multi-name
  note; don't infer dates the note doesn't give ("recent FDA approval" stays
  "recent").
- `peak` and `before_peak` are optional; include `before_peak` only when PDFs
  from before the high exist to test "was this visible earlier?".

### 3a. When the PDF layer is thin — filings, earnings calls, news

Broker notes give the "why"; when the library has few, rebuild it from other
sources and **label every item by kind** (`"kind"` in the item; inferred when
omitted: `file_id` → broker note, `sec.gov` → company filing,
`finance.yahoo.com/quote/…` → Yahoo history, any other URL → news; set
`"kind": "call"` for transcripts):

```bash
/opt/anaconda3/bin/python3 scripts/pt_context.py moves <TICKER> --since <2y back> --asof <D> --out <scratchpad>/moves.json
```

1. **Company filings** (free, primary): each move's 8-K — results (item 2.02,
   Exhibit 99.1: revenue, guidance), deals (1.01 / 2.01), financing (2.03),
   other events (8.01). Cite the Exhibit 99.1 or the 8-K document itself.
2. **Earnings-call transcripts** — the analysts' questions are the best free
   proxy for what worried them each quarter (renewals, cash burn, deal terms,
   competition). Fetchable sources that work with `fetch`: Motley Fool
   (`fool.com/earnings/call-transcripts/…`) and Equibles
   (`equibles.com/stocks/<t>/calls/<yyyy>-q<n>`, labelled by fiscal quarter).
   Investing.com, Seeking Alpha, Benzinga, TipRanks/TheFly and TheStreet return
   403 to scripts — don't cite them (link rule: only 200s ship).
   Paraphrase who asked what; numbers only if the transcript has them.
3. **News** for moves with no filing nearby (`moves` lists them): prefer
   Yahoo-hosted articles (Zacks, 24/7 Wall St.), Trefis; avoid auto-generated
   "stock news" mills. Say when the cause is a partner's or the sector's news,
   and list moves no source explains in the events `note`.

Run `fetch URL --find <number> …` on each page before citing it.

### 3b. Trace how a broker's framing changed (`framing`, when a cut cites new concerns)

When a target cut (or raise) lists reasons, check whether the same broker said
those things before the move — or only after the price had moved. Run `trace`
over that broker's verified notes with one regex per concern:

```bash
/opt/anaconda3/bin/python3 scripts/pt_verify.py trace reports/pt_accuracy/<Slug>_verified_pt_calls.json \
  --broker "Goldman Sachs" --term "MediaTek" --term "land/power=land, power|power and shell|powered[- ]shell" \
  --term "funding=emerging hyperscaler|customer financing|external funding"
```

Read the snippets, not just the counts: a hit inside the standard
"downside risks" boilerplate is not the same as the argument. Then add to
the events JSON:

```json
"framing": {
  "title": "How Goldman's framing changed",
  "broker": "Goldman Sachs",
  "summary": "Which notes were searched, what changed, and the caveat that absence is not proof.",
  "columns": ["Before the high (…)", "After the drop (…)", "The cut (YYYY-MM-DD)"],
  "rows": [
    {"concern": "MediaTek competition", "cells": [
      {"stance": "absent", "text": "In none of the notes up to …", "sources": []},
      {"stance": "neutral", "text": "First appears YYYY-MM-DD as …", "sources": [{"label": "Goldman Sachs, YYYY-MM-DD", "file_id": "…", "pdf_url": "…"}]},
      {"stance": "concern", "text": "Listed among the items behind the cut.", "sources": [ … ]}]}
  ]}
```

`stance` ∈ `absent` (backed by a zero-hit `trace`, no source), `risk list`
(only in the boilerplate risk list), `positive` (described as a strength),
`neutral` (mentioned, not argued), `concern` (stated reason / risk in the
text). Same number rule as the events: every number in a cell appears in
one of its cited PDFs. Use dates as `YYYY-MM-DD` in cell text (the checker
skips ISO dates). Works for any broker and any period split — e.g. "before
the raise / after the rally" for an upgrade.

### 3c. Check

```bash
/opt/anaconda3/bin/python3 scripts/pt_verify.py check-events reports/pt_accuracy/<Slug>_why_it_moved.json
```

Every PDF bullet must pass; hand-check the Yahoo bullets against
`yf.Ticker(t).upgrades_downgrades`.

### 4. Generate

```bash
/opt/anaconda3/bin/python3 scripts/pt_ticker_report.py <TICKER> --name "<Name>" --slug <Slug> \
  --verified reports/pt_accuracy/<Slug>_verified_pt_calls.json \
  --events reports/pt_accuracy/<Slug>_why_it_moved.json \
  --sector-bench <SYM> --sector-label "<Readable name>" --asof <YYYY-MM-DD>
```

Read the generated markdown top to bottom. The bottom-line headings are
data-driven, but check they say what the numbers say for this stock.

### 5. Verify in the browser (UI-verification rule)

`preview_start("finagent-test")` (port 5002, never 5001), open
`/claude-reports/view/pt_accuracy/<Slug>_PT_vs_Price_<asof>.html`, then:
no console errors; click a diamond (opens PDF) and a numbered event circle
(info box); sort a table by two columns; resize to mobile (no sideways
scroll, info box fits). Screenshot as proof, reset the viewport,
`preview_stop`, `lsof -ti :5002 | xargs kill -9`.

### 6. Commit

Stage only the new/changed report files (`<Slug>_*` md/html/csv/json +
`charts/<Slug>_*`) plus any script changes; never `db/*.db`. Conventional
Commit, e.g. `feat(pt): Tempus AI price targets vs price report`. Push to
`main`.

### Ownership section (automatic)

`pt_ticker_report.py` adds "Who owns it" from Yahoo (13F top 10, top funds,
Form 4 insiders). Never present an institution's average cost — 13F has no
prices; the estimated price of the latest change is labelled as an estimate.
Yahoo shows only the top 10 holders, so hedge funds are usually missing; say
so if asked. Parent/subsidiary duplicates (identical position) are flagged.

## Reply to the user

Lead with the 3–4 findings that differ from other stocks (e.g. AVGO: targets
follow the price, IC ≈ 0; TEM: IC +0.51, Sell ratings exist, only 2 PDF
calls). Name the sector benchmark used, how many PDF-verified calls there
were, and what the PDF layer could not explain.
