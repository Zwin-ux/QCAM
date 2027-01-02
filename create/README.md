# Create

Create 0.4 lets you [measure both STEP sections at the same position](docs/Manual.md#measure-along-z) in a [design comparison](docs/Manual.md#compare-two-manual-designs). Draw profiles, edit earlier features, isolate added and removed material in 3D, inspect a [bearing seat section](docs/Manual.md#inspect-a-bearing-seat), then save the pair or [export a checked solid and meshes](docs/Manual.md#export-a-manual-design) for CAD, Blender and printing. [Manual modeling, assembly review and build checks](docs/Manual.md) covers this workflow and its limits.

The separate chat workflow turns dimensions in a conversation into a plate, a flange or an angle bracket. It can reopen the resulting solid, compare mounting layouts and package one specific revision for a supplier. Local design chat works offline. No account or machine connection is required.

## First part

From the repository root, run `cd create` first. Use Python 3.9 or later.

Run `python3 -IB engine/create.py --chat --example P08 --export all` for a slotted plate, or substitute `F07` for a flange or `A17` for a bracket. The command prints two paths inside `Create Models/`. Open `model.html` in the model folder to rotate the part. Find `model.qpart`, `model.glb` and `exports.zip` in the exports folder.

For custom dimensions, supply JSON on standard input without `--example`.

```sh
printf '%s\n' '{"kind":"flange","units":"mm","diameter":120,"thickness":8,"bore_diameter":48,"bolt_circle":94,"bolt_count":8,"hole_diameter":6}' | python3 -IB engine/create.py --portable
```

The generator creates a fresh folder in `~/QCAM Models` with an offline HTML viewer, an STL mesh, OpenSCAD source, a preview, parameters, a check report and a ZIP. The optional STEP path requires `cadquery-ocp==7.7.2` in the process running the engine. Use `--step` to require it. No tool installs packages on startup.

## Mac installation

Install Python 3.12 and the Xcode Command Line Tools. For a read-only check, run `"./Install Create.command" --check` from the repository root. This checks the signed-in account, source files, tools and destination before any install or package download.

Double-click **Install Create.command** in the repository root. It downloads the pinned binary dependencies into a new environment under `~/Library/Application Support/Create`, then builds **Create** and **Create Mill** in `~/Applications/Create`. Both are local, ad-hoc signed builds. Keep the apps, Python and runtime in place. The installer refuses to overwrite an existing installation.

For an offline build with an existing, trusted Python 3.12 virtual environment made with `--copies` and the pinned dependencies, run this from the repository root. Choose a new private destination inside your home, outside the source.

```sh
CREATE_PYTHON="/absolute/path/to/.venv/bin/python" "./Install Create.command" --destination "$HOME/Applications/Create Test"
```

To recheck both app signatures and their files, run `"./Install Create.command" --verify`. Add the same `--destination` for a custom install. Keep the local `Create-install.json` next to the apps. It records the build inputs and versions for troubleshooting. It does not establish publisher identity or notarization. If a check fails, keep the old folder and build in a fresh one.

## Design with your agent

Click **Choose an agent…** in a new chat to use your installed Codex or Grok Build with the Create plugin. Already signed in? Just send your request. Otherwise, choose **Sign in** and finish in your browser. Your agent handles the login. Cancelling or switching agents preserves your draft. **Send** shares your request and current dimensions with that agent. It can request a part or an edit through the Create tools. Create checks the result locally. To keep chat offline for the session, use **File → Chat → Keep chat offline**.

On the New part canvas, point to a starter or focus it with Tab to see its shape. Select it to fill the prompt and edit the dimensions before sending. The rotating examples are illustrations. They never become revisions or files. Reduce Motion keeps them still.

## Local projects

1. In design chat, try **Build P08**, then **Set slot_length=66 units=mm**.
2. Choose **File → Save project as…** and use a new filename. A `.createproject` holds up to 30 checked revisions and their parent links, including the active selection, within 32 MiB. It contains part data. Chat text, notes and pin checks stay separate. Use **File → Chat → Save chat as…** to keep the conversation locally.
3. Choose **File → Open project…**. Create rebuilds in new folders in `~/QCAM Models` and checks the results against the saved bundles. Use the same engine version and STEP support. A failed check leaves your open work in place.
4. Choose an earlier revision from the **Rev** menu. Use **Review** to compare revisions. **File → Duplicate revision** adds a copy at the end. Save a new project to keep that change.

Use **File → View revision history…** to find a change. Choose **Use this revision** to edit or export it. Later revisions stay available.

- **Back up project** saves all revisions on this Mac in `~/QCAM Models/Project recovery`. Choose **Browse backups…** to open one or browse another folder. Backups run only when requested.
- **Organize projects…** lets you save a local copy with a name, tags, material and fixture. **Export list as JSON…** includes the visible entries and their labels. Project files stay on this Mac.
- **Find a command…** (⌘K) searches available actions. Earlier terms such as “revision timeline” and “project library” still work.

Manual sketches and comparisons keep their own design and comparison formats. [Create Mill](../native/) uses a separate `.millproject` for stock reviews. No sign-in or cloud sync is involved.

## ChatGPT and Claude

From `create/`, run `python3 -IB tools/package.py ../Create-Clients` with a new destination. Choose one kit for your client.

| File | Use |
| --- | --- |
| `Create-ChatGPT.zip` or `Create-Claude.zip` | Portable plugin for a workspace with skill import, Python execution and downloadable files |
| `Create-Skill.zip` | Standalone skill with the same offline generator |
| `Create-Marketplace/` | Local plugin for Claude Code or Codex, with the `create@create-local` identifier |
| `Create-Grok.zip` | Local plugin for Grok Build |

Try **Build P08 with a 66 mm slot for Blender and include the editable part**. Use the GLB in Blender or open `model.qpart` in Create with **File → Open part**. Save a project on the desktop to keep revisions. Use public examples in chat. The hosted [MCP service](../connector/) has its own limited download options. Building these kits does not install them or publish a directory listing.

To run the same portable export from the command line, send a part specification on standard input to `python3 -IB engine/create.py --chat --export glb --export qpart`. The result lists the model and export folders inside `Create Models` in the working directory. Use `--export all` for every available format. STEP requires the pinned CAD engine.

## Prompt through local MCP

Set a local stdio client to run your Python interpreter with `-IB` and the absolute path to `create/engine/server.py` as separate arguments. Use the desktop environment for STEP. The local server keeps its existing `qcam-create` identifier. The separate hosted service has its own tools and limits.

Try **Build P08 for Blender and SolidWorks** or **Make a plate 100 x 60 x 8 mm**. The `create_part` prompt template prepares a request without generating files. The `qcam_prompt` tool accepts an example or supported dimensions, plus an optional edit. Set `compare` to `true` to include both versions in `compare.html`. Leave it out for the edited part alone.

```json
{"prompt":"Build P08","edit":"Set slot_length=66 units=mm","compare":true,"exports":["all"]}
```

`qcam_create` also accepts `exports` alongside its flat dimensions. Choose formats by file extension or use `blender`, `solidworks`, `fusion`, `freecad` or `openscad`. The result names a fresh export folder under `~/QCAM Models` with separate files and `exports.zip`. The original checked model folder stays unchanged. A prompt without an export choice includes GLB and an editable part.

## Compare revisions offline

Edit a part, then choose **Export → Save comparison as HTML**. Open the saved HTML in a browser. Drag across the model to rotate both revisions or move the divider to compare the same location. Select **A** or **B** to see one side. With the model focused, use the arrow keys, +, − and Home. Tab to the divider and use the arrows to slide it.

The page includes both editable QPART files and any available STEP files. Use the download links under the revision you want. The difference in nominal volume is B minus A. Equal volumes can describe different shapes.

From `create/`, pass two JSON objects on separate lines to compare custom parts. The second is the active model. Find `compare.html` in the exports folder and in `exports.zip`.

```sh
python3 -IB engine/create.py --chat --compare <<'PARTS'
{"kind":"plate","length":126,"width":70,"thickness":8,"slot_length":66,"slot_width":15}
{"kind":"plate","length":126,"width":70,"thickness":8,"slot_length":70,"slot_width":15}
PARTS
```

## Compare revisions in Create Mill

After a local edit, choose **Export → Export pair for Create Mill**. The numbers show the actual parent and selected revision. Both must have checked STEP solids in the same part family. Extract the ZIP. Open `compare.html` to inspect the change or open each STEP in Create Mill. Read `README.txt` for the changed dimensions and signed nominal volume change. `changes.json` includes file hashes. Use **File → Open part** on either QPART to edit it again.

Only the two models and their comparison are included. No conversation, machine setup or toolpaths are shared. To transfer one revision, use the STEP export.

## Export a generated part

Choose **Export** from a local part revision. **All available formats** packages these files together. **More formats** offers additional individual files and the original bundle.

| Target | File | What opens |
| --- | --- | --- |
| Blender or a web viewer | GLB, embedded glTF | Triangles in metres, Y up |
| SolidWorks, Fusion or FreeCAD | STEP | A reopened solid with no native feature tree. Requires the pinned STEP kernel. |
| Mesh editors | OBJ, PLY, STL | Unitless triangles. Set 1 unit to 1 mm. |
| Printing | 3MF | Triangles with millimetre units |
| CAD mesh viewers | DXF | 3D faces in mm. No 2D cutting profile. |
| Edit or share | QPART, OpenSCAD, PNG, HTML | Editable dimensions, source, preview and standalone viewer |

When you import two desktop revisions into Blender, check the Outliner. Each GLB or glTF object and mesh carries its revision and dimensions, such as **R02 · Plate · 66 × 15 mm slot**. The numbers follow the project even if you import the files in reverse order. Keep the QPART or project to edit dimensions in Create.

These exports apply to generated plates, flanges and angles. For a manual design, use the arrow beside **Export STEP** to choose a mesh format. The files contain design data. Check before sharing.

## Desktop

Start in a fresh Python 3.12 environment on a platform with binary wheels for the [pinned desktop dependencies](requirements-desktop.txt). The packages include the STEP engine and Qt. Once installed, the built-in tools work offline.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements-desktop.txt
.venv/bin/python -IB studio/launch.py
```

To edit a part from [Discord](../discord/), download **model.qpart** and choose **File → Open part…**. Create rebuilds the dimensions locally as a new revision. For example, type `Set slot_length=70 units=mm` to change the slot in P08.

Choose **Sketch a part** to draw in millimetres, edit the feature history and export STEP. The source desktop can display a single solid in software without Metal or a sample project. With just Qt installed, **Set up sketching…** explains how to add STEP support. The app never installs it on your behalf. See [manual drawing and the optional Mac build](docs/Manual.md), [chat behavior](docs/Studio.md) and the [parameter contract](kit/parameters.md).

[Check a pocket after raising a boss](docs/Manual.md#change-a-pocket-after-raising-a-boss) or [export the selected STEP revision](docs/Manual.md#hand-a-revision-to-cam).

On macOS, you can also [build the Metal-accelerated desktop](docs/Manual.md#build-the-accelerated-macos-desktop) from the same pinned dependencies in a copied Python 3.12 environment.

Try **Build F07** or **Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle.** Make a second revision with **Make the bore 60 mm.** Then try **Use 12 holes, what is the minimum web between adjacent bolt holes?** offline. The nominal distance between adjacent hole edges is now 18.32899 mm. Use **Show on model** to see it and **Revision** to return to that part. See [checking a change offline](docs/Studio.md#checking-a-change-offline) for slot walls, hole spacing and pin clearance. Seven stages of work are represented in the 100 example prompts in `docs`.

- Use **File → Chat → Keep chat offline** to disable the optional clients during the current app session. Selecting an external chat and sending a request shares the prompt and active dimensions through its installed command-line client. Save notes from Review separately.
- A saved `.qcamchat` contains the completed conversation, optional private notes and references to local models. Keep the original model folders. Reopening checks each referenced model against a new build and never replays a prompt.
- A supplier ZIP carries the selected revision, comparison, model files and an empty diameter worksheet. Checking a returned package compares its contents to the chosen revision. A match does not establish who sent it. Entered inspection limits and results need an independent source.
- The private desktop build can optionally use a separate verified Create Mill analyzer and a locally selected Fusion library. Its source archive and third-party libraries are independent of the Create distribution. This feature remains hidden without the matching analyzer.

## Reproduce the checks

```sh
.venv/bin/python -IB tools/check.py
.venv/bin/python -IB tests/studio_ui.py --width 1024 --width 1440
.venv/bin/python -IB tools/check_gallery.py
```

Run `python3 -IB tools/check_handoff.py` from a full checkout to compare five examples with the offline connector, including an inch conversion. It checks file contents and editable imports. Live chat clients are a separate check.

The first command in the block uses an isolated home. STEP-only tests skip on a portable interpreter. The second needs the desktop environment and uses offscreen Qt input. The third needs the pinned STEP environment. Pass `--gallery PATH` to compare rebuilds with an existing public example gallery.

To check all 100 example GLBs in Blender, run the optional import test from `create/`. It checks names, bounds, surface continuity and volume against the source meshes. On macOS use the executable inside `Blender.app/Contents/MacOS/`.

```sh
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_import.py
```

`python3 -IB tools/package.py NEW_DIRECTORY` creates five local client and chat skill kits with checksums. The CLI and these kits use engine version 0.1.3. The kit archives contain the generator and examples. The Mac app, gallery packs, native renderers and Python runtimes are separate.

## Scope and license

The chat generator uses three part families. The manual editor uses explicit XY profiles and Z operations. All exported dimensions are millimetres. Assembly fit, load paths, material properties, tolerances, tool motion and real equipment require separate engineering review. Use public or authorized inputs only. Keep controlled project material out of the example workflow.

[MIT](LICENSE) covers the Create source. Optional dependencies and external services retain their own terms.
