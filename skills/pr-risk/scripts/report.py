"""Markdown for local readers and the GitHub Actions job summary."""

import html
import re

from risk import LEVELS


def plain(value):
    # Untrusted paths and model output must not create Markdown, images or job-summary links.
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", " ", str(value))
    text = re.sub(r"(?i)\b(?:(?:https?|ftp)://|www\.)\S+", "(link omitted)", text)
    return re.sub(r"([\\`*{}\[\]<>#|!~@])", lambda m: f"&#{ord(m[0])};", html.escape(text, quote=False))


def code(value):
    safe = re.sub(r"[`\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", "�", str(value))
    return "`" + safe.replace("|", "\\|") + "`"


def references(paths):
    return ", ".join(code(p) for p in paths[:4]) + (f" and {len(paths) - 4} more" if len(paths) > 4 else "")


def terminology(metrics, decision):
    lines = []
    explained = set()
    for term in decision["terms"] + metrics.get("definitions", []):
        if len(lines) >= 10:
            break
        name = term["term"]
        if name.lower() in explained:
            continue
        explained.add(name.lower())
        context = f'**Before** — {plain(term["previous"])} **Now** — ' if term["previous"] else "Proposed meaning — "
        lines.append(f'- {code(name)} · {context}{plain(term["definition"])}')
    if "dimensions" in decision:
        # Leave raw tokens such as words from test assertions in the evidence JSON.
        return lines or ["- No meaningful additions or changes in definition identified."]
    for item in metrics["terms"]:
        name, similar = item["term"], item["similar"]
        if name in explained or item["symbol"].lower() in explained:
            continue
        if len(lines) >= 10:
            break
        scope = "new to this file" if item["prior_files"] else "new to the repository"
        location = f'{item["file"]}:{item["line"]}'
        compare = f' Compare with existing {code(similar)} before introducing a second name.' if similar else ""
        lines.append(f'- {code(name)} · {scope} in {code(item["symbol"])} at {code(location)}.{compare}')
    return lines or ["- No new terms or changes in meaning identified."]


def scorecard(decision, review):
    dimensions = decision.get("dimensions", {})
    votes = review.get("reviews", {})
    if not dimensions:
        return ["**Static estimate.** No completed subjective review. Individual scores are unavailable.", ""]
    lines = ["## Risk scores", "",
             "Higher means riskier. Discoverability scores the chance of escaping detection after green CI.", "",
             "| Dimension | Final risk |" + "".join(f" {name.title()} |" for name in votes),
             "| --- | --- |" + " ---: |" * len(votes)]
    for key, row in dimensions.items():
        cells = "".join(f' {v["dimensions"][key]["score"]}/10 |' for v in votes.values())
        lines.append(f'| {key.title()} | **{row["grade"]}** · {row["score"]}/10 |' + cells)
    total = f' · {decision["overall"]}/10' if "overall" in decision else " (provisional)"
    lines += [f'| **Overall** | **{decision["grade"]}**{total} |' + " — |" * len(votes), "",
              "0–1 trivial · 2–4 low · 5–7 medium · 8–10 high", ""]
    return lines


def reasoning(dimensions):
    return [f'- **{k.title()} · {row["score"]}/10** — {plain(row["reason"])} '
            f'**Reduce risk** — {plain(row["remediation"])}' for k, row in dimensions.items()]


