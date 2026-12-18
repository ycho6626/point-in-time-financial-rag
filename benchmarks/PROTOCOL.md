# Evaluation plan

Freeze the retrieval implementation before obtaining the final issuer's exhibits. Separate four samples.

1. Keep the 69 answerable semiconductor development cases, their original cutoffs and six unavailable questions.
2. Report the same 12 Texas Instruments cases separately. Their errors are already known.
3. Stress-test the methods on Amazon and lululemon, FY2024 and FY2025. The release layouts were available during development. Keep all eight consecutive quarters per company, including misses.
4. Reserve Salesforce FY2025 and FY2026 (each issuer's fiscal labels) for a final one-pass check. The unit is a quarter. For each quarter use the preceding release's original revenue range, the first full sales figure in the current consolidated statement and the corresponding operating income. Retain missing or incompatible cases explicitly. Use original GAAP numbers. Do not replace missing years or issuers on the basis of measured performance.

For each new quarter ask four questions at the same UTC cutoff, the first eligible day of the result. Vary the phrasing of the revenue range, actual sales, difference from original midpoint and operating income questions. Build reference values without running the rankers. Check actuals separately against SEC XBRL. Freeze questions and designated passages before scoring. Do not retune on final rankings. This is a small internal check by the project author, without independent question writers or a sealed third-party test set.

Count retrieval success when the top five include **all** designated passages. Compare the original row heuristic, fiscal-filtered BM25 and cross-encoder, the fixed pair of revenue searches with one outlook slot and four results slots, and a pair using the question and statement field. Show alternative fixed allocations (two through four outlook slots) as sensitivity checks. The latter methods use two searches each. For an equal-cost control, rescore each method with each of the other three questions from the same quarter, holding issuer, cutoff, documents and gold references fixed. Report the mean over all swaps. Co-located targets can share credit.

Separately check every comparison immediately before and after the daily eligibility boundary. Report both sides, the frequency of fetching missing passage IDs and the sign of deviations. Never count a direct lookup as a retrieval hit. The date tests and XBRL audit have no role in ranking.

The adjacent digest pins the ranking rules at design time. This records the intended sequence of work locally. A hash by itself cannot establish when an experiment was run.
