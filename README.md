# Clawket v4

[한국어](README.ko.md) · [Data boundaries](PRIVACY.md)

Run a sequence of scoped text changes with Claude Code or Codex from a normal
terminal, including one inside cmux or Orca. One supervisor owns the project.
Use a single session for related checks or start a fresh CLI at a verified boundary.
No previous transcript, dashboard, background daemon or model API client is required.

[Install or upgrade the plugin](#install-or-upgrade) to prepare a task in your host.
The runner also works from a checkout or the unpacked release.
## Interactive checkpoints

From a Git branch, use the installed plugin directory in the command below.
Read the [storage and sharing terms](PRIVACY.md#interactive-checkpoints) first.
The trusted startup hook must run. The manage skill explains status and saving.
Native tools remain available. Managed task controls do not apply.

```sh
python3 -I -B /path/to/plugin/clawket/interactive.py launch codex
python3 -I -B /path/to/plugin/clawket/interactive.py launch claude
```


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
  "history": {
    "title": "English greeting",
    "goal": "Prepare a one-line greeting for the example",
    "milestones": ["Greeting and final newline verified"]
  },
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
A step must change a file and pass its check plus all earlier checks. Each
automatic switch to a fresh session uses one `max_restarts` credit. The
default budget is zero.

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

## Step permissions and sessions

For ordered work, replace `goal`, `history`, `write` and `steps` in the example above.
These two checks run in a single tools session. The style file stays locked
until the frame passes its check.

```json
{
  "goal": "Fit the frame before applying the style",
  "history": {
    "title": "Frame and style",
    "goal": "Align the layout with the reference",
    "milestones": ["Frame spacing verified", "Style verified against the frame"]
  },
  "write": ["frame.json", "style.json"],
  "steps": [
    {"goal": "Fit the frame", "write": ["frame.json"], "check": "/absolute/frame.py",
     "handoff": false, "note": {"decision": "Keep 8px spacing", "reason": "Match the reference"}},
    {"goal": "Apply the style", "write": ["style.json"], "check": "/absolute/style.py"}
  ]
}
```

If any step has a write list, give each step a nonempty subset of the task's
write list. Omitting all step lists preserves task-wide permissions. The host
can still read all approved files. Checks describe lasting invariants.

Set `"handoff": false` on a non-final tools step to advance within the current
draft. On success, `verify` returns `next` with a new goal and write list.
Only a final PASS for this group allows READY. Until the host exits, no file
in the group is published. On interruption resume from the first step in the
group. By default each step gets a fresh session. Proposal mode always uses
this default.

The next step gets the preceding goal excerpt, check and input fingerprints
and an optional `note`. Supply a short `decision`, `reason` and optionally
`pending`, each on one line up to 240 characters. Alternatively set `note`
to an approved relative file containing the same JSON object. This lets the
preceding step document a decision as part of its verified changes.

## Feedback and project evidence

A check can exit normally with a single failure object. Use a short public
identifier for the rule and unit, an approved path, and numeric or boolean
values. The host receives only recognized fields and a suggested action.

```json
{"status":"FAIL","rule":"spacing","path":"frame.json","line":2,"expected":8,"actual":4,"unit":"px"}
```

Verifying an unchanged failed draft again or failing the same check, rule
and path three times in one step pauses the job with `repeated_failure`.
Inspect the cause before resuming.

Only when needed, add `"evidence": {"script": "/absolute/studio.py", "image": true}`
to a tools step. This trusted script outside the projects receives the same
candidate JSON after all current checks pass. Print an object such as
`{"metrics":{"error":2,"gap_px":8}}` with 1–24 named numbers or booleans.
Only with explicit image permission may it also include a `png` field with
one Base64 PNG up to 512 KiB and 2048 pixels per dimension. Use 8-bit
non-interlaced grayscale or RGB with an optional alpha channel. Strip unrelated
content and metadata. These results go to the host. Use the check to enforce
any required thresholds.

## Run and review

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

## Approve bounded work in advance

When an agent prepares the tasks for work you already agreed on, approve one
delegation instead of every plan. The agent can then start and resume tasks
that stay inside it.

```json
{
  "root": "/absolute/project",
  "goal": "Add the greeting screen",
  "hosts": ["claude"],
  "write": ["src/greeting/"],
  "read": ["src/shared/"],
  "required": ["src/greeting/view.tsx"],
  "checks": ["/absolute/check.py"],
  "review": "/absolute/review.py",
  "max_runs": 3,
  "max_restarts": 2,
  "expires_hours": 24
}
```

```sh
python3 -m clawket delegate /absolute/grant.json
python3 -m clawket delegate /absolute/grant.json --approve DIGEST
python3 -m clawket run /absolute/task.json --delegated ID
python3 -m clawket revoke /absolute/project ID
```

The first command previews the terms. A trailing slash covers a folder, other
entries name one file. Write paths are readable too. Every start is checked
against the stored terms. A task outside them, a changed check, an expired
delegation or one without runs left is refused before a model starts. Each
start or resume spends one run. Expiry and revocation prevent new starts. Use
`cancel` to stop a running job. The same approval cannot be registered twice.

Every delegated task must include each file named in `required`. The finished
draft must pass all agreed `checks`, even those its steps do not name, and the
agreed `review` script, so it finishes without manual
review. Checks only see the files a task lists. Put each file they depend on
in `required`. List scripts used for step evidence in a separate `"evidence"` array. Add
`"allow": ["backup", "history", "image"]` only for the
options you accept, and `"models"` to permit named models. Recovery,
`resolve` and manual `review` always need the person.

You no longer see each plan before it runs. Clawket checks scope, not intent,
and cannot tell who typed an approval in a terminal. Only delegate to an agent
that you trust to register the terms you agreed to.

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
- `metrics.prefilter` counts rejected drafts over tested drafts, excluding
  rechecks and final review. `convergence` compares consecutive absolute errors
  within a step for the same numeric rule, target and location or the renderer's
  `metrics.error`. Rates without observations are null. `tokens_to_pass` adds
  reported input and output across all attempts only after completion and
  only with complete input and output reporting.

### Continue one goal across PRs

Have the development session prepare a dedicated Git worktree and include
`"worktrees": true` in the initial task. Review [what SQLite retains](PRIVACY.md)
and approve with the regular plan and run commands. Use `"pause": true` on
the last step of an intermediate PR to stop after publication, even with
automatic restarts left. Keep `handoff` enabled on that step. Other session
switches can happen in place. Existing path-specific delegations cannot
enable this mode.

The development session handles authorized Git operations and binding.
Clawket never creates branches, transfers files or opens PRs. The next
checkout must belong to the same local repository and reproduce every
approved input at the checkpoint, including untracked files. Extra project
roots stay fixed. Once reserved, the task and verifier files can disappear.
After preserving the checkpoint in Git or otherwise, the old worktree may
also be removed. The common Git directory must survive.

```sh
python3 -m clawket handoff JOB_ID
python3 -m clawket bind JOB_ID /absolute/next --binding 1 --pr 41
python3 -m clawket plan --job JOB_ID
python3 -m clawket resume --job JOB_ID --approve DIGEST
```

Here 1 is the current binding number and 41 identifies its outgoing PR.
Omit the path to record only a PR, including the final one. Omit `--pr` if
unknown. Binding requires an idle paused job, leaves its budget intact and
starts no process. On failure inspect `handoff JOB_ID` and the target files.
Only resume with approval for the current digest. At manual review inspect
the result and use `plan --job JOB_ID` again before
`review --job JOB_ID --approve DIGEST`.

With installed, trusted hooks, a new Claude Code or Codex chat in the exact
dedicated root on the selected host automatically receives a short checkpoint
while paused or awaiting review. No copy or restore command is needed.
Keep unrelated chats outside that worktree. A changed branch, changed inputs,
busy job or unavailable hook gives no context. Clawket never changes hook trust.

### Look up earlier work

When preparing a new task, `clawket:manage` proposes a short local record.
Review the optional `history` block before approving. Use a single line for
each field. The title allows 120 characters and the short goal allows 320.
Milestone labels are optional. If present, supply one per step, up to 160
characters each. Omit the block to skip display text. See
[data boundaries](PRIVACY.md) before storing sensitive information.

```sh
python3 -m clawket history /absolute/project
python3 -m clawket history /absolute/project --job JOB_ID
python3 -m clawket history /absolute/project --before JOB_ID --limit 10
python3 -m clawket history --all
```

The command returns a JSON list, newest job first. It defaults to the current
directory and ten jobs. Specify a primary or linked project and a limit of
1 to 100. Use the last ID as the next page cursor. A single job includes
session usage and milestones that reached disk. Summaries use the recorded
state, verified progress and review outcome. Interrupted writes still require
inspection. History never launches a model or injects old records at startup.
All projects in this local database are visible with `--all`.

### Interrupted file replacements

By default Clawket records file fingerprints and identities. Opt in to a
private recovery copy of the affected originals with top-level `"backup": true`
before approval. Successful publication or explicit resolution removes it.

If status includes `publication`, inspect the file states. Run `recover` first
after a crash. The runner blocks overlapping work and normal cancellation
while publication is unresolved. For an approved backup, preview the diff
and then, only if satisfied, approve that exact choice.

```sh
python3 -m clawket resolve /absolute/project JOB_ID --restore
python3 -m clawket resolve /absolute/project JOB_ID --restore --approve DIGEST
```

Restore skips original files, reverts matching replacements and removes only
matching creations. A conflict or unreadable target stops restoration. Inspect
and plan again before resuming. Without a backup, or to preserve current
files, finish any manual reconciliation and use `--keep` in both commands.
Approving the keep preview closes the job and discards any recovery copy.

## Install or upgrade

**Upgrading from v4.2** keeps existing jobs and delegations. Finish worktree jobs before rolling back. To return to v4.2, install the verified v4.2.0 marketplace ZIP as described below in a separate profile. Older clients cannot resume SQLite worktree jobs.

**Upgrading from v4.0** keeps the existing database. Earlier jobs remain
queryable with null titles and goals. Finish active work before switching
versions. v4.0 cannot parse a task with a `history` block. Keep v4.1 or later
available to resume or review those tasks. Earlier versions ignore
delegations, which need v4.2.

For a new installation, run the two lines for your host.

```sh
claude plugin marketplace add clawket/clawket
claude plugin install clawket@clawket

codex plugin marketplace add clawket/clawket
codex plugin add clawket@clawket
```

**Upgrading from v3 on Claude Code** replaces the task board and daemon plugin.
Finish active work, close old sessions and back up the v3 database first.
If the old CLI is installed, stop the daemon with `clawket daemon stop`.
Run `claude plugin marketplace update clawket` then
`claude plugin update clawket@clawket`. Start a fresh session.
v4 keeps its own [database](PRIVACY.md) and does not import or run v3 tasks.
To restore the previous plugin, install the [v3.3.0 checkout](https://github.com/clawket/clawket/tree/v3.3.0)
as a local marketplace in a separate profile. Never run both on the same project.

For a pinned, minimal installation download the marketplace ZIP, `provenance.json`
and `SHA256SUMS` from [Releases](https://github.com/clawket/clawket/releases).
Verify with `shasum -a 256 -c SHA256SUMS` before extracting. In the commands
above replace `clawket/clawket` with the absolute path to the extracted
marketplace. Keep it in place. The standalone runner is in `plugins/clawket`.
Source builds use `python3 tools/package.py /absolute/new-market`.
If you tested an earlier `clawket-v4` marketplace, remove that preview plugin
first to avoid loading the skill twice.

In a fresh session, use `clawket:manage`
to describe the change, allowed files and acceptance checks. Review the task
and trusted scripts before approving. Display history is excluded from startup context.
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
