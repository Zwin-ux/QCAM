# QCAM Create

QCAM Create 0.4 lets you [measure both STEP sections at the same position](docs/Manual.md#measure-along-z) in a [design comparison](docs/Manual.md#compare-two-manual-designs). Draw profiles, edit earlier features, isolate added and removed material in 3D, inspect a [bearing seat section](docs/Manual.md#inspect-a-bearing-seat), then save the pair or export a reopened STEP solid. [Manual modeling, assembly review and build checks](docs/Manual.md) covers this workflow and its limits.

The separate chat workflow turns dimensions in a conversation into a plate, a flange or an angle bracket. It can reopen the resulting solid, compare mounting layouts and package one specific revision for a supplier. Local design chat works offline. No account or machine connection is required.

## First part

From the repository root, run `cd create` first. Use Python 3.9 or later.

```sh
printf '%s\n' '{"kind":"flange","units":"mm","diameter":120,"thickness":8,"bore_diameter":48,"bolt_circle":94,"bolt_count":8,"hole_diameter":6}' | python3 -IB engine/create.py --portable
```

The generator creates a fresh folder in `~/QCAM Models` with an offline HTML viewer, an STL mesh, OpenSCAD source, a preview, parameters, a check report and a ZIP. The optional STEP path requires `cadquery-ocp==7.7.2` in the process running the engine. Use `--step` to require it. No tool installs packages on startup.

## Desktop

Start in a fresh Python 3.12 environment on a platform with binary wheels for the [pinned desktop dependencies](requirements-desktop.txt). The packages include the STEP engine and Qt. Once installed, the built-in tools work offline.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements-desktop.txt
.venv/bin/python -IB studio/launch.py
```

To edit a part from [Discord](../discord/), download **model.qpart** and choose **Create → Open part…**. QCAM rebuilds the dimensions locally as a new revision. For example, type `Set slot_length=70 units=mm` to change the slot in P08.

Choose **Sketch a part** to draw in millimetres, edit the feature history and export STEP. The source desktop can display a single solid in software without Metal or a sample project. With just Qt installed, **Set up sketching…** explains how to add STEP support. The app never installs it on your behalf. See [manual drawing and the optional Mac build](docs/Manual.md), [chat behavior](docs/Studio.md) and the [parameter contract](kit/parameters.md).

[Check a pocket after raising a boss](docs/Manual.md#change-a-pocket-after-raising-a-boss) or [export the selected STEP revision](docs/Manual.md#hand-a-revision-to-cam).

On macOS, you can also [build the Metal-accelerated desktop](docs/Manual.md#build-the-accelerated-macos-desktop) from the same pinned dependencies in a copied Python 3.12 environment.

Try **Build F07** or **Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle.** Make a second revision with **Make the bore 60 mm.** Then try **Use 12 holes, what is the minimum web between adjacent bolt holes?** in LOCAL. The nominal distance between adjacent hole edges is now 18.32899 mm. Use **Show on model** to see it and **Revision** to return to that part. See [checking a change in LOCAL](docs/Studio.md#checking-a-change-in-local) for slot walls, hole spacing and pin clearance. Seven stages of work are represented in the 100 example prompts in `docs`.

- Use **Create → Keep chat local** to disable the optional clients during the current app session. Selecting an external chat and sending a request shares the prompt and active dimensions through its installed command-line client. Save notes from Review separately.
- A saved `.qcamchat` contains the completed conversation, optional private notes and references to local models. Keep the original model folders. Reopening checks each referenced model against a new build and never replays a prompt.
- A supplier ZIP carries the selected revision, comparison, model files and an empty diameter worksheet. Checking a returned package compares its contents to the chosen revision. A match does not establish who sent it. Entered inspection limits and results need an independent source.
- The private desktop build can optionally use a separate verified QCAM analyzer and a locally selected Fusion library. Its source archive and third-party libraries are independent of the Create distribution. This feature remains hidden without the matching analyzer.

## Reproduce the checks

```sh
.venv/bin/python -IB tools/check.py
.venv/bin/python -IB tests/studio_ui.py --width 1024 --width 1440
.venv/bin/python -IB tools/check_gallery.py
```

The first command uses an isolated home. STEP-only tests skip on a portable interpreter. The second needs the desktop environment and uses offscreen Qt input. The third needs the pinned STEP environment. Pass `--gallery PATH` to compare rebuilds with an existing public example gallery.

`python3 -IB tools/package.py NEW_DIRECTORY` creates five local client and chat skill kits with checksums. The CLI and these kits use engine version 0.1.2. The prepared, ad-hoc signed desktop app uses desktop version 0.4.2. The kit archives contain the generator and examples. The Mac app, gallery packs, native renderers and Python runtimes are separate.

## Scope and license

The chat generator uses three part families. The manual editor uses explicit XY profiles and Z operations. All exported dimensions are millimetres. Assembly fit, load paths, material properties, tolerances, tool motion and real equipment require separate engineering review. Use public or authorized inputs only. Keep controlled project material out of the example workflow.

[MIT](LICENSE) covers the Create source. Optional dependencies and external services retain their own terms.
