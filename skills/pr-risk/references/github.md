# GitHub Actions setup

From the consumer checkout, run the installed skill's `scripts/install-action` once. It writes [the workflow template](../assets/pr-risk.yml.in) to `.github/workflows/pr-risk.yml` and pins the Action to the current main commit of `seekayel/skills`. Pass a trusted, published 40-character commit SHA as its only argument to pin a particular version. It does not commit, push, or overwrite a workflow. Review the pinned code before giving it credentials. To upgrade, review the new commit and update the pin.

Add only the desired **Actions repository secrets** in the target repo. The template looks only for these dedicated names, so keys used by unrelated jobs do not opt you in. Never paste key values into a prompt, workflow or terminal command. Each configured provider receives bounded diff and source excerpts (including direct callers and dependencies), names, metrics and selected test and CI snippets. During synthesis the orchestrator also receives the other reviewers' structured findings. Provider usage and data policies apply. Use only approved providers for the codebase.

| Secret | Reviewers |
| --- | --- |
| `PR_RISK_OPENAI_API_KEY` | [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) |
| `PR_RISK_GEMINI_API_KEY` | [Gemini 4 Neon](https://docs.cloud.google.com/gemini/platform/models/gemini/4-neon) |
| `PR_RISK_ANTHROPIC_API_KEY` | [Claude Opus 5.5 and Claude Fable 5.2](https://platform.claude.com/docs/en/models/overview) |
| `PR_RISK_XAI_API_KEY` | [Grok 4.7](https://docs.x.ai/developers/rest-api-reference/inference/responses) |
| `PR_RISK_META_API_KEY` | Only if the repository variable `PR_RISK_MUSE` is set to `wonder-api`, for Muse Wonder |

[Muse Wonder Full](https://dev.meta.ai/docs/muse-wonder) is available only to eligible Muse Code subscribers. [Meta's CI guidance](https://dev.meta.ai/docs/muse-code/auth) specifies API keys. The Action skips Full and never exports or reuses subscription credentials. The optional `wonder-api` mode explicitly selects **Muse Wonder 1.0**, a different model. This is off by default.

Each enabled reviewer scores all seven dimensions independently, using the same deterministic packet. A spread of four points triggers one blind recheck of the highest and lowest scores. Even a single reviewer requires a separate adjudication pass. The Action tries **Astra → Neon → Opus** in order for adjudication. A full panel uses one request per reviewer, at most one recheck per reviewer and up to three adjudication attempts. Each request has a 120-second timeout. Provider charges apply.

If no preferred orchestrator succeeds, the report marks its grade provisional and preserves individual scores. Without any reviews it runs static analysis only. Fork PRs, Dependabot PRs and `pull_request_target` events always skip model calls. Errors, timeouts and invalid responses are recorded without logging credentials, raw responses or provider error bodies.

## Existing workflows

Use a Linux runner with Python 3.9+, `venv` and Git. Check out full history with credential persistence disabled. The Action at `seekayel/skills/skills/pr-risk@<trusted-sha>` defaults to the event's PR base and head SHAs and calculates their merge base. On other events set both `base` and `head` explicitly. Set `days` to change the 90-day window. Pass keys as shown in the template, only to the Action step.

The job summary shows the grade, measures, reviewers and a download link. The 14-day artifact contains `report.md`, `assessment.json` and `treemap.svg`. Unzip together to view the map in a Markdown viewer or open the SVG directly. The Action exposes `risk`, `directory` and `artifact-url`. Use `steps.risk.outputs.risk` in a later step if a repository wants a gate. Grades alone do not fail a job.

## PR comments and permissions

The workflow uses `pull_request` with `contents: read` and [`pull-requests: write`](https://docs.github.com/en/rest/issues/comments#create-an-issue-comment). Its final step uses the built-in GitHub token to post the report on the PR. Reruns update the GitHub Actions bot's marked comment. Before writing, the publisher checks the live head and target branch. The template reruns when a PR is retargeted and ignores unrelated edits to its description. Oversized reports keep the score table and top mitigations with a link to the full artifact. The publisher never receives model keys.

To suppress the PR comment set `comment: 'false'` on the Action and remove the write permission. [Fork PRs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request) normally have read-only tokens. Fork and Dependabot runs keep the summary and artifact without posting. A token denied permission to comment produces a warning. Do not switch to [`pull_request_target`](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target) to obtain fork secrets.

The analyzer reads Git objects and does not build the PR or run its tests. Treat results as advisory. The analyzer omits common sensitive paths and files matching likely embedded key patterns, including the test and caller context. Other secrets and sensitive data can still appear in ordinary files. Authorize providers accordingly. Keep provider keys unset for static-only runs or code that must stay inside the runner.
