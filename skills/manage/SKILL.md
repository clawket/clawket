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

Show the human these terminal commands with the actual plugin root and task
path quoted. Leave DIGEST for them to fill in after reviewing the plan.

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
