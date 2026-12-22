# v4 data boundaries

This design branch contains no runtime. The [v3 privacy policy](https://github.com/clawket/clawket/blob/v3.3.0/PRIVACY.md) covers the existing release.

The v4 design keeps durable state in private local storage outside the plugin,
workspace and disposable cache. Reject overlapping storage paths, including
symlink aliases. Installation, repair and removal must preserve user data.
Keep the v3 database separate. Never migrate it implicitly.

Store only the task, approval, execution state, verification references and
measurements needed to continue. Exclude credentials, raw conversations,
full command output and screenshots from checkpoints. A host may send the
selected context to its model provider. Disclose this before enabling handoff.
Local storage alone does not imply offline inference.
