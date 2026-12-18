# Reproduction guide

## Offline demo and checks

Use the checkout root, Python 3.12 and [uv](https://docs.astral.sh/uv/). The lockfile pins the project dependencies. The demo and notebook work without a private data subscription, SEC contact or model download after installation.

```bash
uv sync --frozen --extra demo --extra research
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pytest -q -rs
uv run --no-sync filing-lens demo --tool update --as-of 2025-02-15
uv run --no-sync filing-lens ask --issuer LULU --period 2024Q2 --as-of 2024-08-30 "How far was revenue from the guidance midpoint?"
uv run --no-sync filing-lens graph --issuer TSM --period 2025Q1 --as-of 2025-02-15
uv run --no-sync filing-lens evaluate --suite typed
uv run --no-sync filing-lens reconcile
uv run --no-sync streamlit run app.py
```

[Offline CI](../.github/workflows/checks.yml) runs BM25 on annotated excerpts and exercises HTML parsing, field search and unit captions on a synthetic pair of releases. It also [rebuilds the required passage IDs](../tests/test_review.py) from dated facts and [locations](../data/locations.csv) for 177 questions, then checks all 12 saved rankings per question for issuer, date and coverage. Tests that need the original exhibits report a skip. Regenerating the full rankings and running Qwen require the downloads below.

Open [the notebook](../research/replay.ipynb) with `uv run --no-sync jupyter lab research/replay.ipynb`. It reads the saved rankings, checks dates and reference sets, recomputes forecast errors, compares the two routers and rebuilds the [retrieval chart](retrieval.png).

The default `ask` command uses only rules. The `--period` flag accepts both `2024Q2` and the displayed `FY2024Q2`. In the question itself, try an explicit quarter such as “Q4 FY26” or leave the quarter entirely to the command flags. A year without a quarter, a relative quarter, a change in margin or a regional sales request is outside the supported numeric tools. Use `demo --tool` to select a calculation directly. The Streamlit model comparison reads saved runs and lets you replay an answerable question that Qwen declined.

### Quarterly calculations

```bash
uv run --no-sync filing-lens ask --issuer LULU --period 2024Q2 --as-of 2024-06-06 "What was the midpoint of the revenue forecast?"
uv run --no-sync filing-lens ask --issuer LULU --period 2024Q2 --as-of 2024-06-06 "How wide was the revenue guidance range?"
uv run --no-sync filing-lens ask --issuer LULU --period 2024Q2 --as-of 2024-08-30 "What is the guidance midpoint minus actual revenue?"
uv run --no-sync filing-lens ask --issuer LULU --period 2024Q2 --as-of 2024-08-30 "How far was revenue below the guidance range?"
uv run --no-sync filing-lens demo --issuer LULU --period 2024Q2 --as-of 2024-08-30 --tool compare --operation position
uv run --no-sync filing-lens demo --issuer LULU --period 2024Q2 --as-of 2024-08-30 --tool compare --operation from_high
```

The first three answers in USD millions are 2,410, 20 and +38.922. The fourth returns the shortfall of 28.922. The fifth places reported revenue of 2,371.078 below the range. The last measures the gap to the upper bound of 2,420. It returns 48.922, the same as “How far was revenue below the top end of guidance?”

The [parser](../src/filing_lens/intent.py) accepts a limited set of English constructions for levels, forecasts, comparisons, an outlook revision and product commentary. Each pattern must match the complete normalized question. The system declines when no interpretation fits or when interpretations disagree. A [financial request](../src/filing_lens/contract.py) binds the result to the caller’s issuer, fiscal quarter and cutoff. There is no fallback to keyword search for an unrecognized calculation.

A contiguous label such as “Q4 FY26” must agree with the selected quarter. “Sales outlook for Q2 FY2024” names the forecast period. “Sales outlook in the release for Q2 FY2024” also names a source period. The interface has no separate source date, so it conservatively declines requests combining a dated quarter with an explicit release, filing, report or statement. A separate year or conflicting quarter also triggers a decline. The earthquake update covers the outlook only. Actuals for a subperiod after an event are unsupported.

| Requested quantity | Inputs at the cutoff | Calculation |
|---|---|---|
| Forecast, endpoint, width or midpoint | Original range [L, H] | Endpoints, H − L or (L + H) / 2 |
| Revenue surprise | Range and reported sales A | A − midpoint, with percentage relative to midpoint |
| Midpoint minus actual | Both | Midpoint − A, with the same denominator |
| Distance from the range | Both | max(L − A, 0, A − H), zero at either endpoint and throughout the interval |
| Distance from a named endpoint | Both | Absolute difference from that endpoint, with direction shown separately |
| Position | Both | A and its relation to the closed interval, below, within or above |

**Direction matters.** “Below” and “miss” ask for a positive shortfall. “Above”, “beat” and “exceed” ask for a positive excess. For a range, the comparison uses the lower bound for a shortfall and the upper bound for an excess. For a named endpoint or midpoint, it uses that point. The desk checks the premise after both filings are available. A false direction or an exact tie yields no number. “How far outside” also requires a result strictly outside the interval.

For lululemon, “How far above actual revenue was the guidance midpoint?” and “By how much did revenue miss the midpoint?” both give $38.922 million. “Actual revenue minus guidance midpoint” gives −$38.922 million. “Subtract X from Y” always computes Y less X. A question about being “in line with” guidance uses the closed interval.

“What was the difference between actual revenue and guidance?” declines because it lacks a reference point. Specify the midpoint, an endpoint or the distance from the range. For the explicit comparison tool, use `--operation distance`, `from_low`, `from_high`, `position` or `midpoint_minus_actual`. Its default remains signed surprise.

Requests for actuals from another release, arithmetic across business units or ambiguous combinations are outside the supported operations. Select the earlier fiscal quarter explicitly for its results. The prior release can still supply the original outlook for the selected quarter. A model proposal cannot change the locked quarter, supply an operand or override the operation.

### Rebuild the two-page brief

The [brief](../output/pdf/filing-lens.pdf) uses the saved results. Its opening figure takes the revenue and guidance bounds from the lululemon FY2024Q2 row in the [event replay](../results/timeline.jsonl). The commentary describes this snapshot.

```bash
uv run --no-sync --with reportlab==4.4.10 python research/brief.py
```

To refresh the [README figure](revenue-miss.png) as well, export the chart from page one with Poppler. Only this optional export needs `pdftoppm`.

```bash
pdftoppm -f 1 -singlefile -png -r 216 -x 129 -y 504 -W 1528 -H 486 output/pdf/filing-lens.pdf docs/revenue-miss
```

## Repeat the full study

Set `SEC_CONTACT` locally to a name and contact email using [.env.example](../.env.example). The only network commands using this value are `fetch` and `reconcile --refresh`. Both send requests sequentially to the [SEC](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data), without following redirects. Local exhibits and weights stay outside Git. The model downloader uses pinned Hugging Face revisions and SHA-256 digests in [models.py](../src/filing_lens/models.py).

```bash
uv run --no-sync filing-lens fetch
uv run --no-sync filing-lens audit
uv run --no-sync filing-lens reconcile --refresh
uv run --no-sync filing-lens models encoder reranker
uv run --no-sync filing-lens evaluate --full --neural
uv run --no-sync filing-lens evaluate --full --neural --transfer
uv run --no-sync filing-lens evaluate --full --neural --sample stress
uv run --no-sync filing-lens evaluate --full --neural --sample final
uv run --no-sync filing-lens evaluate --neural
uv run --no-sync filing-lens evaluate --suite paired
uv run --no-sync filing-lens evaluate --suite duplicates
uv run --no-sync filing-lens evaluate --suite timeline
uv run --no-sync filing-lens evaluate --suite controls
uv run --no-sync filing-lens evaluate --full --suite typed
uv run --no-sync filing-lens evaluate --full --suite typed --sample stress
uv run --no-sync filing-lens evaluate --full --suite typed --sample final
uv run --no-sync pytest -q
```

The audit expects 58 exhibits, 3,496 passages and 164 labeled facts. If SEC bytes differ, inspect the exhibit before changing hashes or evidence. The refresh command writes a new statement check to `.cache/statement_checks.csv` and compares submission timestamps with the manifest. The SEC's recent submission history is finite. An older accession may eventually require an archived submissions file.

Each evaluation writes to `.cache/results/` by default. Use `--out` to select another directory. Compare the results with the files in [results](../results/). Omitting `--neural` skips ONNX inference. Omitting `--full` selects annotated excerpts for retrieval, typed tools and local routing. The other suites always use the full exhibits. The duplicate diagnostic reads the final ranking file from the output directory when present, otherwise it uses the repository copy.

### Reproduce the follow-up controls

After fetching the 58 exhibits, `uv run --no-sync filing-lens evaluate --suite controls` needs no model weights. It produces summary JSON and per-case JSONL files.

- `field-controls` reruns the stress and final field rankings and requires exact agreement with the saved five-hit lists. It searches again with the field name alone and, separately, with table captions added to the index. It scores substitutions among the three revenue tasks within the same issuer, period and cutoff.
- `rules-filings`, `stress-rules-filings` and `final-rules-filings` repeat all 183 requests without the model. The same `ask()` function receives the question, issuer, quarter and date. Only the scorer reads the reference tool and answer.
- `rules-adversarial`, `rules-scope` and `rules-review` run the original probes, the scope regressions and [14 cases from review](../benchmarks/review.csv). The last suite checks exact numeric values, abstentions or a required phrase and passage ID. It was assembled after failure analysis and stays separate from the original benchmark. The optional model commands below repeat these suites with Qwen.

All these comparisons are exploratory. The [design digest](../benchmarks/protocol.sha256) and [input digest](../benchmarks/inputs.sha256) still identify the original study. The extra probes and baseline cells have their own entries in the [manifest](../data/manifest.json).

## Local language model

The optional model runs on Apple Silicon. For an example search without a language model, use the first command after fetching the exhibits.

```bash
uv run --no-sync filing-lens search --full --method field --issuer CRM --period 2025Q2 --as-of 2024-08-29 "How far were sales from the guidance midpoint?"
uv sync --frozen --extra demo --extra research --extra apple
uv run --no-sync filing-lens models qwen
uv run --no-sync filing-lens ask --router qwen --full --issuer AMD --period 2025Q2 --as-of 2025-08-10 "What was the non-GAAP gross margin?"
uv run --no-sync filing-lens ask --router qwen --full --issuer NVDA --period 2026Q3 --as-of 2025-09-01 "What did NVIDIA assume about shipments of H20 products to China in the outlook?"
uv run --no-sync filing-lens evaluate --full --suite local
uv run --no-sync filing-lens evaluate --full --suite local --sample stress
uv run --no-sync filing-lens evaluate --full --suite local --sample final
uv run --no-sync filing-lens evaluate --suite adversarial
uv run --no-sync filing-lens evaluate --suite scope
uv run --no-sync filing-lens evaluate --suite review
```

The [agent](../src/filing_lens/agent.py) runs a pinned [4-bit Qwen3 1.7B](https://huggingface.co/mlx-community/Qwen3-1.7B-4bit) locally through MLX. It makes no hosted LLM API calls. For numeric requests the model proposes a tool name. The parser determines the only admissible tool and operation, so a disagreement can only remove an answer. Issuer, quarter and cutoff come from the request. Unsupported bases, units and segments can cause a decline, as can unfamiliar phrasing. The AMD request should decline because this sample only labels its GAAP gross margin.

### How a quotation is selected

Quotations reproduce prose at the precision and scale used in the exhibit. Requests to quote a statement cell, an exact figure or a converted unit decline. For AMD FY2025Q2 on August 6, 2025, “Quote the reported revenue” can return “$7.7 billion”. “What was the precise revenue?” returns $7,685 million from a results table. The labeled table is a summary, so a request specifically for the income statement declines.

For revenue and operating income, “precise” and “exact” require a table cell and mean the precision printed there. A statement request also requires a heading identifying an income statement or statement of operations or earnings. The full path checks [table headings](../src/filing_lens/tables.py) in the exhibit. The offline demo joins the [saved headings](../data/statement_sources.csv) to the [cell locations](../data/locations.csv). The [full-text test](../tests/test_language.py) reconstructs those labels and compares both paths. Other tables in an exhibit may contain a suitable figure outside the labeled evidence.

With exhibits installed, try `uv run --no-sync filing-lens ask --full --issuer LULU --period 2024Q2 --as-of 2024-06-06 "Quote the net revenue guidance for Q2 FY2024?"`. The quarterly range is $2.400–2.420 billion. The same filing also contains annual guidance.

1. Use the same financial request as a numeric lookup. Search eligible exhibits using the metric, quarter and disclosure type. Neither amounts nor designated passage IDs enter the query. An explicit request for product commentary has its own text search. A failed financial lookup cannot switch to that path.
2. Check [local period cues](../src/filing_lens/periods.py). A figure needs a matching sentence, heading or prior sentence in the same paragraph. A results headline can also head the bullet list immediately below it. A new prose paragraph resets inherited sentence context. A growth comparison cannot supply the period of the preceding amount. Exclude annual figures, conflicting periods, tables and cards.
3. [Check each sentence](../src/filing_lens/quotes.py) against the dated fact in the same exhibit. Check the subject, accounting basis, amount and scale. Guidance requires the complete printed range or tolerance. An actual may differ by up to half a unit of the displayed precision. The command line shows the selected sentence’s passage and the corroborating fact separately. This verification gives no credit in the retrieval benchmark.
4. The rules return the first eligible sentence. Qwen can select a numbered sentence or decline. The quotation uses whitespace-normalized source text. The same `ask()` path runs during evaluation. A quotation never counts as an abstention.

Product sales and shipment quotations need an explicit destination. The [eligibility check](../src/filing_lens/quotes.py) requires the product and activity to be linked directly to that destination before either selector sees the sentence. In NVIDIA’s fiscal Q2 2026 release, “H20 sales to China-based customers” qualifies for “H20 sales to China”. Sales “to a customer outside of China” do not. This matches the stated customer location and cannot establish the physical delivery address. A single regional extract cannot establish total product sales. Two separate constructions cover a projected product revenue loss and headwinds affecting Data Center shipments.

These checks can reject relevant paraphrases or miss a change of subject in prose. Matching a recorded number and quarter cannot prove that a sentence answers every qualifier. Saved runs include the returned decimal strings and exact selected text. [Offline tests](../tests/test_audit.py) rescore them against the labels without loading model weights.

## Data lineage and time

The [source list](../data/filings.json) identifies SEC filings by CIK, accession, form, acceptance timestamp, reported fiscal quarter and URL. Each filing becomes eligible at the first UTC midnight after acceptance. A forecast's target period never determines its availability. [Dissemination can lag acceptance](https://www.sec.gov/about/webmaster-frequently-asked-questions). No completeness claim covers amendments, earlier press wires or what a pretrained model knew.

The [snapshot](../data/manifest.json) pins the inputs. The [parser](../src/filing_lens/ingest.py) recognizes section transitions such as the move from outlook to highlights. It expands spans into a logical table grid, preserves blanks in columns with data elsewhere, joins adjacent currency and percentage cells and infers date headers even when tables use only td elements. The passage target is 720 characters. Intact rows and repeated headers can exceed it. The parser is heuristic and some multi-level relationships may be lost.

[Evidence](../data/evidence.csv) records the issuer's fiscal period, metric, scale and anchor. [Locations](../data/locations.csv) use zero-based table / source row / grid column for cells and start-inclusive, end-exclusive offsets in the normalized body for prose. The full audit requires exact equality at the designated location. A prior-year value elsewhere on the same line cannot pass by substring alone. The labels and questions were assembled with AI assistance. No independent human annotator adjudicated the complete set.

The [caption pass](../src/filing_lens/tables.py) looks immediately above each table for a short title and scale. It attaches the source wording to the heading of each continuation in that table, preserving body offsets and IDs. The default index still uses the original text. Returned captions count toward the context budget. The separate indexing control tests how including this extra text during ranking affects the field method. Caption detection is heuristic. The audit of scale coverage is restricted to the two newer samples.

The [SEC statement audit](../src/filing_lens/validation.py) is retrospective. It uses [company concepts and submissions](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) for verification only. These later filings never enter the historical search or answer graph. It selects the original 10-Q or 10-K by duration, end date, filing window and fiscal period type, without using the expected amount. It subtracts nine months from annual data for Q4 and requires matching fiscal starts. Direct quarter values must agree exactly. Three independently rounded amounts can differ by at most 1.5 reporting units in the subtraction. Any nonzero difference is reported. TSMC's converted USD amounts are outside this US GAAP check.

The [evidence graph](../src/filing_lens/desk.py) has a snapshot date. An earlier request filters each required fact to its own cutoff before checking uniqueness. This prevents a later result or amendment from affecting the earlier answer. A request beyond the snapshot requires a fresh graph.

## Search design

The [protocol](../benchmarks/PROTOCOL.md) and ranking digest were recorded before downloading the Salesforce sample. The issuer layouts were then inspected to annotate the cells and normalize units. The references and parser were pinned before ranking. This is an internal issuer check, with no independent timestamp or third-party holdout. The Amazon and lululemon layouts were available during development. Texas Instruments is now a known diagnostic set.

| Sample | Filings | Passages | Answerable questions |
|---|---:|---:|---:|
| [Development](../benchmarks/questions.csv) | 26 | 1,362 | 69 |
| Texas Instruments in the original file | 5 | 180 | 12 |
| [Amazon and lululemon](../benchmarks/stress.csv) | 18 | 1,128 | 64 |
| [Salesforce](../benchmarks/final.csv) | 9 | 826 | 32 |

Six original questions require abstention and have no retrieval target. The original comparison questions use March 1, 2026 as their cutoff. The new samples use the first eligible results day. The [timeline](../src/filing_lens/timeline.py) separately replays **every** comparison immediately before and after eligibility.

The [ranker](../src/filing_lens/retrieve.py) filters by issuer and availability before computing lexical statistics or ranking vectors. Each passage is encoded independently. Fiscal searches additionally restrict candidates to the current and preceding reported quarters and event releases. None receives answer IDs.

| Method | Rule |
|---|---|
| BM25 | Lowercase alphanumeric terms, distinct query terms, k1 = 1.5, b = 0.75 |
| Dense | [MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2), masked mean pooling, cosine, 256-token limit |
| Hybrid | Reciprocal rank fusion with offset 60 over up to 40 candidates per list |
| Cross-encoder | [MS MARCO MiniLM](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2) over 12 fused candidates, 512-token limit |
| Fiscal BM25 and fiscal cross-encoder | Recompute the corresponding method on the fiscal candidate set |
| Rows | Add financial metric names, row starts, forecast bands and time cues to normalized fiscal BM25. Unknown metrics can default to revenue. |
| Fixed pair | Search for “revenue forecast outlook guidance” and “reported revenue quarterly results” with the row rules. Keep prior outlooks and current results from the respective lists. |
| Question and field | Use the requested field, row structure, table membership and two searches based on the question. Fall back to fiscal BM25 if no field is recognized. |

The fixed-pair and field methods take one forecast, then current results, then any remaining forecasts up to five. Sensitivity runs vary the initial forecast slots. The original paired follow-up alternates the lists. The within-quarter swap control scores the same method with each of the other three question wordings. Paired bootstrap intervals group by issuer and fiscal quarter with 5,000 draws and seed 731. These descriptive intervals omit dependence between overlapping releases. Neural rankings can vary slightly with hardware or runtime.

## Calculation and provenance

The [desk](../src/filing_lens/desk.py) resolves dated graph edges for labeled facts. Missing or ambiguous required nodes cause abstention. It supplies whole context if the eligible issuer material fits 24,000 characters. Otherwise it searches and fetches any missing labeled passages directly, recording the IDs. If the required evidence exceeds the budget the tool declines.

All monetary comparisons use USD millions and Decimal arithmetic. Percentages use percentage points. Forecasts may be intervals or a midpoint with an absolute or percentage tolerance. Actual less the original midpoint is a signed difference. The displayed percentage divides that difference by the midpoint. Mean absolute percentage error divides absolute forecast error by actual revenue. Neither statistic incorporates stock prices or market expectations.

The [forecast replay](../src/filing_lens/timeline.py) verifies [three additional baseline cells](../data/baselines.csv) against the same hash-checked exhibits, fiscal labels, captions and exact grid coordinates. These three observations enter the forecast history only. Each baseline is resolved at the original guidance cutoff. The per-event rows retain source keys for lags one, four and five. Seasonal comparisons require a labeled observation for that fiscal quarter one year earlier.

The [post hoc diagnostics](../results/timeline.json) compare each endpoint and the midpoint on identical quarters. A win requires strictly smaller absolute error. Ties are recorded separately. The growth-adjusted seasonal forecast is `sales[t−4] × sales[t−1] / sales[t−5]`. All three sales observations must be available at issuance. Missing history excludes the pair from that comparison alone. Recompute midpoint error on each matched subset.

The same `evaluate --suite timeline` command also writes [expanded rows](../results/expanded.jsonl) and a [summary](../results/expanded.json). This separate follow-up fills gaps using [11 comparative cells](../data/comparatives.csv) from eight releases. The [reader](../src/filing_lens/history.py) checks the grid coordinates, row, column heading, duration group where applicable and scale. The annotated fiscal period identifies the quarter measured. The source exhibit determines when the value enters the history. Amazon’s fiscal Q4 2023 release supplies four earlier quarters from one passage, `0001018724-24-000006:p92`. The [four cells](../data/comparatives.csv#L9-L12) occupy columns 6, 9, 12 and 15 of row 18 in table 5. No value is backdated or added to the desk’s answer facts.
