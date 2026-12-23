# skills

Skills for coding agents.

## Install

Installs every skill globally for Claude Code and Codex, after you confirm the list, via the [skills CLI](https://github.com/vercel-labs/skills):

```bash
npx skills add seekayel/skills --skill '*' -a claude-code -a codex -g
```

To pick specific skills, drop `--skill '*'` and choose interactively, or pass a name: `--skill unslop`.

## Skills

- **unslop**: cuts AI tells from writing and rewrites it in a direct, conversational voice. Adapted from [cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack/skills/unslop).
- **research-plan-implement**: a research, plan, then implement workflow for code changes.
- **code-review**: reviews uncommitted changes or a branch diff using the `codex` CLI.
- **[pr-risk](skills/pr-risk/SKILL.md)** rates a PR or local change **trivial, low, medium or high**, explains what green CI could miss, and maps edits across the repository. Runs locally or as a [GitHub Action](skills/pr-risk/action.yml).
- **council** ("council"): reviews a change with Claude Opus 5.6 and GPT-6.3 Astra, plus Claude Fable 5.2 and Gemini 4 Neon (via Gemini, Antigravity, or Grok Build/Cursor) when they're available, and Muse and Grok when they're authenticated. Loops until the seats agree. Every seat reviews blind. It never sees the target score or the other reviews.
- **tenth-man** ("10th man"): runs `council` and adds a rebel on Claude Opus 5.6 or GPT-6.3 Astra. The rebel reads every other review and argues they're all wrong, the way Israeli military intelligence has used a "tenth man" since 1973. Install it with `council`.
- **full-send** ("full send"): takes a change to a merged PR with nobody watching. It proves the change, gets a council review, files the PR, watches it, answers review bots, and merges. Uses `council`, so install both.

- **catch-up** ("catch up", "catch me up"): returns to an old thread and checks whether the work is still needed. If it isn't, it closes the thread's own PRs, tells a teammate whose PR replaced ours, cleans up, and settles. If it is, it rebases, checks the result, and gives you a 15-second summary with the next step.

`council`, `full-send`, and `catch-up` are adapted from [t3dotgg/tstack](https://github.com/t3dotgg/tstack). They use [T3 Code](https://github.com/pingdotgg/t3code) tools when they're available, and fall back to native subagents and the bundled `pr-wait` script (needs `python3` and an authenticated `gh`) when they're not.

## PR risk

Ask your coding agent to **“Install `pr-risk` from `seekayel/skills` for yourself, add its GitHub Actions workflow to this repo and assess my branch.”** For local reviews only, omit the workflow request.

```bash
npx skills add seekayel/skills --skill pr-risk -a claude-code -a codex -g
```

The current agent coordinates the local assessment. Each authorized, available reviewer independently scores all seven dimensions from 0 to 10 and proposes a remediation for each. The orchestrator checks large disagreements and assigns final grades. A PR review posts the score table and one to five prioritized mitigations as a comment. Local branch reviews stay local. No repository secrets are needed. To run just the static checks from this checkout, use Git, Bash and Python 3.9+ with `venv`. The first run caches pinned dependencies.

```bash
skills/pr-risk/scripts/pr-risk --repo /path/to/project --base origin/main --head HEAD
```

For uncommitted changes use `--base HEAD` and omit `--head`. The runner prints the report path. Open the adjacent `treemap.svg` and `assessment.json` for the map and full measures.

For CI the agent runs the installed skill's `scripts/install-action` in the target checkout. Review and commit the generated workflow, then add the desired [provider secrets](skills/pr-risk/references/github.md). Each enabled provider receives excerpts from the change and relevant checks. Without keys the same workflow produces a static report. The Action updates one PR comment when permitted and publishes a job summary, a downloadable bundle and a `risk` output. See [how the grade is calculated](skills/pr-risk/references/measures.md).

## Claude Code plugins

`research-plan-implement` uses three sub-agents (`codebase-locator`, `codebase-analyzer`, `pattern-finder`). The skills CLI doesn't install agents, so to get them, install it as a Claude Code plugin instead:

```
/plugin marketplace add seekayel/skills
/plugin install research-plan-implement-plugin@agent-skills-marketplace
```

## License

MIT
