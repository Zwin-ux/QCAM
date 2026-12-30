# Source boundary

[ALLOWLIST.txt](ALLOWLIST.txt) lists the files in the native source package under the [MIT license](LICENSE). Review new contributions and their provenance before including them. Run packaging commands from this directory.

| Included | Purpose |
| --- | --- |
| launch.py, Launch QCAM.command and resources.json | Entry points and relative SHA-256 inventory |
| qcam_core, qcam_geometry and qcam_native Python sources on the list | Local storage, static inspection, measurement, virtual stock simulation, travel illustration, virtual solid translations and drawn symbol |
| macos/build.py and macos/host.m | Optional local Finder host source |
| Listed tests, build tools, text dependency manifests and documentation | Reproduction and review |
| AGENTS.md, GOAL.md, LICENSE, requirements, issue template and scripts/loop.py | Review policy and native verification |
| Listed plugin manifests, skill and server source | Optional review integration, built separately with tools/build_plugins.py |
| .gitignore and .gitattributes | Ignore generated files and keep source line endings stable |

Do not include generated CAD, review receipts, drafts, example exports, shop data, vendor libraries, screenshots, private logs, local configuration, credentials, Git history, unreviewed artwork, binaries, app bundles, frameworks or Python environments. The native acceptance checks read public files from an external folder. Runtime libraries remain separate. Review provenance, ownership and dependency licenses independently before any wider distribution.

The launcher hashes the application sources and both dependency lists before importing its own packages. After reviewing an intentional runtime change, run the configured GUI Python with **-IB tools/seal.py** and inspect the resources.json diff. Relative manifest keys always use forward slashes. The checked-in hash list detects drift and does not authenticate the source by itself.

Build the source ZIP only with **-IB tools/package.py** and an unused output path outside this checkout. The packager checks allowed names, file types, UTF-8 source, common private strings, the runtime manifest and ZIP readback. It records normalized permissions and timestamps. Verify the archive checksum against an independently retained copy, extract into a new directory and repeat the launch checks there before handing it off. Keep test evidence and local machine launchers separate.

The [plugin build](docs/plugins.md) reads those reviewed inputs and exports only the documented subset, license and an icon rendered from the QCAM mark. No external example assets, Qt binaries, OCP runtime or Node packages are included. The ZIP and MCPB files are independent test artifacts outside this source tree. Verify their inventories, hashes, behavior and client permissions separately. Keep a publisher identity, client distribution review and a public release decision separate from local packaging.
