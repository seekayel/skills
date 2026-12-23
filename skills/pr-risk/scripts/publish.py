"""Create or refresh one GitHub Actions comment for the reviewed PR revision."""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import report
from review import NoRedirect

MARKER = "<!-- pr-risk:report:v1 -->"
MAX_BYTES = 60000


def comment(payload, artifact=None):
    metrics, decision, details = (payload[k] for k in ("metrics", "assessment", "review"))
    if metrics["worktree"]:
        raise ValueError("A PR comment requires committed changes")
    footer = f'\nReviewed commit {report.code(metrics["head"])}.'
    if artifact:
        if not re.fullmatch(r"https://[\w./:-]+", artifact):
            raise ValueError("Invalid artifact URL")
        footer += f" [Download report, JSON and treemap]({artifact})"
    else:
        command = f'pr-risk --base {metrics["base"]} --head {metrics["head"]}'
        footer += f" Recreate the treemap with the installed runner using {report.code(command)}."
    for expanded in (True, False):
        body = report.render(metrics, decision, details, summary=True, expanded=expanded)
        if not expanded:
            body += "\nIndividual justifications are in the full report.\n"
        text = f"{MARKER}\n{body}{footer}\n"
        if len(text.encode()) <= MAX_BYTES:
            return text
    # Pathological path lengths or escaped text must not displace scores and mitigations.
    lines = [MARKER, f'# PR risk · {decision["grade"].upper()}', "",
             *report.scorecard(decision, details), "## Top mitigations", ""]
    lines.extend(f"{i}. {report.plain(step)}" for i, step in enumerate(decision["mitigations"], 1))
    lines += ["", "The detailed evidence exceeds the comment limit. See the full report.", footer]
    return "\n".join(lines) + "\n"


def github(method, path, data=None):
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    url = f'{api}/repos/{os.environ["GITHUB_REPOSITORY"]}/{path}'
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json",
               "Content-Type": "application/json"}
    request = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
                                     method=method, headers=headers)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
        return json.load(response)


def previous(number):
    page = 1
    while True:
        rows = github("GET", f"issues/{number}/comments?per_page=100&page={page}")
        for row in rows:
            user = row.get("user") or {}
            if (user.get("type") == "Bot" and user.get("login") == "github-actions[bot]"
                    and (row.get("body") or "").startswith(MARKER + "\n")):
                return int(row["id"])
        if len(rows) < 100:
            return None
        page += 1


def publish(number, payload, artifact, base_ref=None):
    body = comment(payload, artifact)
    existing = previous(number)
    # Check the live head after pagination so a slow previous run won't publish over a newer review.
    live = github("GET", f"pulls/{number}")
    if (live["head"]["sha"] != payload["metrics"]["head"]
            or (base_ref and live["base"]["ref"] != base_ref)):
        print("::notice::PR head or target branch changed. Skipping an outdated assessment.")
        return
    if existing is None:
        github("POST", f"issues/{number}/comments", {"body": body})
    else:
        github("PATCH", f"issues/comments/{existing}", {"body": body})


def main():
    if os.environ.get("READ_ONLY_PR") == "true":
        print("::notice::Read-only PR. See the job summary and artifact for the assessment.")
        return
    try:
        payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        publish(int(os.environ["PR_NUMBER"]), payload, os.environ["ARTIFACT_URL"],
                os.environ.get("GITHUB_BASE_REF"))
    except urllib.error.HTTPError as error:
        if error.fp is not None:
            error.close()
        if error.code == 403:
            print("::warning::GitHub denied the PR comment. Check pull-requests write permission. "
                  "The job summary and artifact are still available.")
            return
        sys.exit(f"GitHub returned HTTP {error.code} while publishing the risk assessment.")
    except (OSError, ValueError, HTTPException, KeyError):
        sys.exit("Could not publish the risk assessment. See the job summary and artifact.")


if __name__ == "__main__":
    main()
