# Data boundaries

Clawket v4 creates a private SQLite database at
`$XDG_DATA_HOME/clawket-v4/state.sqlite` (default `~/.local/share/clawket-v4/state.sqlite`).
Keep it on a local disk outside the checkout, project, cache and plugin.
All runners for the same project must share one database. The v3 database
is never imported or modified. The [v3 policy](https://github.com/clawket/clawket/blob/v3.3.0/PRIVACY.md)
applies to the prior release.

Clawket stores the project paths, task and input fingerprints, process identifiers,
progress, requested model, execution mode, event timestamps, tool names and
result sizes, verification fingerprints and reported token counts. It does not store
raw conversations, file contents, screenshots or verifier output in SQLite.
Your task and check files remain on disk. The runner uses temporary files for
child output. Treat the local machine and trusted check scripts as privileged.

Optional cmux launch records the workspace and surface IDs. A short-lived
private directory under the data directory carries one launch ticket, including
paths, the approval digest and a fingerprint of selected host settings. No
task text or credentials appear in the terminal startup command. Inspect the
host profile before launching. An account can change within that profile.

Every step sends the goal, current instruction, step number and approved paths.
In tools mode the host also gets the last completed goal and may read any
approved content on demand, including staged edits. A private temporary
directory carries requests and replies for that session. In proposal mode
(the default) the prompt includes every listed file in full.
The selected host's provider, authentication, retention,
billing and administrative settings apply. Do not include secrets. This is not
an offline model or a security boundary against a malicious local user.
Inspect proposals and changes before publishing them. No code is committed by
the runner.
