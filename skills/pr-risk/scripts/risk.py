"""Advisory ordinal policy. These bands are not calibrated defect probabilities."""

import re
from pathlib import PurePosixPath

from changes import CI, DOC, TEST

LEVELS = ("trivial", "low", "medium", "high")
PROBABILITY = ("unlikely", "possible", "likely")
DISCOVERY = ("easy", "moderate", "hard")


def residual(finding):
    severity = LEVELS.index(finding["severity"])
    likelihood = finding["probability"]
    visibility = finding["discoverability"]
    discount = int(likelihood == "unlikely") + int(visibility == "easy")
    increase = int(likelihood == "likely" and visibility == "hard" and severity > 0)
    return LEVELS[max(0, min(3, severity - discount + increase))]


def file_signals(row):
    if row["prior_lines"] >= 40 and row["relative_size"] >= .6:
        yield "Large edit or rewrite"
    if any(fn["after"] > 15 and fn["delta"] > 0 for fn in row["functions"]):
        yield "A function above 15 grew in complexity"
    if row["churn"]["commits"] >= 10 and row["churn"]["authors"] >= 3:
        yield "Frequently changed file with several authors"
    if any((row[s] or {}).get("fan_in", 0) >= 5 for s in ("before", "after")):
        yield "At least five direct importers"


def signals(metrics):
    reasons = set()
    d = metrics["diffusion"]
    if d["lines"] > 400:
        reasons.add("Large edit or rewrite")
    if d["files"] >= 6 and d["subsystems"] >= 2 and d["entropy"] >= .75:
        reasons.add("Edits spread across subsystems")
    for f in metrics["files"]:
        if not f["excluded"] and not is_prose(f["path"]):
            reasons.update(file_signals(f))
    if any(t["similar"] for t in metrics["terms"]):
        reasons.add("Possible overlapping terminology")
    return sorted(reasons)


def is_prose(path):
    name = PurePosixPath(path).name
    return DOC.search(path) and not (name.endswith(("SKILL.md", "AGENTS.md", ".mdx", "CMakeLists.txt"))
                                     or name.startswith(("requirements", "constraints", "robots.txt")))


# Static hypotheses. A reviewer can replace these after inspecting the actual control flow.
HAZARDS = [
    (r"\b(?:drop\s+(?:table|database|column)|truncate\s+\w+|delete\s+from|rmtree\s*\(|deleteMany\s*\()",
     "Data loss", "high", "A destructive operation runs on more records than intended.",
     "Persisted data could be lost.", "Exercise the change on a copy and verify unaffected records and recovery."),
    (r"\.innerHTML\s*=(?!=)|\b(?:dangerouslySetInnerHTML|v-html)\s*=|\bhtml_safe\s*\(",
     "Unsafe rendering", "high", "Untrusted content could reach an HTML rendering path.",
     "Users could see injected content or run an unintended script.", "Check escaping and rendering with untrusted text."),
    (r"\b(?:authorize|hasPermission|requireAuth|checkAccess|allowAll|authenticate)\s*\(|\b(?:is_admin|isAdmin)\b",
     "Access control", "high", "A changed permission check could admit or reject the wrong caller.",
     "Protected operations could become accessible or unavailable.", "Verify both permitted and denied requests."),
    (r"\b(?:onClick|onSubmit|disabled)\s*=(?!=)|\baddEventListener\s*\(",
     "Interaction", "medium", "An event handler or disabled state changes on a user action.",
     "A control could stop responding.", "Exercise the control by pointer and keyboard and check the result."),
    (r"\b(?:text-align|align-items|margin|padding|font-size)\s*:",
     "Layout", "low", "Different text lengths or viewport sizes expose a layout change.",
     "Text could be misaligned or clipped.", "Compare narrow and wide layouts with long text."),
    (r"\b(?:charge|refund|transferFunds)\s*\(|\.currency\s*(?:[!=]=|in\b)",
     "Payment handling", "high", "An amount or currency takes a changed payment path.",
     "The ledger could record an incorrect amount or denomination.",
     "Verify the amount and currency at the ledger, including rejection at the input boundaries."),
]


