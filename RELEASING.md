# Releasing Clawket

The v4 development preview is for local testing only. The v3 installer and main-push
release workflow assumed component bundles that v4 no longer ships.
The v3 workflow on the current main branch remains live.

Build a new local marketplace with `python3 tools/package.py DESTINATION`.
Run the offline host checks described in [CONTRIBUTING.md](CONTRIBUTING.md).
Before promotion, validate the candidate package on both hosts. Verify installation, upgrades, data isolation, denied operations,
handoff, interruption and rollback on the integrated candidate. Require
independent review and a release mechanism that publishes only the verified
revision. Revalidate if the base or candidate changes.

Promote the verified release branch to main only with explicit approval.
Compare the promoted tree to the candidate before tagging. Publish v4.0.0
from the promoted commit, verify artifact provenance and preserve published
tags. Keep v3.3.0 available for rollback.
