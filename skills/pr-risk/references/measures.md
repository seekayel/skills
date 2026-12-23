# Reading a PR risk report

A grade prioritizes human review. It is an ordinal estimate, not a measured probability of failure. Calibrate thresholds against this repository's incidents before relying on them for policy.

## Evidence

- **Complexity** uses [Lizard](https://github.com/terryyin/lizard/blob/master/theory.rst) on both complete versions of each edited source file. Include functions whose spans intersect inserted or removed lines. Match by name and occurrence in the file. Renames and overloads can appear as removals and additions. Unsupported languages, top-level changes and unparsed functions carry no inferred zero score.
- **Entropy** weights each eligible file by lines added plus deleted. Compute `−Σ p log₂(p) / log₂(n)` for n > 1, otherwise zero. Interpret alongside file, directory and top-level counts. Even two equally edited files yield 1. The JSON also records previous line count and relative edit size, left undefined for an empty base. Generated paths, vendor trees, snapshots, lockfiles, sensitive paths, suspected embedded credentials, binary files, symlinks, submodules and source blobs over 1 MiB are omitted from source metrics. They remain on the map.
- **Vocabulary** splits identifiers into words and ranks terms new to their file with `(1 + ln TF) × (1 + ln((1 + documents) / (1 + prior files)))`. It flags similar spellings and selected conceptual pairs such as validation and verification. The reviewer checks whether they mean the same thing and proposes definitions. Static mode recognizes new or widened sets of allowed values in single-line TypeScript string unions and Python `Literal` aliases. Other unreviewed names are candidates. Reuse in a new file alone doesn't establish a broader meaning.
- When readable source replaces a symlink, binary, oversized blob or generated source, count the new source as additions and disclose the missing baseline. Keep files with sensitive paths or likely embedded credentials out of the review packet even if the new revision removes the sensitive content.
- **Churn** counts prior non-merge commits and distinct author email addresses per old path over 90 days by default. Age is days since the most recent such commit. History ends at the merge base. The clock is the head commit time, or current time for local edits. New, older and shallow histories should not be mistaken for stable files. Churn does not follow earlier renames.
- **Coupling** estimates fan-in as distinct files importing a module, and fan-out as distinct outbound dependencies, including external imports. It uses Python ASTs and static import patterns for JS/TS, Java, Kotlin, Go, Rust and common C/C++ extensions. In-degree is a local centrality measure. Aliases, dynamic loading, ambiguous package roots and runtime calls can escape the graph. Matched tests and workflow definitions are leads, never proof of coverage.
- **Discoverability** assumes passing CI. Easy means a direct check or immediate symptom is likely to expose a failure, moderate means partial protection, and hard means a plausible silent escape. Check the failure's runtime trigger and impact independently. A startup outage and a silent data error can be equally severe while requiring very different scrutiny.

## Adjudicated scores

Each reviewer evaluates complexity, entropy, churn, coupling, probability, severity and discoverability on the same integer risk scale. Higher always means greater risk, including **harder detection**. Keep impact separate from runtime likelihood and the chance of missing a bug after CI passes.

| Score | Grade | Interpretation |
| --- | --- | --- |
| 0–1 | trivial | Negligible exposure or an obvious, immediately detected problem |
| 2–4 | low | Limited impact or a narrow, well-checked change |
| 5–7 | medium | Credible failure or uncertainty that warrants targeted checks |
| 8–10 | high | Material exposure, severe consequences or a major blind spot |

Reviewers see measured inputs and bounded source excerpts, never a script-generated grade. At a spread of four points, ask the highest and lowest scorers to recheck only disputed dimensions once. Keep a failed recheck's original score. The orchestrator checks each claim against the evidence, addresses minority concerns and assigns seven final scores and an independent overall score. The runner maps scores to grades. Neither averaging nor the provisional rules override that decision. The bands and divergence trigger are adjustable policy choices in the scripts.

## Provisional rules

Without reviewers there are no subjective scores. The runner provides a static estimate. When reviewers respond but no orchestrator succeeds, use the highest reported score per dimension, flag the absence of synthesis and take the higher of those bands and the static rule applied to their findings.

The severity ladder is **trivial → low → medium → high**. For each credible failure, start at its severity, lower one band for unlikely occurrence and one for easy detection, and raise one for a likely, hard-to-detect nontrivial failure. Clamp to the ladder. The grade is the highest residual risk or the structural floor, whichever is greater.

The floor starts at trivial for prose or no changes, low for other changes, and medium for a non-prose change with at least two of the following signals. No structural signal by itself determines high risk.

- More than 400 eligible edited lines or at least 60% relative edit volume in a file of 40+ prior lines.
- At least six files across two top-level areas with normalized entropy of 0.75 or more.
- A growing function above 15 complexity.
- At least ten prior commits by three or more authors on a touched file.
- At least five direct importers before or after the edit.
- A potential term collision.

The script's static-only failure classes are hypotheses from change patterns. With reviewers, the reconciled, cited failure classes take their place. Truncation, weak test evidence and reviewer outages should inform human judgment. The map counts adjacent deleted and added lines in the same edit run as replacements up to the smaller count. It is a visualization convention, not semantic line tracking.

## Threshold rationale

[NIST SP 500-235 §2.5](https://nvlpubs.nist.gov/nistpubs/Legacy/SP/nistspecialpublication500-235.pdf#page=35) discusses 10 as the conventional limit and 15 with stronger development and testing practices. [Lizard's CLI](https://github.com/terryyin/lizard/blob/master/docs/cli.rst) defaults to 15 and [ESLint](https://eslint.org/docs/latest/rules/complexity) to 20. This skill uses 1–10 as normal, 11–15 as watch, 16–20 as elevated and 21+ as very high. Prioritize increases over inherited complexity. Counting conventions vary by language and tool.

[Kamei et al.](https://users.encs.concordia.ca/~eshihab/pubs/Kamei_TSE2013.pdf) motivate change diffusion, size and historical activity as review signals. [Nagappan and Ball](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/icse05churn.pdf) studied relative churn and defect density. The thresholds, risk combination and test heuristics here are local defaults, not universal cutoffs from those studies.
