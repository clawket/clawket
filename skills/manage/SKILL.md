---
name: manage
description: Prepare a Clawket v4 task for a human to inspect and launch from a terminal. Use when asked to manage scoped changes with sequential Claude Code or Codex sessions.
---

# Prepare a managed task

Find the installed plugin root two directories above this skill's SKILL.md.
Resolve symlinks first. Check that the root contains `clawket/__main__.py`
and use the task format in its README. If the installation is incomplete,
report the missing runner and stop.

Use an absolute project root and an absolute task file path. Explain the
files shared with the chosen host, permitted edits, verification commands and
handoff budget. Exclude secrets and unrelated files. Never expand the scope
of an existing approval.

Prefer `"mode": "tools"` for scoped search, partial reads, edits and verification.
Omitting the mode sends all approved contents in a single proposal prompt.
Keep a simple change in one step. When ordering matters, specify an explicit
`write` subset on every step. Put lasting constraints in checks. For related
steps use `"handoff": false` on a non-final tools step to continue after its
check in the same draft. Count only actual fresh-session boundaries towards
`max_restarts`. Default to zero. Explain the extra cost of a fresh session.
For an independent handoff, include only a short decision, reason and any
pending item in the preceding step's `note`. Avoid repeating the task list.

Explain optional data sharing before proposing it. Use approved checks for
numeric failure details. Add project evidence only for work that needs it.
Images and private recovery copies require separate opt-ins in the task.
On interrupted publication, have the user inspect status and the resolution
preview. Never approve restoration or disposal of a backup for the user.

Show the human these terminal commands with the actual plugin root and task
path quoted. Leave DIGEST for them to fill in after reviewing the plan.
For a new cmux workspace, append `--terminal cmux` to run or resume. A returned
job ID confirms acceptance. Use `status PROJECT --brief` to check the outcome,
and `status PROJECT --sessions` for token comparisons. Avoid replaying the full
event log at session start. For other
terminals, including Orca, use the foreground command.

```sh
cd "/path/to/clawket"
python3 -m clawket plan "/path/to/TASK.json"
python3 -m clawket run "/path/to/TASK.json" --approve DIGEST
```

Only the human can approve and launch. Do not issue approvals, inject text
into a terminal, modify execution state, or change global host settings.
If the task changes, have the human inspect a new plan before launch.

For manual review, have the human inspect the changed files, rerun the plan
to obtain the updated digest and, only if satisfied, run
`python3 -m clawket review "/path/to/TASK.json" --approve DIGEST`.
