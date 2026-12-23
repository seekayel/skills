# Local reviewers

The agent the developer invoked is the coordinator. The local script makes no model requests. Use the host's permitted delegation or already authenticated, noninteractive CLIs for the following reviewers. Respect the developer's provider restrictions. A local CLI can send code to its own provider. Check authorization before sharing private material, including with a second provider.

| Reviewer | Model to look for | Local route |
| --- | --- | --- |
| Claude Opus 5.5 | `claude-opus-5-5` | Claude Code |
| Claude Fable 5.2 | `claude-fable-5-2` | Claude Code |
| Codex Astra 6.3 | `gpt-6.3-astra` | Codex |
| Gemini 4 Neon | `gemini-4-neon` | Gemini, Antigravity or a host offering Neon |
| Grok 4.7 | `grok-4.7` | Grok or a host offering the model |
| Muse Wonder Full | `muse-wonder-full-1.0` | Muse Code with subscription access |

Use model IDs confirmed by the local catalog. Do not silently substitute similar names. Count the current model once. Skip missing models or a CLI that would require interactive login, new permissions or untrusted tools.

In T3 Code, check `orchestrator_capabilities` and use the supported review delegation for eligible providers. In another host use its own model and subagent tools. Give each reviewer only the prompt file contents, independently. Request one read-only JSON response, no tools, edits, further delegation or external actions. Let the host enforce its limits. Record timeouts and failures without retry loops.

Where the host permits local CLIs, these are example invocations from an empty temporary directory. Confirm the installed flags with `--help`. Use a bounded timeout and a different output file for each model. Do not run them from the untrusted checkout or bypass safety checks.

```bash
codex exec --model gpt-6.3-astra --sandbox read-only --skip-git-repo-check \
  --ephemeral --no-subagents - < "$PROMPT"
claude --print --model claude-opus-5-5 --tools "" --strict-mcp-config \
  --no-session-persistence < "$PROMPT"
claude --print --model claude-fable-5-2 --tools "" --strict-mcp-config \
  --no-session-persistence < "$PROMPT"
gemini --model gemini-4-neon --approval-mode plan --prompt "Return only the requested JSON." < "$PROMPT"
muse exec --model muse-wonder-full-1.0 --max-model-steps 1 --no-session-log --prompt-file "$PROMPT"
```

For Grok 4.7, prefer the host's Grok provider or the authenticated [Grok Build ACP interface](https://docs.grok.com/build/cli/headless-scripting). Its single-prompt flag accepts the prompt as a process argument and can expose a private diff in the process list.

For any other authenticated host, pass the same prompt using its documented read-only review interface. If the local agent cannot delegate, it can still produce the full assessment. Check each claim directly. Preserve credible minority concerns and discard unsupported ones. The host should report who actually reviewed, even when all other reviewers are unavailable.
