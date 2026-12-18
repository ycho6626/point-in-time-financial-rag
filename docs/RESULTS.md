# Results and failure analysis

A dated comparison can be arithmetically correct even when the search fails. The study records retrieval, calculation with known facts and question routing separately. The [executed notebook](../research/replay.ipynb) recomputes the main tables from individual trials.

## A search can do well without reading the question

The primary metric is **designated-passage coverage**. One point requires all reference IDs in the top five. A comparison needs both the original guidance and the later statement. No issuer or date violations appeared in the recorded rankings. A correct ID can still lack the unit or period needed to interpret a number.

| Method | Development / 69 | Texas Instruments / 12 | Amazon + lululemon / 64 | Salesforce / 32 |
|---|---:|---:|---:|---:|
| BM25 | 17 | 3 | 1 | 0 |
| Dense | 9 | 0 | 5 | 3 |
| Rank fusion | 16 | 3 | 7 | 2 |
| Cross-encoder | 19 | 2 | 8 | 3 |
| Fiscal BM25 | 18 | 4 | 6 | 0 |
| Fiscal cross-encoder | 27 | 6 | 12 | 5 |
| Fiscal row rules | 58 | 9 | 23 | 7 |
| Fixed pair, 1 outlook slot | 54 | 12 | 18 | 1 |
| Fixed pair, 2 outlook slots | 47 | 10 | 30 | 8 |
| Fixed pair, 3 outlook slots | 47 | 4 | 32 | 8 |
| Fixed pair, 4 outlook slots | 38 | 4 | 37 | 8 |
| Question and field, 1 outlook slot | 60 | 12 | 51 | 15 |

[Development](../results/filings.jsonl) · [Texas Instruments](../results/transfer-filings.jsonl) · [Amazon and lululemon](../results/stress-filings.jsonl) · [Salesforce](../results/final-filings.jsonl)

The first four methods only know the issuer and cutoff in addition to the text. The others use fiscal metadata. On the development sample the cross-encoder rose from 19 to 27 when given the same fiscal filter as the rules. For the unfiltered cross-encoder versus BM25, the descriptive paired bootstrap difference is +2.9 percentage points with a [95% interval](../results/filings.json) from −2.7 to +8.8 points. The samples share documents, and the rules benefited from error inspection.

The two fixed phrases ignore the question and tool. Their coverage on Texas Instruments falls from 12/12 to 4/12 as more slots go to forecasts. On the next two companies the direction reverses. No single split looks portable. The primary paired comparison uses one outlook slot everywhere, as specified in the [evaluation plan](../benchmarks/PROTOCOL.md).

The [original comparison diagnostic](../results/paired.jsonl) uses only the 24 semiconductor comparisons. The single row search and the alternating fixed pair each recover both designated passages 11 times. Accepting matching numeric strings elsewhere in each filing raises those counts to 18 and 19. A wrong year or segment can also match a string.

## Equal-cost control

The new samples ask four different questions at one cutoff per fiscal quarter. Each trial substitutes the ranking for each of the other three questions in that block. The company, cutoff, period, method, corpus, budget and original target stay fixed.

| Sample and method | Original wording | Swapped wording |
|---|---:|---:|
| Amazon + lululemon, fixed pair | 18/64 (28.1%) | 54/192 (28.1%) |
| Amazon + lululemon, question and field | 51/64 (79.7%) | 127/192 (66.1%) |
| Salesforce, fixed pair | 1/32 (3.1%) | 3/96 (3.1%) |
| Salesforce, question and field | 15/32 (46.9%) | 25/96 (26.0%) |

The four-way swap can change the requested field as well as the wording. A shared passage can earn credit even for the wrong question. The swaps reuse queries and are dependent.

### Does the field name explain the result?

In a [post hoc control](../results/field-controls.jsonl), the query becomes just *operating income* for references to operating income, operating profit or income from operations, and *revenue* otherwise. This uses the same field ranker, corpus, issuer, date, fiscal quarter and five slots. A separate control restricts the original swaps to guidance, reported revenue and midpoint comparisons. There are two alternate rankings per revenue target.

| Sample | Full question | Field name only | Revenue questions | Swaps within revenue |
|---|---:|---:|---:|---:|
| Amazon + lululemon | 51/64 | 50/64 | 37/48 (77.1%) | 77/96 (80.2%) |
| Salesforce | 15/32 | 18/32 | 7/24 (29.2%) | 17/48 (35.4%) |

