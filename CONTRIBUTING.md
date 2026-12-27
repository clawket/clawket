# Contributing to v4

Read the [design](docs/v4-session-handoff.md) and the [code of conduct](CODE_OF_CONDUCT.md).
Start the next `release/vX.Y.Z` branch at the verified main commit. Create a
separate task worktree and branch from that release and target it with the
task PR. Keep v3 maintenance separate.

Check the diff and local links for documentation changes. Run
`./dev tests/test_design.py` to replay the [session rules](docs/v4-session-handoff.md). For executable changes,
test the affected user behavior through the real entry point. Include a denial or
failure case and a recovery case when access or session ownership changes.
Run fixtures in isolated storage. Report which hosts were exercised and any
untested assumptions. Preserve required checks and independent review.

Follow [the release process](RELEASING.md) for promotion.

## Development environment

Run `./dev` first in each checkout. It prints the selected interpreter version
and environment path. Install the stable CPython series in
[.python-version](.python-version) with venv support and make its versioned
executable available on PATH. For example, with uv already installed:

```sh
version=$(cat .python-version)
uv python install "$version"
export PATH="$(dirname "$(uv python find --managed-python "$version")"):$PATH"
./dev
```

The launcher creates or verifies this checkout's `.local/dev-venv` without
pip or system packages. It accepts Python arguments and keeps the current
working directory. No activation is needed. Deactivate other environments
first. If a checkout moved or its Python changed, inspect the reported path
and move the old environment aside before retrying. Never share it between
worktrees. Installed plugins still support Python 3.11+ without this launcher.

## Runtime checks

Run `./dev -m unittest discover -s tests` from the checkout. With the
two CLIs available, set `CLAWKET_TEST_HOSTS=1` on that command. The host test
uses isolated settings and a loopback provider with synthetic replies. It
checks handoff, previously verified output, host tool availability and refusal
of out-of-scope edits without using a live account.

Set `CLAWKET_STRESS=1` for 200 consecutive handoffs per mode using deterministic
child processes, real SQLite and the packaged stdio protocol in tools mode.

Set `CLAWKET_TEST_CMUX=1` on a machine running cmux to test resume with a
synthetic host in a new unfocused workspace. The test closes its own
workspace after checking the job and surface IDs.

Build into a new ignored path using `./dev tools/package.py .local/tmp/market`.
Check each marketplace and plugin in an isolated profile. Never install the
candidate over an active v3 profile for testing.

Set `CLAWKET_TEST_INSTALL=1` to install the generated marketplace into
temporary profiles, compare installed files, run the same loopback scenarios
from the installed package and remove it. Each host runs with a separate home.
The installed test also starts ordinary sessions in two Git worktrees against
the loopback provider. It simulates trust for the verified SessionStart hook
only inside the disposable Codex home. Worktree checks use Git with
`rev-parse --path-format=absolute` and `worktree list --porcelain -z`.
Keep local marketplace directories available for as long as their installations
are in use.
