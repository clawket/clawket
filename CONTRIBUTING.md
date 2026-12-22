# Contributing to v4

Read the [design](docs/v4-session-handoff.md) and the [code of conduct](CODE_OF_CONDUCT.md).
Create a separate task worktree and branch from `release/v4.0.0`. Target that
release branch with the task PR. Keep v3 maintenance separate.

Check the diff and local links for documentation changes. Run
`python3 tests/test_design.py` to replay the [session rules](docs/v4-session-handoff.md). For executable changes,
test the affected user behavior through the real entry point. Include a denial or
failure case and a recovery case when access or session ownership changes.
Run fixtures in isolated storage. Report which hosts were exercised and any
untested assumptions. Preserve required checks and independent review.

Follow [the release process](RELEASING.md) for promotion.