def reviewers(review, expanded=True):
    if not review.get("reviewers"):
        return []
    lines = ["", "### Reviewers", ""]
    for name, row in review["reviewers"].items():
        extra = f' · synthesis {plain(row["synthesis"])}' if "synthesis" in row else ""
        lines.append(f'- {name.title()} · {code(row["model"])} · {plain(row["status"])}{extra}')
    if review.get("challenges"):
        lines.extend(["", "**Blind rechecks**", ""])
        for name, check in review["challenges"].items():
            latest = review["reviews"][name]["dimensions"]
            moves = ", ".join(f'{key} {row["score"]} → {latest[key]["score"]}'
                              for key, row in check["initial"].items())
            lines.append(f'- {name.title()} · {moves} · {plain(check["status"])}')
        if review.get("unresolved"):
            lines += ["", "A spread of at least four points remains on " + ", ".join(review["unresolved"]) + "."]
    if expanded:
        for name, vote in review.get("reviews", {}).items():
            lines += ["", f"<details><summary>{name.title()} · evidence and remediation</summary>", "",
                      *reasoning(vote["dimensions"]), "", "</details>"]
    return lines


def render(metrics, decision, review, summary=False, expanded=True):
    files, spread = metrics["files"], metrics["diffusion"]
    risks = sorted(decision["risks"], key=lambda r: -LEVELS.index(r["residual"]))
    origin = review["orchestrator"]
    mode = {"static": "Static analysis only", "provisional": "No successful synthesis"}.get(
        origin, f"Orchestrated by {plain(origin)}")
    scope = f'{metrics["base"][:10]}…{metrics["head"][:10]}' + (" + local edits" if metrics["worktree"] else "")
    lines = [f'# PR risk · {decision["grade"].upper()}', "",
             f'{code(scope)} · {len(files)} changed files · {mode}', "",
             plain(decision["summary"]), "", *scorecard(decision, review)]
    if review.get("failed"):
        lines += ["> Model calls failed — " + ", ".join(map(plain, review["failed"])) + ". See reviewer status.", ""]
    if decision["mitigations"]:
        lines += ["## Top mitigations", ""]
        lines += [f"{i}. {plain(step)}" for i, step in enumerate(decision["mitigations"], 1)]
        lines.append("")
    if decision["signals"]:
        lines += [f'**Review signals** · {" · ".join(decision["signals"])}.', ""]
    if review.get("patch_truncated") and origin != "static":
        lines += ["> The review packet omitted some edits or file metrics. Check the remaining changes.", ""]
    renewed = [f["path"] for f in files if f.get("unmeasured_base")]
    if renewed:
        lines += [f"> Counted {references(renewed)} as new source because the previous content was excluded.", ""]
    excluded = [f for f in files if f["excluded"]]
    if excluded:
        notes = ", ".join(f'{code(f["path"])} ({f["excluded"]})' for f in excluded[:6])
        lines += [f'> {len(excluded)} files excluded from source metrics and reviewer excerpts, including {notes}.', ""]
    if decision.get("dimensions"):
        lines += ["### Basis for the scores", "", *reasoning(decision["dimensions"]), ""]
    lines += ["## Risk Measures", ""]
    lines += complexity_section(files)
    lines += entropy_section(spread, metrics["terms"])
    lines += churn_section(metrics, files)
    lines += coupling_section(files)
    lines += scenario_sections(metrics, risks)
    lines += human_summary(metrics, decision, summary)
    lines += reviewers(review, expanded)
    return "\n".join(lines) + "\n"


def complexity_section(files):
    lines = ["### Complexity", ""]
    functions = [(f["path"], fn) for f in files for fn in f["functions"]]
    if functions:
        lines += [f'{len(functions)} touched functions. Review above 10, elevated above 15, very high above 20.', "",
                  "| Function | Before | After | Δ | Band |", "| --- | ---: | ---: | ---: | --- |"]
        for path, fn in sorted(functions, key=lambda f: (-f[1]["after"], -f[1]["delta"]))[:8]:
            label = f'{path}:{fn["line"]} {fn["name"]}'
            lines.append(f'| {code(label)} | {fn["before"] or "—"} | {fn["after"] or "—"} | '
                         f'{fn["delta"]:+d} | {fn["band"] if fn["after"] else "removed"} |')
    else:
        lines.append("No changed functions were measured.")
    unknown = [f for f in files if f["complexity"] not in ("measured", "excluded")]
    if unknown:
        lines += ["", f'Unmeasured in {len(unknown)} files. ' +
                  ", ".join(f'{code(f["path"])} ({f["complexity"]})' for f in unknown[:4]) + "."]
    return lines


