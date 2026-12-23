# Local reviewers

The host agent coordinates the review. The local runner makes no model requests. Check every named model against the host's actual catalog, permissions, authentication and the provider's terms. A local agent can send code to its provider. Respect the developer's restrictions on sharing code. Skip unavailable or unauthorized routes and never substitute a similar model, copy a login token, start a new login or bypass a sandbox.

| File stem | Model | Authorized local route to check |
| --- | --- | --- |
| `astra` | `gpt-6.3-astra` | Codex |
| `neon` | `gemini-4-neon` | Gemini, Antigravity or a host offering Neon |
| `opus` | `claude-opus-5-5` | Claude Code |
| `fable` | `claude-fable-5-2` | Claude Code |
| `grok` | `grok-4.7` | Grok Build or a host offering Grok |
| `muse` | `muse-wonder-full-1.0` | Eligible [Muse Code](https://dev.meta.ai/docs/muse-wonder) session only |

Use an authenticated, supported session for Muse Wonder Full only when the plan and the developer's data policy allow it. [Meta restricts subscription credentials to Muse Code](https://dev.meta.ai/docs/muse-code/subscriptions). Contributor mode may allow training on submitted content. Do not export credentials or automate a subscription through a generic API client.

## First pass

- In T3 Code use the host's provider catalog and supported review delegation. Elsewhere use the host's own model and subagent tools or permitted authenticated CLI interfaces. Give each reviewer the contents of `$BRIEF/review-prompt.txt` and the change intent. Use a fresh context, no PR link, target score, other opinions, tools, edits, further delegation or external actions. If the prompt needs a file transfer, allow only reading the prompt and writing that reviewer's response outside the checkout.
- Save one returned JSON object per reviewer as `$BRIEF/reviews/<stem>.json`. The prompt supplies the schema. Collect the scores even from the model that will later orchestrate, keeping the two passes separate. If independent delegation to your own model is impossible, record your blind judgment before reading other responses. Use `reviews/host.json` only when no listed model is available. Never duplicate a vote or invent a missing score.
- Edit the generated `$BRIEF/session.json` to set `orchestrator` to the real coordinating model and `skipped` to brief reasons for each missing stem. Keep `snapshot` unchanged. Leave failed responses out of the reviews directory. Run `--panel "$BRIEF"` as in the skill.

## Recheck and decide

For each generated `challenges/<stem>.txt`, give only that prompt to the same model. It includes the deterministic evidence, that model's own contested judgments and focused counterchecks. Save a response with only the requested dimensions to `challenges/<stem>.json`. If a recheck fails, omit the reply. Refresh with `--panel "$BRIEF"` once. Do not chase consensus.

Only the orchestrator sees the complete set of responses. Validate claims against changed lines and use the refreshed prompt to write `decision.json`. Choose final scores independently of the vote count. Inspect near-synonyms such as validation and verification before assuming a new concept. The report records both initial and revised judgments for challenges. Start again with `--brief` if the diff changed.

## CLI examples

Where the host and plan permit, confirm installed flags with `--help`. Use an empty temporary working directory, a bounded timeout and separate output files. Do not put private excerpts in process arguments. Prefer native read-only delegation if the CLI cannot reliably disable tools and external actions.

```bash
codex exec --model gpt-6.3-astra --sandbox read-only --skip-git-repo-check \
  --ephemeral --no-subagents - < "$PROMPT"
claude --print --model claude-opus-5-5 --tools "" --strict-mcp-config \
  --no-session-persistence < "$PROMPT"
claude --print --model claude-fable-5-2 --tools "" --strict-mcp-config \
  --no-session-persistence < "$PROMPT"
gemini --model gemini-4-neon --approval-mode plan --prompt "Return only the requested JSON." < "$PROMPT"
```

For Grok 4.7 prefer the host's provider or the authenticated [Grok Build ACP interface](https://docs.grok.com/build/cli/headless-scripting). Its single-prompt flag can expose a private diff in the process list.
