# Data boundaries

Clawket v4 creates a private SQLite database at
`$XDG_DATA_HOME/clawket-v4/state.sqlite` (default `~/.local/share/clawket-v4/state.sqlite`).
Keep it on a local disk outside the checkout, project, cache and plugin.
All runners for the same project must share one database. The v3 database
is never imported or modified. The [v3 policy](https://github.com/clawket/clawket/blob/v3.3.0/PRIVACY.md)
applies to the prior release.

Clawket stores the project path, task and input fingerprints, process identifiers,
progress, verification fingerprints and reported token counts. It does not store
raw conversations, file contents, screenshots or verifier output in SQLite.
Your task and check files remain on disk. The runner uses temporary files for
child output. Treat the local machine and trusted check scripts as privileged.

Every step sends the goal, current instruction, step number and contents of all
approved files to the selected host. Its provider, authentication, retention,
billing and administrative settings apply. Do not include secrets. This is not
an offline model or a security boundary against a malicious local user.
Inspect proposals and changes before publishing them. No code is committed by
the runner.
