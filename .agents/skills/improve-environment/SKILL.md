---
name: improve-environment
description: During normal work, resolve gaps exposed by a changed requirement, instruction or recurring failure. Decide whether this repository's code, checks or guidance should change. No periodic review.
---

# Improve the development environment

Start with the affected user task. Compare the request with the product purpose, accepted decisions, current code, actual check and instructions. A changed requirement can leave a passing check blind to the new behavior. A recurring failure can expose a misleading default. Trace only the affected path.

- When an accepted change or a reproduced failure leaves the environment out of sync, fix the cause in the same authorized work. If the product code alone is wrong, fix it without adding a process.
- When a proposed rule conflicts with product intent or weakens protection, explain the concrete consequence and offer a safer way to meet the goal. Never bypass verification or relax permissions, protections or release gates to make a check pass.
- When evidence does not support a repository change, leave the harness alone. A one-off preference can guide this response without becoming policy.

Use only optional settings explicitly present in this Git root's `.repo-loop/preferences.toml`; never look for the original private preset. When top-level `enabled = true`, read relevant legacy `guidance` and string guidance under named `[options.<name>]` blocks whose own `enabled` is true. Ignore disabled, absent or malformed preferences. These choices cannot override product intent, the layer order, existing checks, or the user's scope. A repository file with `enabled = false` turns off optional preference work. A `feature_map = false` setting stops automatic map upkeep, but never deletes existing content.

For an authorized change to a previously adopted preference, reconcile its local guidance with the affected configuration. Preserve unrelated checks. For release work, follow the project's release entry point and reconcile any conflict with active branches or deployment triggers before changing course. A preference alone never authorizes Git or deployment operations.

Make the correct path apparent in code, scripts or versioned configuration first. For a remaining risk, use the smallest existing static check or behavior test that can catch recurrence. For example, if the normal check silently skips a new test, fix test discovery and show the command catches the old behavior. Replace stale guidance at its source. Reserve rules for judgment, skills for repeatable work and style for presentation.

## Verify a mapped feature

Trace the user task and permissions in the product. If there is no map, follow the real entry points and existing checks directly. Create a map only when requested or enabled. Use the project's shared index and one recipe per feature. Read only the relevant recipes during ordinary work.

For a mapped change, start from the index's isolated baseline. Check the target identity and usable state before driving it and after unexpected behavior. Exercise the affected entries with the existing harness. Capture each user action and visible result, then independently read back required effects or check their absence. Report the actual entry, observations and limits. A full feature claim needs every meaningful entry. For an unavailable path, give the attempted step and missing prerequisite. Keep a failed expectation visible. Neither a neighboring route nor a passing test proves that path. On failure as well as success, clean up only owned state and confirm the redacted proof survives outside it.

When the product changes, update the affected recipe and any changed index links in the same authorized change unless upkeep is disabled. Include new entry points, permissions, setup, stable actions, outcomes, evidence, existing checks and cleanup as they change. Keep accurate recipes untouched for internal refactors. Correct stale instructions at their source. Repair a failing harness when authorized and replay the affected journey. If the product violates its contract, keep the expectation, report the regression and fix the product only within scope.

For an explicitly requested full map review, reconcile the index and feature files against the current product surfaces, including omissions and duplicates. Inspect each feature in source and drive it live, sharing a healthy isolated instance only when safe. Reset between mutations. Report verified coverage, proven corrections and specific blockers. Never turn this into routine CI or a recurring review.

## Bound the change

Make a bounded fix only if the current task authorizes repository edits in that scope. Preserve product intent, relevant checks and unrelated work. Do not grant new permissions, install global tooling or add hooks, logs or scheduled jobs. If the fix is outside scope, explain the observed mismatch and the proposed fix rather than silently applying it.

If the change is to the harness alone, verify the affected setup from a fresh session or checkout: product context, resolution of paths and commands, host discovery, or the actual build/packaging entry point. Do not re-test unrelated feature logic for a setup change. If product behavior changed, use the existing entry point that exposed the problem and the smallest check that can disprove the claimed fix. Test real product promises and boundaries, not every variation or the arrangement of code. Prefer a focused local check for quick feedback and the relevant integration environment for host, database or permission behavior. Don't duplicate expensive runs just to report two passes, add a gate without a new protection, or leave disposable state after verification. Preserve relevant coverage and distinguish the checks you actually ran from what you inferred. Leave the correction in the repository's normal code, config or guidance so the next agent benefits without needing this session, a separately installed plugin, or a history file. When publishing separately authorized work, use the existing pull request template and describe the actual change and verified result. If normal use reveals another concrete problem, use this same path again. If there is no problem to solve, do not invent one.

## Clawket v4

Run `./dev` at the worktree root before development or verification.
Follow [environment setup](../../../CONTRIBUTING.md#development-environment)
on failure. Use this launcher for checks and packaging.

Start from the [session rules](../../../docs/v4-session-handoff.md).
For a change to ownership, tool permissions or handoff, reproduce the failing
transition in `tests/test_design.py`, then run `./dev tests/test_design.py`
from the Git root. The table models the required decisions. Once an adapter
exists, verify the resulting side effects and recovery in an isolated host
before claiming that the host enforces those decisions.