The original advantage disappears within revenue. Identifying the financial field explains much of the result. The experiment offers little evidence that the ranker understands which revenue task the analyst intended. The smaller queries use a vocabulary tailored to these two samples.

### Can a correct row still be unusable?

For lululemon FY2024 Q2, passage `p21` carries the cell $2,371,078. The [statement](https://www.sec.gov/Archives/edgar/data/1397187/000139718724000033/lulu-20240728xex991.htm) specifies thousands in `p20`. In [case 7](../results/stress-filings.jsonl) the field search found the row and missed the original outlook. Only the fixed pairs with two, three or four outlook slots found both designated passages. The [model-assisted calculation](../results/stress-local-filings.jsonl) fetched both IDs directly and used the labeled scale.

Across the two newer samples, the separate caption was absent from every successful field search that needed a statement row. The [caption check](../results/field-controls.json) tracks the caption ID for each row. The live context now carries that title and scale after ranking. A second, exploratory run indexed captions before ranking to measure the difference.

| Sample | Separate caption in frozen hits | Attached scale in live context | Coverage with captions indexed | Frozen coverage |
|---|---:|---:|---:|---:|
| Amazon + lululemon | 0/41 | 41/41 | 51/64 | 51/64 |
| Salesforce | 0/15 | 15/15 | 16/32 | 15/32 |

The first two columns condition on a successful frozen search needing a statement. The last two use every question. Attaching a unit makes the row more legible. It does not validate the choice of column, period or accounting basis.

## Why Salesforce comparisons failed

The field method found the designated operating income passage in 8/8 quarters and reported revenue in 7/8. It found the designated forecast table in 0/8 guidance questions and completed 0/8 comparisons. It often spent the only outlook slot on a headline.

For example, [Salesforce's Q1 FY2025 release](https://www.sec.gov/Archives/edgar/data/1108524/000110852424000007/crm-q1fy25xexhibit991.htm) repeats its Q2 revenue forecast of $9.20–9.25 billion in the highlights and a table. The highlights qualify under a second rule requiring an explicit quarter, fiscal year, revenue guidance and both amounts in one line of the same exhibit.

The [post hoc check](../results/duplicates.jsonl) gives the field method 5/8 comparisons and 25/32 questions overall. It changes no search results. Three comparisons still miss at least one reference. This check was designed after inspection and applies to Salesforce alone. The primary result remains 15/32.

## Forecast evaluation

The [48-quarter replay](../results/timeline.jsonl) verifies a unique forecast at issue, a withheld comparison the day before result eligibility and the correct difference on the first eligible day. All 48 pairs passed. The median time between eligible releases was 91 days.

- All 24 original semiconductor results exceeded the midpoint. The added issuers supplied five negative cases. In the combined sample 29 outcomes were above the interval, 17 inside and two below. Management ranges have no assumed statistical coverage level.
- At the guidance date the system also records the previous quarter's sales and sales one fiscal year earlier when available. Compare forecasts only on common observations. Average the absolute errors divided by realized sales with equal weight per observation.
- On 48 matched quarters the midpoint was closer 40 times, with mean absolute percentage error of 2.45% versus 10.05% for repeating the latest quarter. On 21 matched seasonal observations it was closer 20 times, at 1.97% versus 11.09%. See the [issuer breakdown](../results/timeline.json).
- These are descriptive comparisons against simple baselines. Growth and seasonality can disadvantage persistence. Results involve a retrospective sample of nine companies, short histories and repeated issuers. No analyst consensus, executable price or trading cost appears in this experiment.

The initial labels omitted three previous-quarter sales cells already present at the cutoff. The [supplement](../data/baselines.csv) adds [lululemon FY2023 Q4](https://www.sec.gov/Archives/edgar/data/1397187/000139718724000009/lulu-20240128xex991.htm), [Amazon FY2023 Q4](https://www.sec.gov/Archives/edgar/data/1018724/000101872424000006/amzn-20231231xex991.htm) and [Salesforce FY2024 Q4](https://www.sec.gov/Archives/edgar/data/1108524/000110852424000002/crm-q4fy24xexhibit991.htm) solely for these forecasts. Coverage rose from 45 to 48 previous-quarter pairs and from 18 to 21 seasonal pairs. The seasonal comparison uses labeled quarters, with no claim of exhaustive historical coverage. Neither the frozen ranking inputs nor the separate XBRL audit changed.

### Where in the range did sales land?

The concentration of results above the midpoint motivated a **post hoc** comparison of three point forecasts already available when management issued guidance. The original signed surprise remains actual revenue less midpoint.

| Issuer group | Quarters | Lower end MAPE | Midpoint MAPE | Upper end MAPE | Upper end closer than midpoint |
|---|---:|---:|---:|---:|---:|
| All issuers | 48 | 4.39% | 2.45% | 1.34% | 38/48 |
| Six semiconductor issuers | 24 | 6.55% | 3.44% | 1.75% | 20/24 |
| Amazon, lululemon and Salesforce | 24 | 2.22% | 1.46% | 0.93% | 18/24 |

The upper endpoint reduced mean absolute percentage error (MAPE) for seven of nine issuers. The [issuer results](../results/timeline.json) show exceptions at Salesforce and Qualcomm. Sales need only clear the halfway point between the midpoint and the upper bound for the latter to be closer. This explains why 38 wins can coexist with just 29 results above the range.

The asymmetry is consistent with conservative guidance in this sample. Issuer selection, common shocks and repeated observations limit that interpretation. The endpoint was chosen after inspecting outcomes. A prospective test would fix the forecast rule and issuer universe before observing new releases.

### How much does the historical coverage matter?

Growth can make last year’s sales a weak forecast. Multiply them by the most recent observable year-over-year sales ratio. The original ledger had all three inputs labeled for 12 forecasts, four each for Amazon, lululemon and Salesforce. Those labels missed historical sales in comparative columns of releases already available at issuance. The [expanded check](../results/expanded.json) adds 11 such cells and covers eight issuers for the adjusted forecast.

| Historical inputs | Alternative | Matched quarters | Midpoint MAPE | Alternative MAPE | Midpoint closer |
|---|---|---:|---:|---:|---:|
| Original labels | Same quarter last year | 21 | 1.97% | 11.09% | 20 |
| Expanded | Same quarter last year | 24 | 1.91% | 10.96% | 23 |
| Original labels | Growth-adjusted seasonal | 12 | 1.58% | 2.06% | 7 |
| Expanded | Growth-adjusted seasonal | 23 | 1.87% | 2.45% | 14 |

The midpoint still had lower average error, but its advantage was much smaller against the growth-adjusted forecast. The matched samples differ, so growth alone cannot explain the difference. Amazon accounts for eight of the 23 adjusted forecasts. Five issuers contribute one each. [Leaving out one issuer at a time](../tests/test_audit.py) gives a midpoint advantage of 0.40 to 1.16 percentage points of MAPE. This range describes sensitivity to issuer composition. It carries no confidence level.

These post hoc checks establish a lower bound on coverage. Repeated issuers, changes in business mix and occasional 53-week fiscal years complicate comparisons. [Inspect every forecast and source](../results/expanded.jsonl).

## Checks against structured statements

The [saved audit](../data/statement_checks.csv) compares 49 revenue cells and 24 operating income cells against separate SEC 10-Q and 10-K filings. It excludes TSMC's US dollar conversion. Of 73 values, 72 agree exactly.

The offline `reconcile` command checks the arithmetic against this export. [Offline tests](../tests/test_review.py) also check reporting periods and filing dates. For 17 of 21 derived fourth-quarter values the sample includes a third-quarter statement, and its accession and period end match the nine-month source. The other four lack that cross-check. To repeat the selection of SEC facts from source data, [configure a contact and run `reconcile --refresh`](METHODS.md#repeat-the-full-study).

For [Qualcomm fiscal Q4 2025](https://www.sec.gov/Archives/edgar/data/804328/000080432825000084/qcom092825erex991.htm), annual revenue of $44,284 million less [nine-month revenue](https://www.sec.gov/Archives/edgar/data/804328/000080432825000045/qcom-20250629.htm) of $33,013 million gives $11,271 million. The quarter's release reports $11,270 million and notes that sums can differ due to rounding. The $1 million gap is consistent with rounding. The replay retains the contemporaneous quarterly amount.

A second trap is the fiscal year. In the pinned [Salesforce revenue series](https://data.sec.gov/api/xbrl/companyconcept/CIK0001108524/us-gaap/RevenueFromContractWithCustomerExcludingAssessedTax.json), the annual fact ending January 31, 2026 has a 2025 filing-year field. Matching only that field would give an inconsistent quarter. The audit selects by end date, period length and filing window and preserves the original tag.

## What the agent can answer

| Local model run | Requests | Intended tool | Numeric matches | Wrong numbers | Declines | Numeric answers using direct lookup |
|---|---:|---:|---:|---:|---:|---:|
| [Original](../results/local-filings.jsonl) | 87 | 83 | 78 | 0 | 9 | 56 |
| [Amazon + lululemon](../results/stress-local-filings.jsonl) | 64 | 56 | 56 | 0 | 8 | 55 |
| [Salesforce](../results/final-local-filings.jsonl) | 32 | 28 | 28 | 0 | 4 | 28 |
| **Combined** | **183** | **167** | **162** | **0** | **21** | **139** |

Of 177 answerable cases the agent answered 162 (91.5%). Six unavailable questions were correctly withheld. The wording checks were developed on these kinds of prompts and can reject valid paraphrases. The final issuer was reserved for retrieval. It is not an independent validation of agent reliability.

### Does routing need a model?

The [rules baseline](../src/filing_lens/intent.py) identifies the requested quantity before selecting a tool. It never reads the expected tool or value. For quotations it takes the first eligible sentence. Qwen must propose the permitted tool and, for a quote, select an eligible sentence. Both paths share the same historical cutoff, curated evidence, lookup policy and calculator.

| Router | Correct numbers | Wrong numbers | Correct unavailable declines | Missed answerable | Answers with direct lookup |
|---|---:|---:|---:|---:|---:|
| Rules | 177/177 | 0 | 6/6 | 0 | 153 |
| Qwen3 1.7B | 162/177 | 0 | 6/6 | 15 | 139 |

[Original rules run](../results/rules-filings.jsonl) · [Amazon + lululemon](../results/stress-rules-filings.jsonl) · [Salesforce](../results/final-rules-filings.jsonl)

The [admissibility check](../tests/test_operations.py) found exactly one permitted tool on **177/177** answerable requests, always the intended tool. After normalizing issuer and date labels there were only 86 distinct tool and question pairs. The validator therefore set the maximum possible coverage before the model ran. Of Qwen’s 15 misses, ten proposals conflicted with the permitted tool and five selected the unsupported route. The misses span 12 reported revenues, two handset sales and one earthquake update. Rules remain the default. This post hoc comparison says little about performance on unfamiliar questions.

With the tool explicitly supplied, all 177 calculations and six abstentions matched. In the original [full-text tool run](../results/typed-filings.jsonl) 58/81 numeric answers, including all 24 comparisons, fetched missing references directly. In the first-eligible-day replay, 45/48 comparisons did so. The graph uses the same curated facts as the questions. The [card experiment](../results/cards.json) gave BM25 68/69 on the development set because those short excerpts already carry annotated periods and metrics.

### Which failures did the original probes miss?

Both [Qwen](../results/adversarial.jsonl) and [rules](../results/rules-adversarial.jsonl) declined 22 unsupported requests and matched six required quotations on the [original probes](../benchmarks/adversarial.csv). A subsequent review still found plausible wrong answers. Annual Salesforce requests obtained Q4 numbers, an AMD margin-change question obtained the current level, and a US-only request obtained consolidated guidance.

The [20 additional requests](../benchmarks/scope.csv) cover those failure modes and relative quarters. [Qwen](../results/scope.jsonl) and [rules](../results/rules-scope.jsonl) now decline all 20. The checks were developed using these examples. Exact quotation and passing these regressions cannot establish general relevance or a production error rate.

A later independent review found that reversing the operands in explicit subtraction kept the same sign across all 48 events. A quarterly question also retrieved an annual outlook in seven of eight lululemon releases. The [14 review cases](../benchmarks/review.csv) preserve examples from that review and follow-up checks. They were known during development and are excluded from the 183 requests above.

| Expected behavior | [Rules](../results/rules-review.jsonl) | [Qwen](../results/review.jsonl) |
|---|---:|---:|
| Return a signed difference, midpoint or width | 6/6 | 5/6 |
| Decline a relative release or unsupported segment operation | 3/3 | 3/3 |
| Quote the quarterly figure from the designated passage | 5/5 | 0/5 |

Qwen proposed a margin tool for the range width and numeric tools for all five quote requests. The validator withheld those six answers. Both routers avoided incorrect affirmative answers on these examples. The small, targeted set cannot support a population error estimate.

The [regressions](../tests/test_operations.py) also vary the wording and swap operand order across issuers. For every event they reuse a later graph on the eve of the results, then on the first eligible day. This caught a separate bug in the graph API. The normal desk already built a fresh graph for each day. The corrected resolver checks the request date again before counting matching facts.

**What if the question assumes the wrong direction?** The subtraction tests missed this case. TSMC’s FY2025Q2 revenue was $870 million above its range, yet the desk returned 870 when asked how far it was *below*. The earlier tests chose the wording after observing the outcome. The [direction tests](../tests/test_language.py) now ask both ways for the range, midpoint and each endpoint across all 48 events. A false premise yields no number. For lululemon FY2024Q2, “below the midpoint” and “miss the midpoint” both give a $38.922 million shortfall. The signed surprise remains −$38.922 million. These are development checks and add no scored observations.

### Can a correct source still answer the wrong question?

Yes. An earlier version measured every breach against the midpoint, returned a forecast alone when asked where reported sales landed and treated the quarter in “Q4 release” as the period of an annual figure. It also quoted Salesforce subscription revenue of $9.7 billion when the same passage gave total revenue of $10.3 billion. A passage ID check would accept either sentence.

The [request tests](../tests/test_contract.py) hold the evidence fixed while changing one requirement at a time. They vary the comparison across 48 release dates, check both endpoints explicitly, pair annual requests with 21 audited fourth-quarter figures and change quarter labels in both numeric and quotation requests. Event-specific actuals are declined even when an outlook update is available. Offline fixtures put two amounts in one passage and remove the correct sentence to require a decline. These are known failures used in development. They add no observations to the original scores.

Later review found that recognizing the words “revenue” and “guidance” still allowed a forecast alone to answer a question about realized sales. The [grammar tests](../tests/test_language.py) now contrast lookups with comparisons at all 48 pairs of dates. They also check the 19 observations below the upper endpoint, the 28 quarter-to-quarter declines across four measures and both word orders for explicitly dated sources. The tests require a decline for unsupported changes and source-specific quotations. These are development checks. The evaluation sets and scores above are unchanged.

**Can the right passage give the wrong answer?** Asked about H20 sales to China, Qwen selected NVIDIA’s sentence about roughly $650 million of sales outside China. The preceding sentence reported no sales to China-based customers. Both candidates mentioned the country. Four variants of the same question exposed this one error. After requiring the destination to modify the requested activity, only the no-sales sentence was eligible. Both selectors returned it for all four variants and four controls specifying China-based customers. These are repeated checks on one disclosure.

**How often can the desk supply a quote?** I requested a quotation for each of 162 labeled levels or ranges on its first eligible day. The rules returned a sentence for 68 and withheld 94. This measures how often the system produced an extract. Tables are ineligible for quotations, and the prose has no independent sentence labels for this check. A decline can also reflect a ranking miss or an overly restrictive rule. Use the numeric tool for a statement cell.

<details>
<summary>Repeat the coverage check with downloaded exhibits</summary>

```bash
uv run --no-sync python - <<'PY'
from collections import Counter
from filing_lens.agent import ask
from filing_lens.desk import Desk

labels = {
    "actual": "reported revenue", "guidance": "revenue guidance",
    "margin": "reported gross margin", "margin_guidance": "gross margin guidance",
    "operating": "reported operating income", "handsets": "reported handset revenue",
}
desk = Desk(full=True)
counts = Counter()
for fact in desk.facts:
    if fact.kind not in labels:
        continue
    question = f"Quote the {labels[fact.kind]} for the quarter."
    filing = fact.filing
    answer = ask(desk, None, question, filing.issuer, fact.period, filing.available)
    counts["quoted" if answer.quote else "withheld"] += 1
    print(fact.key, answer.quote)
print(counts)
PY
```

</details>
