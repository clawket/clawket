# Data boundaries

Clawket v4 creates a private SQLite database at
`$XDG_DATA_HOME/clawket-v4/state.sqlite` (default `~/.local/share/clawket-v4/state.sqlite`).
Keep it on a local disk outside the checkout, project, cache and plugin.
All runners for the same project must share one database. The v3 database
is never imported or modified. The [v3 policy](https://github.com/clawket/clawket/blob/v3.3.0/PRIVACY.md)
applies to the prior release.

Since v4.1, an approved task can include a `history` object. Its display
title, short goal and optional milestone labels are stored as plain text
when the job is reserved. The manage skill proposes these fields for new
tasks. Inspect them before approval. Omit the object to keep only operational
records on file-based tasks. The runner never copies execution instructions into this table.
The display fields do not enter child prompts, ordinary status output or tool
replies. A history query returns them to its caller. If you ask a host agent
to look them up, the selected results can enter that host's context.

History remains on disk across task completion, cancellation and plugin
upgrades. There is no automatic expiry. Hosts and accounts using the same
local data directory share the database. Project selection filters results
and does not isolate accounts. `history --all` can include private project
paths and data from different accounts. Keep the database, exports and any
backups private. Earlier jobs have no display text to reconstruct.

Clawket stores the project paths, task and input fingerprints, process identifiers,
progress, requested model, execution mode, event timestamps, tool names and
result sizes, verification fingerprints and reported token counts. It does not store
raw conversations, project file snapshots, screenshots or raw verifier output
in SQLite. The runner does not remove your task and check files. The runner uses temporary files for
child output. Treat the local machine and trusted check scripts as privileged.

## SQLite worktree handoff

Approving `"worktrees": true` also retains the complete task specification
(including instructions, paths and optional history), check, evidence and
review source, verified decision notes including any extracted from approved
files, Git directory identities, branches and PR numbers in plain text.
This applies even if you omit history. These records have no automatic expiry.
Deleting import files or a checkout does not erase them. Keep credentials out
of scripts and notes. Treat the database as trusted executable input.
`handoff JOB_ID` and `plan --job JOB_ID` can reveal private task details.

Dedicate that checkout to the task. Every new top-level chat of the selected
host started at the exact active root and branch can receive the same short
checkpoint while paused or awaiting review. The host may retain it. This
includes the job ID, binding number, progress, goal and step excerpts,
current write paths and the most recent verified note. The hook does not
return source, display history, raw events or file snapshots. It cannot infer
the intent of a future prompt or distinguish accounts sharing local data.
Use a different checkout for unrelated work. File-based tasks keep their
existing storage and startup behavior.

## Other operational records

Registering a delegation stores its terms as plain text: project paths,
the goal, allowed path entries, check paths with fingerprints, limits and
expiry. They remain after expiry or revocation and never enter child prompts.

During publication the database also holds relative file names, before and
after fingerprints, temporary file names and filesystem identities. An
interrupted publication keeps this record until it is resolved. By default
no recovery copy is saved. With `"backup": true` Clawket stores the affected
original texts, including uncommitted changes, in a private file next to the
database (mode 0600). After a successful publication or resolution the file
is removed. Interrupted cleanup retries on the next database open. This does
not guarantee secure erasure. A restore preview prints the local diff. Treat
it as source code and keep it out of shared logs.

Replacement and restoration stage contents in private directories next to
the targets. Before writing bytes the runner records the temporary directory
and file identities. After a crash, confirm stopped processes and use
`recover` to clean matching staging files. Do not share the checkout while
a job is active or recovery remains pending.

Optional cmux launch records the workspace and surface IDs. A short-lived
private directory under the data directory carries one launch ticket, including
paths, the approval digest and a fingerprint of selected host settings. No
task text or credentials appear in the terminal startup command. Inspect the
host profile before launching. An account can change within that profile.

Each step sends the current instruction, step number and approved paths.
The host receives the task goal, the last verified goal excerpt, fingerprints
of the preceding check and its inputs, and any approved handoff note. A note
file must itself be an approved input. In tools mode the host may read any
approved content on demand, including staged edits. A private temporary
directory carries requests and replies for that session. In proposal mode
(the default) the prompt includes every listed file in full.

In tools mode a trusted check can expose a structured failure with a rule
identifier, approved file name, line, unit and numeric or boolean values.
An optional evidence script shares named measurements and, only with
`image: true`, a PNG preview with the host. Review all such scripts before
approval. Use only public labels and measurements, crop unrelated material
and strip image metadata at the source. Images can contain sensitive data.
Clawket keeps fingerprints and comparison outcomes in SQLite. Check and
renderer processes run with the user's OS permissions in a temporary working
directory. Keep any required OS isolation and independent review in place.

The selected host's provider, authentication, retention,
billing and administrative settings apply. Do not include secrets. This is not
an offline model or a security boundary against a malicious local user.
Inspect proposals and changes before publishing them. No code is committed by
the runner.

## Interactive checkpoints

Launching through interactive.py opts a fresh session into local storage.
The startup hook records the project path, branch, host, time and hashes of
launch, session and scope identifiers in interactive_sessions. Only an explicit
checkpoint after a successful command adds result, decision, pending work and
time to interactive_checkpoints. These plaintext records persist until removed
with the database. Clawket does not capture transcripts, images, command lines
or check output here. Keep secrets out of summaries.

The latest saved summary and time enter the next opted-in startup context
for the same host, profile path, Git worktree, branch and starting directory.
The host may send this context to its provider. A newer registration supersedes
older writers in that scope. This is cooperative tracking within one OS account.
It grants no rights and cannot isolate processes sharing the account or verify
the truth of a summary. Host permissions and logging policies still apply.
