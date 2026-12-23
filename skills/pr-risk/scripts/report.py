"""Markdown for local readers and the GitHub Actions job summary."""

import html
import re

from risk import LEVELS


def plain(value):
    # Untrusted paths and model output must not create Markdown, images or job-summary links.
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", " ", str(value))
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


def render(metrics, decision, review, summary=False):
    files, spread = metrics["files"], metrics["diffusion"]
    risks = sorted(decision["risks"], key=lambda r: -LEVELS.index(r["residual"]))
    origin = review["orchestrator"]
    mode = "Static analysis only" if origin == "static" else f"Review by {plain(origin)}"
    scope = f'{metrics["base"][:10]}…{metrics["head"][:10]}' + (" + local edits" if metrics["worktree"] else "")
    lines = [f'# PR risk · {decision["grade"].upper()}', "",
             f'{code(scope)} · {len(files)} changed files · {mode}', "",
             plain(decision["summary"]), ""]
    if decision["signals"]:
        lines += [f'**Review signals** · {" · ".join(decision["signals"])}. '
                  f'Structural floor is **{decision["floor"]}**.', ""]
    if review.get("patch_truncated") and origin != "static":
        lines += ["> The reviewer saw a partial patch. Check the remaining changes before relying on this assessment.", ""]
    excluded = [f for f in files if f["excluded"]]
    if excluded:
        notes = ", ".join(f'{code(f["path"])} ({f["excluded"]})' for f in excluded[:6])
        lines += [f'> {len(excluded)} files excluded from source metrics and reviewer excerpts, including {notes}.', ""]
    lines += ["## Risk Measures", ""]
    lines += complexity_section(files)
    lines += entropy_section(spread, metrics["terms"])
    lines += churn_section(metrics, files)
    lines += coupling_section(files)
    lines += scenario_sections(metrics, risks)
    lines += human_summary(metrics, decision, risks, summary)
    if review.get("reviewers"):
        lines += ["", "### Reviewers", ""]
        for row in review["reviewers"].values():
            extra = f' · synthesis {plain(row["synthesis"])}' if "synthesis" in row else ""
            lines.append(f'- {code(row["model"])} · {plain(row["status"])}{extra}')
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


def human_summary(metrics, decision, risks, summary):
    lines = ["", "## Human Summary", ""]
    if risks:
        lines += [f'**First check** — {plain(risks[0]["check"])}', ""]
    if not summary:
        lines += ["![Repository treemap](treemap.svg)", ""]
    lines += ["Green shows added lines, red shows removals and yellow shows paired replacements. "
              "The map and full per-file results are in the report bundle.", "",
              "### Terms", "", *terminology(metrics, decision)]
    return lines
