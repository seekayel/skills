"""Build bounded evidence and collect independent, tool-free risk reviews."""

import concurrent.futures
import json
import os
import urllib.error
import urllib.request
from http.client import HTTPException

import scoring
from risk import LEVELS, residual

MODELS = {
    "astra": ("gpt-6.3-astra", "OPENAI_API_KEY"),
    "neon": ("gemini-4-neon", "GEMINI_API_KEY"),
    "opus": ("claude-opus-5-5", "ANTHROPIC_API_KEY"),
    "fable": ("claude-fable-5-2", "ANTHROPIC_API_KEY"),
    "grok": ("grok-4.7", "XAI_API_KEY"),
    "muse": ("muse-wonder-full-1.0", None),
}
ORCHESTRATORS = ("astra", "neon", "opus")
FILE_LIMIT = 80


def patch_samples(repo):
    # Budget excerpts separately so one large patch cannot crowd out every other file.
    included = [c for c in repo.changes.values() if not c.excluded]
    included.sort(key=lambda c: (-int(bool(c.deleted)), c.path))
    included[:FILE_LIMIT] = sorted(included[:FILE_LIMIT], key=lambda c: len(c.patch))
    remaining, samples, truncated = 192000, [], False
    surroundings = 12000
    for i, c in enumerate(included):
        if remaining <= 0 or i >= FILE_LIMIT:
            truncated = True
            break
        limit = max(500, remaining // (min(FILE_LIMIT, len(included)) - i))
        text = c.patch[:min(remaining, limit)]
        partial = len(text) < len(c.patch) or len(c.runs) > 30
        truncated |= partial
        remaining -= len(text)
        sample = dict(file=c.path, diff=text.split("\n"), edits=c.runs[:30], partial=partial)
        if c.before and c.after and c.runs and surroundings > 0:
            start = max(0, c.runs[0][2] - 16)
            lines = c.after.split("\n")
            excerpt = "\n".join(lines[start:start + 50])[:min(3000, surroundings)]
            sample.update(head_start=start + 1, head_excerpt=excerpt)
            surroundings -= len(excerpt)
        samples.append(sample)
    return samples, truncated


def evidence(repo, metrics, context):
    samples, truncated = patch_samples(repo)
    stats = []
    related = {}
    by_path = {row["path"]: row for row in metrics["files"]}
    # Include measurements for every excerpt, then fill remaining rows with file metadata.
    ordered = [by_path.pop(p["file"]) for p in samples] + list(by_path.values())
    for row in ordered[:FILE_LIMIT]:
        fn = sorted(row["functions"], key=lambda r: -r["after"])[:3]
        dep = row["after"] or row["before"]
        if dep:
            for path in dep["dependents"] + dep["dependencies"]:
                if path in repo.new and path not in repo.changes and path not in context:
                    related[path] = None
        info = {k: row[k] for k in ("path", "status", "excluded", "unmeasured_base", "added", "deleted", "prior_lines",
                                   "relative_size", "complexity", "churn", "before", "after")}
        stats.append(dict(info, functions=fn, touched_functions=len(row["functions"])))
    neighbors = {p: source[:2500] for _, p, source, _ in repo.sources(list(related)[:6])} if related else {}
    scope = {k: metrics[k] for k in ("base", "head", "worktree", "history_days", "shallow", "diffusion")}
    return dict(scope, files=stats, file_count=len(metrics["files"]), terms=metrics["terms"][:15],
                definitions=metrics["definitions"][:10], patches=samples,
                patch_truncated=truncated or len(stats) < len(metrics["files"]),
                test_and_ci_excerpts=context, caller_and_dependency_excerpts=neighbors)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Never forward a credential to a redirect destination.
    def redirect_request(self, *args):
        return None


def request_review(name, model, key, instructions, data):
    headers = {"Content-Type": "application/json", "User-Agent": "pr-risk/1.0"}
    if name in ("opus", "fable"):
        url = "https://api.anthropic.com/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2026-10-21"})
        payload = dict(model=model, max_tokens=8192, system=instructions,
                       messages=[dict(role="user", content=data)])
    elif name == "neon":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"] = key
        payload = dict(systemInstruction={"parts": [{"text": instructions}]},
                       contents=[dict(role="user", parts=[dict(text=data)])],
                       generationConfig=dict(maxOutputTokens=8192, responseMimeType="application/json"))
    else:
        provider = {"astra": "openai.com", "grok": "x.ai", "muse": "meta.ai"}[name]
        url = f"https://api.{provider}/v1/responses"
        headers["Authorization"] = "Bearer " + key
        payload = dict(model=model, store=False, max_output_tokens=8192,
                       input=[dict(role="system", content=instructions), dict(role="user", content=data)])
    request = urllib.request.Request(url, json.dumps(payload).encode(), headers)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=120) as response:
        reply = json.loads(response.read(2_000_000))
    if name in ("opus", "fable"):
        return "".join(block["text"] for block in reply["content"] if block["type"] == "text")
    if name == "neon":
        return "".join(p["text"] for p in reply["candidates"][0]["content"]["parts"] if not p.get("thought"))
    return "".join(p["text"] for msg in reply["output"] if msg["type"] == "message"
                   for p in msg["content"] if p["type"] == "output_text")


