# GitHub Actions setup

From the consumer checkout, run the installed skill's `scripts/install-action` once. It writes [the workflow template](../assets/pr-risk.yml.in) to `.github/workflows/pr-risk.yml` and pins the Action to the current main commit of `seekayel/skills`. Pass a trusted, published 40-character commit SHA as its only argument to pin a particular version. It does not commit, push, or overwrite a workflow. Review the pinned code before giving it credentials. To upgrade, review the new commit and update the pin.

Add only the desired **Actions repository secrets** in the target repo. The template looks only for these dedicated names, so keys used by unrelated jobs do not opt you in. Never paste key values into a prompt, workflow or terminal command. Each configured provider receives bounded diff and source excerpts (including direct callers and dependencies), names, metrics and selected test and CI snippets. During synthesis the orchestrator also receives the other reviewers' structured findings. Provider usage and data policies apply. Use only approved providers for the codebase.

## Configure model access

Start with the static report or add just one preferred orchestrator. For each repository, create separate API keys with access to the selected models and check billing limits. One Anthropic key enables both Claude reviewers if your workspace can use both models.

| Actions repository secret | Create a key | Reviewers |
| --- | --- | --- |
| `PR_RISK_OPENAI_API_KEY` | [OpenAI Platform](https://platform.openai.com/api-keys) · project key with Responses write access | [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) |
| `PR_RISK_GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com/apikey) · choose a Gemini API project | [Gemini 4 Neon](https://docs.cloud.google.com/gemini/platform/models/gemini/4-neon) |
| `PR_RISK_ANTHROPIC_API_KEY` | [Claude Console](https://platform.claude.com/keys/api-keys) · [scope the key to one workspace](https://platform.claude.com/docs/en/get-api-key) | [Claude Opus 5.5 and Claude Fable 5.2](https://platform.claude.com/docs/en/models/overview) |
| `PR_RISK_XAI_API_KEY` | [xAI Console](https://console.x.ai/team/default/api-keys) · inference key with Responses access | [Grok 4.7](https://docs.x.ai/developers/rest-api-reference/inference/responses) |
| `PR_RISK_META_API_KEY` | [Meta Model API](https://dev.meta.ai/docs/authentication) · team API key | Muse Wonder 1.0, only with the additional variable below |

1. In the target repository open **Settings → Secrets and variables → Actions → Secrets → New repository secret**. Enter a name from the table, paste only the key as the value and select **Add secret**. Repeat for each approved provider. [GitHub supplies the token for PR comments](https://docs.github.com/en/actions/concepts/security/github_token).
2. For optional Muse Wonder, use **Variables → New repository variable** on the same page. Set `PR_RISK_MUSE` to `wonder-api`. Keep the API key in Secrets.
3. Open or update a same-repository PR with a harmless change. Check the report's **Reviewers** section for each enabled model and confirm the orchestrator at the top. A passing job can still contain a static or provisional report.

The [GitHub CLI](https://cli.github.com/manual/gh_secret_set) also accepts keys at an interactive prompt. Replace `OWNER/REPO` and the secret name as needed.

```bash
gh secret set PR_RISK_OPENAI_API_KEY --repo OWNER/REPO
gh secret list --repo OWNER/REPO
```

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