def hazard_matches(change):
    # Ignore comments, quoted examples and regex declarations. Look for an actual operation.
    if change.excluded or CI.search(change.path) or change.path.endswith((".md", ".json", ".yml", ".yaml", ".txt")):
        return
    for side in (2, 0):
        for i, text in change.edits(side):
            if text.lstrip().startswith(("#", "//", "/*", "* ", '"', "'", '(r"', "(r'", 'r"', "r'")):
                continue
            for pattern, kind, severity, trigger, impact, check in HAZARDS:
                if side == 0 and kind in ("Data loss", "Unsafe rendering", "Payment handling"):
                    continue
                if re.search(pattern, text, re.IGNORECASE):
                    yield dict(file=change.path, line=i, kind=kind, probability="possible", trigger=trigger,
                               severity=severity, impact=impact, discoverability="hard",
                               gap="A passing build alone would not establish this behavior. Coverage is unverified.",
                               check=check)


def default_finding(change):
    line = next((r[2] if r[3] else r[0] for r in change.runs), 1)
    probability = "possible"
    if is_prose(change.path):
        kind, severity, probability = "Documentation", "trivial", "unlikely"
        trigger, impact = "A reader follows a changed instruction.", "A stale example could confuse a reader."
        gap, check = "Text checks can miss meaning.", "Verify the changed instructions and links."
    elif TEST.search(change.path) or CI.search(change.path):
        kind, severity = "Test or CI regression", "medium"
        trigger, impact = "A check is skipped or stops asserting the intended behavior.", "A regression could pass CI."
        gap, check = "Green checks do not prove the test ran.", "Verify the job list and test selection on a known failure."
    elif change.excluded:
        kind, severity = "Uninspected content", "medium"
        trigger, impact = "An excluded artifact is used at runtime.", "Dependencies or delivered behavior could change."
        gap, check = "The content was not analyzed.", "Inspect the source, dependency delta or generated artifact separately."
    else:
        kind, severity = "Behavior change", "low"
        trigger, impact = "A caller relies on the previous behavior.", "A changed path could return a different result."
        gap, check = "Coverage of changed paths is unverified.", "Compare old and new behavior at the changed boundary."
    return dict(file=change.path, line=line, kind=kind, probability=probability, severity=severity, trigger=trigger,
                impact=impact, discoverability="moderate", gap=gap, check=check)


def static_review(repo):
    if not repo.changes:
        return dict(summary="No changes in the selected range.", risks=[], terms=[])
    findings = {}
    for change in repo.changes.values():
        if is_prose(change.path) or TEST.search(change.path):
            continue
        for finding in hazard_matches(change):
            findings.setdefault(finding["kind"], finding)
    if not findings:
        for change in repo.changes.values():
            finding = default_finding(change)
            findings.setdefault(finding["kind"], finding)
        if len(findings) > 1:
            findings.pop("Documentation", None)
    return dict(summary="Static hypotheses only. Verify the triggers and test gaps against the code.",
                risks=list(findings.values()), terms=[])


def grade(score):
    return "trivial" if score <= 1 else "low" if score <= 4 else "medium" if score <= 7 else "high"


def decide(metrics, review):
    reasons = signals(metrics)
    # Keep the ordinal heuristic for the static fallback. It must never overrule adjudication.
    for finding in review["risks"]:
        finding["residual"] = residual(finding)
    if "dimensions" in review:
        review["dimensions"] = {k: dict(row, grade=grade(row["score"])) for k, row in review["dimensions"].items()}
    if "overall" in review:
        return dict(grade=grade(review["overall"]), signals=reasons, **review)

    floor = 0
    if any(not is_prose(f["path"]) for f in metrics["files"]):
        floor = 2 if len(reasons) >= 2 else 1
    risks = sorted(review["risks"], key=lambda r: -LEVELS.index(r["residual"]))
    worst = max([floor] + [LEVELS.index(r["residual"]) for r in risks])
    provisional = sorted(review.get("dimensions", {}).values(), key=lambda d: -d["score"])
    steps = [r["check"] for r in risks] + [d["remediation"] for d in provisional]
    if provisional:
        worst = max(worst, LEVELS.index(provisional[0]["grade"]))
    return dict(grade=LEVELS[worst], signals=reasons, floor=LEVELS[floor],
                mitigations=list(dict.fromkeys(steps))[:5], **review)
