# Filing Lens

Filing Lens is a Python study of **point-in-time retrieval-augmented generation (RAG)** for earnings research. It replays 48 quarterly revenue forecasts from 58 SEC disclosures across nine companies. The retrieval test asks whether search finds both the forecast and the result using only filings available on a given date. A separate experiment compares rules with a local Qwen model for tool selection.

[Two-page research brief](output/pdf/filing-lens.pdf) · [Notebook with results](research/replay.ipynb) · [Failure analysis](docs/RESULTS.md) · [Reproduction guide](docs/METHODS.md)

## Did lululemon meet guidance?

The [fiscal Q2 2024 headline](https://www.sec.gov/Archives/edgar/data/1397187/000139718724000033/lulu-20240728xex991.htm) rounded revenue to $2.4 billion, the low end of [management’s forecast](https://www.sec.gov/Archives/edgar/data/1397187/000139718724000023/lulu-20240428xex991.htm). The income statement lists 2,371,078 in thousands of dollars. That puts sales **$28.922 million below guidance**.

![Reported revenue of $2,371.078 million was below the $2,400 to $2,420 million guidance range and 1.62% below its midpoint.](docs/revenue-miss.png)

**A correct answer can hide a retrieval failure.** In [case 7](benchmarks/stress.csv#L8), the [top five results](results/stress-filings.jsonl#L84) from the field search contained the sales row but missed the original outlook. In a [separate run](results/stress-local-filings.jsonl#L7), Qwen chose the comparison tool. The tool fetched both passages by ID and calculated the signed surprise of −$38.922 million.

## What the experiments showed

| Question | Finding |
|---|---|
| [How useful was guidance?](docs/RESULTS.md#forecast-evaluation) | The midpoint beat a forecast of unchanged sales from the previous quarter in **40 of 48** cases. Mean absolute percentage error was **2.45% vs. 10.05%**. |
| [Did search need the whole question?](docs/RESULTS.md#does-the-field-name-explain-the-result) | On Salesforce, searching for just *revenue* or *operating income* recovered every required passage in **18 of 32** cases. Full questions recovered them in **15**. |
| [Did a local language model help?](docs/RESULTS.md#does-routing-need-a-model) | Rules answered **177 of 177** answerable requests. Qwen3 1.7B answered **162** and declined the other **15**. Both withheld all six answers requested before disclosure. |

The [parser](src/filing_lens/intent.py) already admitted exactly one correct tool for every answerable question in this benchmark. The 177 requests reduce to 86 distinct combinations of normalized wording and tool. That left Qwen no room to improve coverage. Direct lookup supplied missing passages for 153 rules-based answers and 139 model-assisted answers. These scores describe a narrow set of familiar requests over curated facts.

## Replay the miss locally

From the repository root, use Python 3.12 and [uv](https://docs.astral.sh/uv/). Once installed, the demo runs offline with the included annotations and saved results. It needs no API keys or model weights.

```bash
uv sync --frozen --extra demo
uv run --no-sync streamlit run app.py
```

**Research note** opens on **lululemon results**. Select **Before the miss** to see why the comparison was unavailable on August 29, then return to **lululemon results** for August 30. Each filing enters the replay at the first UTC midnight after SEC acceptance. An investor may have seen it earlier.

To reproduce the shortfall from the command line, run the same calculation on either side of that cutoff.

```bash
uv run --no-sync filing-lens demo --issuer LULU --period 2024Q2 --as-of 2024-08-29 --operation distance
uv run --no-sync filing-lens demo --issuer LULU --period 2024Q2 --as-of 2024-08-30 --operation distance
```

The first command withholds the result. The second reports the shortfall. Omit `--operation distance` to measure signed surprise against the midpoint. The [calculation guide](docs/METHODS.md#quarterly-calculations) also shows how to use `ask` with a limited English grammar and how to specify either endpoint.

## What counts as retrieval success?

A search succeeds when the top five hits include **every designated passage**. A comparison needs both the original forecast and the reported result. Direct lookups earn no credit. The [evaluation plan](benchmarks/PROTOCOL.md) separates development from the final issuer check.

![Top-five coverage by method and sample. Question and field search found all required passages in 60 of 69 development cases, 12 of 12 for Texas Instruments, 51 of 64 for Amazon and lululemon and 15 of 32 for Salesforce.](docs/retrieval.png)

Even a correct passage can omit the units. Across Amazon, lululemon and Salesforce, all 56 successful field searches that needed a statement row missed its separate unit caption. The [live pipeline](src/filing_lens/tables.py) now attaches nearby titles and units after ranking. The [original scores](docs/RESULTS.md#can-a-correct-row-still-be-unusable) stay fixed.

## How robust was the forecast result?

- **Stronger baseline.** An [expanded historical sample](docs/RESULTS.md#how-much-does-the-historical-coverage-matter) supports a growth-adjusted seasonal forecast for 23 quarters across eight issuers. The midpoint was closer 14 times. Its mean absolute percentage error was 1.87% versus 2.45%.
- **Choice of reference.** Only five results fell below the midpoint. A [post hoc check](docs/RESULTS.md#where-in-the-range-did-sales-land) found the upper endpoint closer in 38 of 48 quarters, with 1.34% error. The midpoint still defines signed surprise. The sample contains repeated issuers selected retrospectively and supports no inference about stock returns.

## Inspect the evidence

- [Source verification](src/filing_lens/ingest.py) checks exhibit hashes and 164 labeled cells or text spans. In the [saved SEC statement audit](docs/RESULTS.md#checks-against-structured-statements), 72 of 73 US values matched exactly. One derived fourth quarter differed by $1 million within rounding tolerance.
- [Retrieval](src/filing_lens/retrieve.py) compares BM25, MiniLM, rank fusion, cross-encoder reranking and financial rules under issuer and date filters.
- The [request contract](src/filing_lens/contract.py) fixes which facts each calculation needs. [Adversarial tests](tests/test_language.py) vary disclosure dates, operand order, source precision and geography. [Review cases](docs/RESULTS.md#which-failures-did-the-original-probes-miss) are scored separately from the original benchmark.

[Offline CI](.github/workflows/checks.yml) rebuilds the reference sets from annotations, rescores 2,124 saved rankings and checks dates and arithmetic in the statement export. It also runs search on excerpts and synthetic HTML. [Reproducing the full rankings](docs/METHODS.md#repeat-the-full-study) requires the original exhibits and model weights. Refreshing the statement audit requires a separate SEC download.
