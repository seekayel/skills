"""Command-line entry point shared by local agents and GitHub Actions."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# The runner uses isolated mode. Add only the installed skill, never the reviewed checkout.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import report
import review
import risk
import treemap
from changes import Repo
from measures import measure


def local_details(data):
    # Only the local host can record who participated. Never trust an API reply for attribution.
    document = json.loads(data)
    participants = document.get("reviewers", {})
    if not isinstance(participants, dict) or len(participants) > 12:
        raise ValueError("Expected a mapping of local reviewer names to statuses.")
    details = {"orchestrator": "local agent", "reviewers": {}}
    for name, status in participants.items():
        if not isinstance(status, str) or not name or not status or max(len(name), len(status)) > 150:
            raise ValueError("Invalid local reviewer or status.")
        details["reviewers"][name] = {"model": name, "status": status}
    return details


def main():
    parser = argparse.ArgumentParser(description="Assess a branch diff, optionally including local edits.")
    parser.add_argument("--repo", default=".", help="Git checkout (defaults to the current directory)")
    parser.add_argument("--base", help="Target ref (defaults to the default branch). Use HEAD for local edits only.")
    parser.add_argument("--head", help="End ref. Omit to include staged, unstaged and non-ignored untracked files.")
    parser.add_argument("--out", type=Path, help="New or empty output directory (default: private temporary directory)")
    parser.add_argument("--days", type=int, default=90, help="Prior history window in days (default 90)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--brief", action="store_true", help="Also write the local review prompt, including diff excerpts")
    mode.add_argument("--review", type=Path, help="Use a local host agent's JSON assessment")
    mode.add_argument("--ci", action="store_true", help="Call configured providers and write GitHub outputs")
    parser.add_argument("--muse", choices=("off", "wonder-api", "wonder-full"), default="off")
    args = parser.parse_args()
    if args.ci and not (args.head and args.base):
        parser.error("--ci requires explicit --base and --head")
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    out = args.out or Path(tempfile.mkdtemp(prefix="pr-risk-"))
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out must be new or empty")
    repo = Repo(args.repo, args.base, args.head)
    metrics, weights, context = measure(repo, args.days)
    details = {"orchestrator": "static"}
    opinion = None
    if args.ci or args.brief:
        packet = review.evidence(repo, metrics, context)
        if args.ci:
            opinion, details = review.review_ci(packet, repo.changes, args.muse)
        else:
            prompt = review.INSTRUCTIONS + "\n\n" + json.dumps(packet, indent=2)
            (out / "review-prompt.txt").write_text(prompt, encoding="utf-8")
    elif args.review:
        data = args.review.read_text(encoding="utf-8")
        opinion = review.validated(data, repo.changes)
        details = local_details(data)
    decision = risk.decide(metrics, opinion or risk.static_review(repo))
    grade = decision["grade"]
    payload = dict(metrics=metrics, assessment=decision, review=details)
    (out / "assessment.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(report.render(metrics, decision, details), encoding="utf-8")
    (out / "treemap.svg").write_text(treemap.render(repo, metrics, weights, grade), encoding="utf-8")
    if args.ci:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::notice title=PR risk::{grade.upper()} risk. See the job summary for evidence and checks.")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                print(f"risk={grade}", file=fh)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(report.render(metrics, decision, details, summary=True))
    print(f"PR risk · {grade.upper()} · {details['orchestrator']}")
    print(out.resolve() / "report.md")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError, AttributeError) as error:
        sys.exit(f"Could not assess this change. {error}")