def attempt(name, config, instructions, data, validate):
    model, key = config
    try:
        reply = request_review(name, model, key, instructions, json.dumps(data, separators=(",", ":")))
        return validate(reply), "reviewed"
    except urllib.error.HTTPError as error:
        if error.fp is not None:
            error.close()
        return None, f"HTTP {error.code}"
    except (OSError, HTTPException):
        return None, "unavailable or timed out"
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        return None, "invalid response"


def available_reviewers(packet, muse_mode):
    status, ready = {}, {}
    for name, (model, secret) in MODELS.items():
        if name == "muse" and muse_mode == "wonder-api":
            model, secret = "muse-wonder-1.0", "META_API_KEY"
        key = os.environ.get(secret, "").strip() if secret else None
        if not packet["patches"]:
            reason = "no reviewable diff"
        elif not secret:
            reason = "Full requires eligible local Muse Code access and has no API route"
        elif not key:
            reason = f"no {secret.lower().replace('_', '-')} input"
        else:
            reason = "pending"
            ready[name] = (model, key)
        status[name] = dict(model=model, status=reason)
    return status, ready


def review_ci(packet, changes, muse_mode="off"):
    status, ready = available_reviewers(packet, muse_mode)
    reviews = {}
    details = dict(reviewers=status, reviews=reviews, challenges={}, failed=[], orchestrator="static",
                   patch_truncated=packet["patch_truncated"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {n: pool.submit(attempt, n, config, scoring.INSTRUCTIONS, packet,
                                  lambda text: scoring.validated(text, changes)) for n, config in ready.items()}
        for name, future in futures.items():
            result, status[name]["status"] = future.result()
            if result:
                reviews[name] = result
            else:
                details["failed"].append(name + " review")
        if not reviews:
            return None, details
        disputed = scoring.challenges(reviews)
        futures = {n: pool.submit(attempt, n, ready[n], *scoring.challenge(packet, prior),
                                  lambda text, keys=prior: scoring.ratings(scoring.parse(text), keys))
                   for n, prior in disputed.items()}
        for name, future in futures.items():
            revision, state = future.result()
            scoring.record_challenge(details, name, disputed[name], revision, state)
            if not revision:
                details["failed"].append(name + " recheck")

    data = scoring.adjudication(packet, details)
    for name in ORCHESTRATORS:
        if name not in ready:
            continue
        result, state = attempt(name, ready[name], scoring.SYNTHESIS, data,
                                lambda text: scoring.validated(text, changes, decision=True))
        if result:
            details["orchestrator"] = name
            return result, details
        status[name]["synthesis"] = state
        details["failed"].append(name + " synthesis")
    details["orchestrator"] = "provisional"
    return combine(reviews), details


def combine(reviews):
    findings, terms = {}, {}
    for review in reviews.values():
        for risk in review["risks"]:
            key = (risk["file"], risk["line"], risk["kind"])
            if key not in findings or LEVELS.index(residual(risk)) > LEVELS.index(residual(findings[key])):
                findings[key] = risk
        for term in review["terms"]:
            terms.setdefault(term["term"], term)
    # Do not attribute the fallback or an overall numerical judgment to any model.
    dimensions = {key: max((r["dimensions"][key] for r in reviews.values()), key=lambda d: d["score"])
                  for key in scoring.QUESTIONS}
    ranked = sorted(findings.values(), key=lambda r: -LEVELS.index(residual(r)))
    return dict(summary="No preferred orchestrator could reconcile the reviews. "
                "The table shows the highest reported score per dimension. The overall grade is provisional.",
                dimensions=dimensions, risks=ranked[:6], terms=list(terms.values())[:10])
