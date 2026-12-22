# Clawket v4 · local release candidate

[한국어](README.ko.md) · [Data boundaries](PRIVACY.md)

Run a sequence of scoped text changes with Claude Code or Codex from a normal
terminal, including one inside cmux or Orca. One supervisor owns the project.
Each step gets a fresh CLI process, the goal, the step and the approved files.
No previous transcript, dashboard, background daemon or model API client is required.

## Start locally

Use Python 3.11+ on macOS or Linux, a trusted isolated project and an already
authenticated CLI. Run from the directory containing this README. The runner
uses the host account and may consume plan allowance or API credits. Inspect
the files for secrets before approval. The host can request every listed file.

Put this task in a JSON file. Replace both absolute paths. Choose `claude` or
`codex`. The write list permits creating a file in an existing directory.

```json
{
  "root": "/absolute/project",
  "host": "codex",
  "mode": "tools",
  "goal": "Create a short greeting in English",
  "read": [],
  "write": ["greeting.txt"],
  "steps": [{"goal": "Write exactly Hello with a final newline", "check": "/absolute/check.py"}],
  "max_restarts": 0
}
```

A trusted Python check **outside the project** reads the proposed files as
JSON on stdin. Exit successfully and print exactly PASS to accept.

```python
import json, sys
if json.load(sys.stdin)["greeting.txt"] == "Hello\n":
    print("PASS")
```

Checks run locally with your user privileges. Inspect their source. Never
execute generated code from the input. The model cannot select these checks.
A step must change a file and pass its check plus all earlier checks before
the supervisor publishes it. Use distinct milestones. To continue automatically
through three steps set `max_restarts` to 2. It defaults to zero.

Use `"mode": "tools"` for coding. The first prompt lists paths. The host can
search, read ranges, edit an in-memory draft and verify it through four scoped
MCP tools. A failed assertion should exit normally without printing PASS so the
agent can retry within the same session. A crashed check pauses the job.
You may pin a CLI model with `model`. Omitting `mode` selects `proposal`, which
sends the complete files and asks for replacements without tool calls.
Group closely related edits into one step. Starting fresh may cost more on
small tasks. A fresh conversation does not guarantee a provider cache reset.

For work spanning two projects, keep `root` as the primary project and add
`"roots": {"ui": "/absolute/ui"}`. Use paths like `"@ui/view.py"` in the
read or write list and the check's JSON input. All projects must be disjoint
and have approved files. Put the checks and data directory outside them all.
The runner reserves every project in one transaction. Status and cancellation
work from either root. Publication remains atomic per file.

```sh
python3 -m clawket plan /absolute/task.json
python3 -m clawket run /absolute/task.json --approve DIGEST
python3 -m clawket status /absolute/project --brief
```

Read the plan and use its approval digest. A new file version requires a new
digest. At `review`, inspect the diff, run plan again and use
`python3 -m clawket review /absolute/task.json --approve NEW_DIGEST`.
Alternatively supply an independent trusted `review` Python file in the
original task, with the same input and PASS protocol. This automated check
does not replace any required human or repository review.

## Run in a new cmux workspace

```sh
python3 -m clawket run /absolute/task.json --approve DIGEST --terminal cmux
python3 -m clawket status /absolute/project
```

Use `--terminal cmux` with `run` or `resume` for one new unfocused workspace.
The supervisor runs all steps there. The launcher verifies the new workspace
and surface IDs, pins the caller's CLI path and compares host configuration
paths and selected authentication settings. It cannot verify the signed-in
account. A returned job ID confirms reservation. Check status for completion.
If delivery is uncertain, inspect the workspace and status before retrying.
For a normal terminal or Orca, run the command directly without this option.

## Recovery

- At `paused`, inspect the project, plan again and use `resume` in place of
  `run`. Changed inputs invalidate previous progress. A different policy needs
  a new task. Automatic restart credits never refill on resume.
- `python3 -m clawket cancel /absolute/project JOB_ID` requests cancellation.
  Inspect status until the child exits. A completed write is preserved.
- After a crash, verify that no old child is running and inspect files before
  `python3 -m clawket recover /absolute/project JOB_ID --confirm-stopped`.
  Recovery cannot launch a process. Resume separately.
- Use `status /absolute/project --brief` for progress and totals. Add
  `--sessions` instead for each model dispatch, UTC start, duration in seconds,
  tool counts and outcome. With neither flag, status includes all events.
  Manual review does not count as a model call. The model field is the
  requested model or null for the host default.
- Reported input already includes cache. Failed calls with usage count too.
  `missing_reports` counts absent fields, including attempts still running.
  `uncached_input` appears only when every dispatch reports input and cache.
  These are host counters, not a measure of remaining subscription quota.

## Local plugin

In a source checkout run `python3 tools/package.py /absolute/new-market`.
Use a new destination. The generated marketplace contains this runner and the
manage skill. Terminal use above does not require installing over v3.

```sh
claude plugin marketplace add /absolute/new-market
claude plugin install clawket@clawket-v4
codex plugin marketplace add /absolute/new-market
codex plugin add clawket@clawket-v4
```

Choose the commands for your host. Keep v3 and v4 in separate host profiles.
Keep the local marketplace in place. In a fresh session, use `clawket:manage`
to describe the change, allowed files and acceptance checks. Review the task
and trusted scripts before approving. Unmanaged chats receive no work history.
Remove local process, job and workspace IDs before sharing status output.
The skill helps prepare a task. Only the supervisor starts managed children.
Claude receives a pre-tool hook and has its built-in tools disabled. Codex
uses the read-only sandbox and restricted CLI flags with user plugins disabled.
It does not depend on a previously trusted hook. Only the scoped server gets
tool approvals. The supervisor checks ownership, approved inputs and scope
on every call. Only the supervisor can apply verified changes after host exit.

Only UTF-8 regular files are supported (128 paths, 256 KiB per file, 1 MiB
total). No deletes, dot paths, symlinks, hard links, control files or directory
creation. Use one private local data directory and avoid simultaneous external
writers. A batch is checked before publication. Replacement is atomic per
file. Inspect the tree after interrupted writes. No automatic commit or rollback.
