# Clawket v4 · development preview

[한국어](README.ko.md) · [Data boundaries](PRIVACY.md)

Run a sequence of scoped text changes with Claude Code or Codex from a normal
terminal, including one inside cmux or Orca. One supervisor owns the project.
Each step gets a fresh CLI process, the goal, the step and the approved files.
No previous transcript, dashboard, background daemon or model API client is required.

## Start locally

Use Python 3.11+ on macOS or Linux, a trusted isolated project and an already
authenticated CLI. Run from the directory containing this README. The runner
uses the host account and may consume plan allowance or API credits. Inspect
the files for secrets before approval. Every listed file goes to the host.

Put this task in a JSON file. Replace both absolute paths. Choose `claude` or
`codex`. The write list permits creating a file in an existing directory.

```json
{
  "root": "/absolute/project",
  "host": "codex",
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

```sh
python3 -m clawket plan /absolute/task.json
python3 -m clawket run /absolute/task.json --approve DIGEST
python3 -m clawket status /absolute/project
```

Read the plan and use its approval digest. A new file version requires a new
digest. At `review`, inspect the diff, run plan again and use
`python3 -m clawket review /absolute/task.json --approve NEW_DIGEST`.
Alternatively supply an independent trusted `review` Python file in the
original task, with the same input and PASS protocol. This automated check
does not replace any required human or repository review.

## Recovery

- At `paused`, inspect the project, plan again and use `resume` in place of
  `run`. Changed inputs invalidate previous progress. A different policy needs
  a new task. Automatic restart credits never refill on resume.
- `python3 -m clawket cancel /absolute/project JOB_ID` requests cancellation.
  Inspect status until the child exits. A completed write is preserved.
- After a crash, verify that no old child is running and inspect files before
  `python3 -m clawket recover /absolute/project JOB_ID --confirm-stopped`.
  Recovery cannot launch a process. Resume separately.
- Status shows reported input (including cache), cached input and output.
  Failed or incomplete CLI responses may provide no counts.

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
The skill helps prepare a task. Only the supervisor starts managed children.
Claude receives explicit deny hooks and disabled tools. The Codex child uses
read-only, restricted CLI flags with user plugins disabled. It does not rely
on a previously trusted hook. Both return proposed text only. A host that
cannot honor the isolation requirements must not be used.

Only UTF-8 regular files are supported (128 paths, 256 KiB per file, 1 MiB
total). No deletes, dot paths, symlinks, hard links, control files or directory
creation. Use one private local data directory and avoid simultaneous external
writers. A batch is checked before publication. Replacement is atomic per
file. Inspect the tree after interrupted writes. No automatic commit or rollback.