def entropy_section(spread, terms):
    overlap = [f'{code(t["term"])} / {code(t["similar"])}' for t in terms if t["similar"]]
    lines = ["", "### Entropy", "",
              f'**{spread["entropy"]:.2f} / 1** across {spread["files"]} files, '
              f'{spread["directories"]} directories and {spread["subsystems"]} top-level areas '
              f'({spread["lines"]} added + deleted lines). Higher means more evenly spread.']
    if overlap:
        lines += ["", "Possible naming overlap — " + ", ".join(overlap[:5]) + "."]
    return lines


def churn_section(metrics, files):
    lines = ["", "### Churn", "",
              f'Prior {metrics["history_days"]} days at the merge base, excluding PR commits.']
    if metrics["shallow"]:
        lines.append("History is shallow. Counts and ages may be incomplete.")
    if files:
        lines += ["", "| File | Commits | Authors | Last edit |", "| --- | ---: | ---: | ---: |"]
        for row in sorted(files, key=lambda f: -f["churn"]["commits"])[:8]:
            churn = row["churn"]
            age = "new" if row["status"] == "A" else "outside window or unknown"
            if churn["age_days"] is not None:
                age = f'{churn["age_days"]}d'
            lines.append(f'| {code(row["path"])} | {churn["commits"]} | {churn["authors"]} | {age} |')
    return lines


def coupling_section(files):
    lines = ["", "### Coupling", ""]
    measured = [f for f in files if f["before"] or f["after"]]
    if measured:
        lines += ["Direct static import estimates, before → after. Outbound includes external modules.", "",
                  "| File | Fan-in | Fan-out |", "| --- | ---: | ---: |"]
        for f in sorted(measured, key=lambda f: -(f["after"] or f["before"])["fan_in"])[:8]:
            cells = [" → ".join(str(f[side][key]) if f[side] else "—" for side in ("before", "after"))
                     for key in ("fan_in", "fan_out")]
            lines.append(f'| {code(f["path"])} | {cells[0]} | {cells[1]} |')
    else:
        lines.append("No supported import graph for this change.")
    return lines


def scenario_sections(metrics, risks):
    lines = ["", "### Probability", ""]
    for r in risks:
        location = f'{r["file"]}:{r["line"]}'
        lines.append(f'- **{plain(r["kind"])} · {r["probability"]}** at {code(location)}. {plain(r["trigger"])}')
    if not risks:
        lines.append("No specific failure scenario identified.")
    lines += ["", "### Severity", ""]
    for r in risks:
        lines.append(f'- **{plain(r["kind"])} · {r["severity"]}** — {plain(r["impact"])}')
    if not risks:
        lines.append("No specific impact identified.")
    lines += ["", "### Discoverability", "",
              "Assuming green CI. Tests were not run by this assessment.", ""]
    for r in risks:
        lines.append(f'- **{plain(r["kind"])} · {r["discoverability"]} to catch** — {plain(r["gap"])} '
                     f'**Check** — {plain(r["check"])} Residual risk **{r["residual"]}**.')
    lines += ["", "Candidate tests — " + (references(metrics["tests"]) or "none located by import or filename") + ".",
              "", "CI definitions — " + (references(metrics["pipelines"]) or "none located") + "."]
    return lines


def human_summary(metrics, decision, summary):
    lines = ["", "## Human Summary", ""]
    if not summary:
        lines += ["![Repository treemap](treemap.svg)", ""]
    lines += ["Green shows added lines, red shows removals and yellow shows paired replacements. "
              "The map and full per-file results are in the report bundle.", "",
              "### Terms", "", *terminology(metrics, decision)]
    return lines
