# Releasing Clawket

The v4 marketplaces use the same `clawket@clawket` identity on Claude Code
and Codex. Publishing main changes what users receive when they refresh
the Git marketplace. The old component workflow no longer runs.

1. Prepare both plugin manifests and the Claude marketplace version together.
   Document breaking changes, installation, data isolation and rollback.
2. Run the [runtime and installation checks](CONTRIBUTING.md) with both
   CLIs, including denial, interruption, recovery and sequential handoffs.
   In disposable profiles install the previous release, refresh the marketplace
   to the candidate, verify the new version and reinstall the pinned previous
   release. Never use a live database as an upgrade fixture.
3. Require successful CI, independent review of the integrated tree and explicit
   promotion approval. Record the candidate commit, `git rev-parse HEAD^{tree}`
   and main base. Revalidate if the base or candidate changes.
4. Merge the approved release branch into main. Verify the promoted tree equals
   the reviewed tree and wait for main CI. From a clean promoted checkout
   build into a new directory with full object IDs.

```sh
python3 -B tools/release.py "$PROMOTED_COMMIT" "$REVIEWED_TREE" .local/output/release
(cd .local/output/release && shasum -a 256 -c SHA256SUMS)
```

The builder reads committed files, rejects mismatched trees and writes a
marketplace ZIP, provenance and checksums. Unpack and compare the ZIP with
the tested marketplace. Confirm both host installs. Create the annotated
version tag on that exact commit. Never move existing tags.

Create a draft GitHub release from the verified tag with all three files.
Compare the uploaded digests before publishing. Confirm the public tag,
commit, downloads and checksums afterwards. Keep the previous release and
v3.3.0 available for [rollback](README.md#install-or-upgrade). Verify v4
upgrades against isolated data from the previous v4 version. Complete
tasks with newer fields before rolling back. Always keep v3 data separate.
