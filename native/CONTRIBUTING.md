# Contributing to QCAM

Start with [the development rules](AGENTS.md) and [the current scope](docs/requirements.md). The desktop and command line share interpretation and simulation code. Keep their results comparable on the same inputs.

## First check

Use the [two Python environments](README.md#run-from-source). From a clean source directory, these checks use no models, accounts or external clients.

```sh
"$QCAM_PYTHON" -IB tools/quiet_check.py launch.py --check
"$QCAM_PYTHON" -IB tools/quiet_check.py launch.py --smoke
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/test_code_panel.py
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/plugin_packages.py
```

The optional transport test on a POSIX host needs a maintained Node.js runtime with Node 18 or later APIs. It runs the bundled server with a temporary home and disposable local sockets.

```sh
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/plugin_protocol.py
```

## Changing behavior

1. Reproduce one specific failure or write the expected result. Use a public example and record its source and hash separately. Do not submit customer data.
2. Keep model logic in `qcam_core` and native interactions in `qcam_native`. Keep geometry imports in the isolated reader. For interface changes, compare the [design roles](DESIGN.md) and fill the [screen brief](Design/Screen-template.md).
3. Check the diff. After reviewing an intentional runtime edit, refresh the source hashes with `"$QCAM_PYTHON" -IB tools/seal.py`. Review the hash diff too. Update the source inventory for reviewed new files. Run the relevant [real-file checks](README.md#check-the-candidate) serially. Use `--plugins` for transport changes.
4. State the observed result, assumptions, limitations and commands run. Distinguish an offscreen check from a native desktop observation. State exactly what a recorded motion or coverage test measured. A passing check is specific to those inputs.

## Assistant integrations

The plugin package has a shared skill, two read-only tools and an optional embedded view. `qcam_core/review_counts.py` defines the counts. `qcam_native/review_access.py` controls the current grant. `plugins/qcam/server/summary.js` validates both the server and viewer data. Keep these and the protocol tests in sync. The plugin uses only built-in Node modules. Do not add an installer that edits a user's client settings on launch.

Build the [optional packages](docs/plugins.md) and [source archive](REDISTRIBUTION.md) separately. Leave generated archives, accounts, example inputs, installation folders and signing materials outside the repository. Keep the MIT notice and document the provenance and terms of any new source.
