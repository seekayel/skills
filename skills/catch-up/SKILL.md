---
name: catch-up
description: "Get me back into flow on an old thread, or clear it out if the work is no longer needed. Trigger this if the user says 'catch up' or 'catch me up'."
---

# Catch up

I'm coming back to an old thread. Either get me back into flow with as little reading as possible, or clear the work out if nobody needs it anymore.

Half-done work is a queue, and queues cost money while they sit. Drain this one. Finish it, or drop it cleanly.

## What you're allowed to do

Saying "catch up" lets you:

- Close this thread's own PRs, and issues it opened.
- Post the handoff comment on a teammate's PR (see "Drop").
- Rebase this thread's branch and push it with `--force-with-lease`.
- Clean up resources this thread started.
- Settle the thread after a drop.

It doesn't let you merge or close anyone else's PR.

"This thread's" PRs and issues are ones this conversation created or linked. Outside T3 Code, that means the PR for the current branch (`gh pr list --head <branch> --state all`). If you can't tell whether something belongs to this thread, treat it as someone else's.

## 1. Is the work still needed?

Run `git fetch origin`. Check against live GitHub and the current default branch:

- Did our PR already merge or close?
- Does the problem still exist on the default branch? Maybe it got fixed, removed, or made obsolete by newer architecture.
- Is a teammate further along, with a merged fix or an open PR that's ahead of ours?
- Does it still matter enough to spend my attention on?

Choose **Drop** only when the evidence is clear. If the call is borderline, or the work is still needed, choose **Continue**.

## 2A. Drop: close, notify, clean up, settle

1. **Close.** Close this thread's open PRs and any obsolete issues it opened, each with a one-line reason. If you're closing in favor of a teammate's *open* PR, leave the shared issue open so their PR can close it.
2. **Notify.** If you closed in favor of a teammate's open PR, comment on their PR. Say ours (link it) was closed in favor of theirs, and ask them to tell me directly if theirs won't merge.
3. **Clean up.** Stop the processes and resources this task started: dev servers, watchers, tunnels, preview processes, temp databases and branches. Stop each one only by the handle you recorded, like a task ID, a PID whose command line you checked, or a DB or branch name. Never stop things by port, process name, or pattern. Don't touch shared data, anything you have no handle for, or uncommitted files I own. List them in the receipt instead. In T3 Code, call `unwatch_pull_request` if you're watching. Elsewhere, stop any `pr-wait` Monitor by its task ID.
4. **Settle.** If every close and comment worked, post a short receipt. In T3 Code, call `t3_thread_organize` with `settle` as your last tool call. If anything failed, report the blocker and leave the thread unsettled.

## 2B. Continue: modernize, then explain it simply

1. **Modernize.**
   - Look at what changed on the base branch since we diverged. Look for conceptual conflicts like changed APIs, changed invariants, or deleted or moved paths. A clean rebase doesn't prove the implementation still fits.
   - If the goal still holds but the implementation no longer fits, don't push. Put the smallest credible rewrite in the summary.
   - Otherwise rebase onto the freshly fetched base. If the active worktree has uncommitted edits of mine, do it in a disposable worktree. Check the rebase kept the intent with `git range-diff`. Run focused checks for the area the change touches. Push with `--force-with-lease=<branch>:<pre-rebase head SHA>`.
   - If there's no PR yet, rebase a clean local branch onto the latest base. Don't touch uncommitted edits.
2. **Explain it simply.** Leave the thread unsettled. Write a summary I can scan in 15 seconds, with no commit logs and no diff walkthrough:
   - **What this is:** one sentence on the problem and why it still matters.
   - **Where it's at:** the PR or issue link, what's built, whether the rebase worked or it needs a rework, and the live CI and review state.
   - **What's left:** 1–3 bullets on real blockers or remaining work.
   - **Next step:** one concrete action or a single decision, with your recommendation first.

## Comments

Start every GitHub comment you post on my behalf with this note:

```md
> [!NOTE]
> 🤖 **<model> responding on behalf of <user>**

The actual comment starts here.
```

Lead with the point and link what you're referring to. No filler, no canned thanks.
