"""File exchange with the host coding agent. The local runner never launches another agent."""

import hashlib
import json

import scoring
from review import MODELS


def snapshot(repo, days):
    # Bind even the portions of a worktree change outside the prompt's excerpt budget.
    digest = hashlib.sha256(json.dumps([repo.base, repo.head, repo.local, days]).encode())
    for change in repo.changes.values():
        digest.update(json.dumps([change.path, change.old_path, change.status, change.patch]).encode())
    return digest.hexdigest()


def start(folder, repo, days, packet):
    for name in ("reviews", "challenges"):
        (folder / name).mkdir()
    session = dict(snapshot=snapshot(repo, days), orchestrator="local agent", skipped={n: "" for n in MODELS})
    (folder / "session.json").write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
    (folder / "review-prompt.txt").write_text(scoring.prompt(scoring.INSTRUCTIONS, packet), encoding="utf-8")


def read_panel(folder, changes, session):
    status, reviews = {}, {}
    names = {**MODELS, "host": (session["orchestrator"], None)}
    for path in (folder / "reviews").glob("*.json"):
        if path.stem not in names:
            raise ValueError(f"Unexpected reviewer {path.stem}. Expected one of {', '.join(names)}")
    for name, (model, _) in names.items():
        path = folder / "reviews" / f"{name}.json"
        if path.is_file():
            try:
                reviews[name] = scoring.validated(path.read_text(encoding="utf-8"), changes)
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                raise ValueError(f"Invalid review in {path}. {error}") from error
            status[name] = dict(model=model, status="reviewed")
        elif name != "host":
            if not session.get("skipped", {}).get(name):
                raise ValueError(f"Missing {name} review. Add reviews/{name}.json or record why in session.json skipped.")
            status[name] = dict(model=model, status=scoring.field(session["skipped"], name, 150))
    if not reviews:
        raise ValueError("Provide an independent review, or reviews/host.json if no delegates are available")
    if "host" in reviews and len(reviews) > 1:
        raise ValueError("Use host.json only when no named reviewer can review")
    return dict(reviewers=status, reviews=reviews, challenges={}, orchestrator=scoring.field(session, "orchestrator", 150))


def collect(folder, repo, days, packet, final):
    session = scoring.parse((folder / "session.json").read_text(encoding="utf-8"))
    if session["snapshot"] != snapshot(repo, days):
        raise ValueError("The change or history window differs from the review brief. Run --brief again.")
    details = read_panel(folder, repo.changes, session)
    details["patch_truncated"] = packet["patch_truncated"]
    requests = scoring.challenges(details["reviews"])
    for name, prior in requests.items():
        path = folder / "challenges" / f"{name}.json"
        if path.exists() and session.get("asked", {}).get(name) != prior:
            scoring.record_challenge(details, name, prior, None, "stale reply, current first pass retained")
        elif path.exists():
            try:
                revision = scoring.ratings(scoring.parse(path.read_text(encoding="utf-8")), prior)
            except (ValueError, TypeError, AttributeError, RecursionError):
                scoring.record_challenge(details, name, prior, None, "invalid reply, original retained")
            else:
                scoring.record_challenge(details, name, prior, revision, "reviewed")
        else:
            scoring.record_challenge(details, name, prior, None, "no reply, original retained")
            if not final:
                session.setdefault("asked", {})[name] = prior
                path.with_suffix(".txt").write_text(scoring.prompt(*scoring.challenge(packet, prior)), encoding="utf-8")
                print(f"Recheck with {name}: {path.with_suffix('.txt')}")
    data = scoring.adjudication(packet, details)
    # A delayed recheck must not silently change the table after the host has ruled.
    panel = hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()
    path = folder / "orchestrator-prompt.txt"
    if not final:
        session["panel"] = panel
        (folder / "session.json").write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
        path.write_text(scoring.prompt(scoring.SYNTHESIS, data), encoding="utf-8")
        print(f"Adjudicate after collecting any rechecks: {path}")
        return
    decision_file = folder / "decision.json"
    if session.get("panel") != panel:
        raise ValueError("Reviews changed or are uncollected. Refresh --panel before adjudicating.")
    if decision_file.stat().st_mtime_ns < path.stat().st_mtime_ns:
        raise ValueError("Decision predates the current panel. Adjudicate the refreshed prompt.")
    decision = scoring.validated(decision_file.read_text(encoding="utf-8"), repo.changes, decision=True)
    return decision, details
