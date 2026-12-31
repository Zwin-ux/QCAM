# Manual part workspace

**Sketch a part** opens an empty millimetre drawing. Return to Create at any point outside an edit. **Resume design** brings back the same part while the desktop is open. Chat revisions and manual history are separate documents.

## Run from source

Follow [Desktop](../README.md#desktop) for the single Python 3.12 environment. Start with **Sketch a part** on the empty canvas or in the File menu. Save an editable design and a STEP copy separately. The optional Mac build adds an accelerated renderer and can include assembly examples. In the source workspace, an independent depth buffer displays the same verified single-part mesh. The image uses a lower resolution during movement and settles when you release the mouse.

To exercise the source workspace, run each check separately from the source root. They use a private home and offscreen Qt. The drawing test starts blank, constructs the bearing carrier, changes a feature, exports and reopens it. The plate test checks the slot revision and the visible stock frame.

```sh
.venv/bin/python -IB tests/design_ui.py --source
.venv/bin/python -IB tests/design_ui.py --source --editing-only
.venv/bin/python -IB tests/design_ui.py --source --retry-only
.venv/bin/python -IB tests/design_ui.py --source --plate-only
.venv/bin/python -IB tests/design_ui.py --source --comparison-only
.venv/bin/python -IB tests/design_ui.py --source --seat-only
.venv/bin/python -IB tests/comparison_dialog_ui.py
.venv/bin/python -IB tests/comparison_dialog_ui.py --adjacent
```

## Work from geometry

1. Select Rectangle, Circle, Slot or Polygon with the toolbar or R, C, S and P. Drag a profile or click polygon vertices. Enter closes the polygon. Escape cancels the unfinished operation. Grid snapping and numeric dimension entry are independent.
2. Extrude the first profile from Z = 0. Subsequent profiles can add material above a start level, pocket down a specified depth or cut through the existing solid. A grid uses signed X and Y spacing. Circular copies rotate about the sketch origin. Start levels use explicit millimetres. A pad can connect through another copy in the same pattern. When one copy splits the solid or leaves an enclosed pocket, Create can try the neighbouring copies first. An unresolved split, enclosed cavity or copy with no material change still stops the edit. A dimension in a later operation does not automatically follow a changed earlier face.
3. Select an earlier feature to change its values or reposition its seed. **Changes** shows the original and proposed dimensions, operation or pattern, plus the number of later features that will rebuild. The preview clears for invalid values and unchanged edits. **Update feature** runs the solid check before committing the change. If any instance fails, keep the last accepted solid and resolve the highlighted operation. Use Undo and Redo to travel through accepted revisions.
4. When offered, **Show before** holds both versions at a common scale. **Show current** or Escape returns to the editable part. The signed net volume can be zero when features move. It cannot establish local clearance.
5. **Save design** writes the editable `.qdesign` file. **Export STEP** writes the checked exchange solid. Choose new names. Open a saved design to rebuild its features. An exported STEP does not contain this edit history.
6. Drag in the solid view to orbit, right-drag to pan, and use the wheel to zoom. Home fits the part. The corner axes track the rendered view, with Z normal to the sketch plane. The check mark identifies the selected finish. The display finish travels with GLB and glTF. Edge outlines stay in Create. **Retry 3D** rechecks the active files and restarts a lost renderer with the current pose. A failed recheck leaves the design available for recovery.

### Export a manual design

Use the arrow beside **Export STEP** (**STEP** in a compact window) or find the format in Commands. Use **GLB** for Blender or **glTF** for web viewers. Both use metres with Y up and include the current finish. In Blender, import glTF 2.0 with the default scene unit scale. For SOLIDWORKS, use STEP for the solid and retain the original design for future feature edits.

OBJ, PLY, STL, 3MF and DXF use millimetres and Z up. Set the scale on import for unitless files. DXF contains triangulated 3D faces. Meshes approximate curves. Create checks for paired edges before exporting STL, 3MF or a ZIP. Review the result in your slicer before printing.

Choose **Design, STEP and meshes · ZIP** for the full editable feature history, STEP, GLB, OBJ, STL, 3MF, units guide and checksums. Anyone with the ZIP can read all dimensions and operations. A cancelled save, an existing filename or a change to the model during export leaves the destination untouched.

An exact tangent between a bore and an outer edge can leave a zero-thickness connection. Change the dimension to leave material or deliberately cut across the edge. Two cuts on opposite faces that meet at just one point also fail the topology check. A successful rebuild does not specify an acceptable wall thickness for fabrication.

Search Commands with ⌘K on macOS. ⌘N, ⌘O, ⌘S, ⌘Z and ⇧⌘Z act on the active manual document. A pending drawing can be cancelled before leaving it.

## Constraints and evidence

A `qcam.design/1` file contains only millimetres and explicit operations on XY profiles along Z. Limits are 32 operations, 32 copies per pattern, 96 expanded instances and 64 points per polygon. The permitted sketch coordinates run from −500 through 500 mm. The input limit is 256 KiB. These limits are resource and validation bounds. They do not establish material choices, minimum manufacturable walls, fits or tolerances.

The exact worker uses cadquery-ocp 7.7.2, publishes one accepted solid, reopens STEP and checks extents, volume and how faces meet at every edge and vertex. It computes extra and missing material separately so a small moved opening cannot hide behind the total mass of a large blank. The renderer reads a mesh derived from this reopened solid. Plan, STEP and display receipts travel together. A temporary worker directory belongs to the current part only. The desktop does not run scripts embedded in design documents.

**Review stock** appears on compatible centred plates with a supported through pattern or horizontal slot. Drawing playback fills the current nominal blank, then removes the recognized openings by partial depth. An optional selected cutter library adds a distinct coverage estimate. The heading names the opening by location. Its step can differ between the two playback orders. The cutter row identifies the library entry. Study files record the exact part and library identities, the plan and the visible frame. There is no posted path in either of these two views. A sampled Working-path comparison in the separate native reviewer requires a verified imported part and an explicitly registered stock setup.

## Compare two manual designs

1. Open a part and choose **Compare…**. After editing a dimension, Create starts with the previous step and the revised part. Otherwise choose a saved `.qdesign` for the baseline. Use **Change baseline…** to check another drawing while keeping the revised part fixed. Both designs use the same origin, axes and millimetres. A shifted drawing is a real change in this frame.
2. Switch between **A Baseline** and **B Revision**. Orbit, zoom or choose a standard view. Both views keep the same framing. **Added** isolates the material in B alone. **Removed** isolates the material in A alone. A zero disables that view. Use **Focus change** to fit the added and removed regions together. The same close-up carries across all four views. Choose **Fit** to see the whole part again at the current angle, or press Home in the view to reset the angle as well. **Comparison details…** includes both feature histories, XYZ bounds and the design and STEP fingerprints. Bounds can span empty space between separate pieces.
3. Check both amounts even when the net change rounds to zero. For example, lengthening a 10 mm wide through slot from 36 to 44 mm in an 8 mm plate removes 640 mm³ from its two ends. Moving a counterbore up 1 mm can put material back at the old floor while removing the same amount at the top.
4. If an earlier boss moves, check the pocket start and floor. Review the two **Seat opening** rows and use **Edit pocket start…** to change the current design. See [the two ways to move a pocket](#change-a-pocket-after-raising-a-boss).
5. Choose **Save comparison…** or press **⌘S** on macOS. Open the resulting `.qcompare` through Design’s regular **Open** action. Create rebuilds and verifies both designs. Back or Escape returns to the open sketch, even if it was unsaved or blank. Escape during a replacement check cancels the check and leaves the previous result. A saved comparison opens read-only.

The file includes **both full feature histories**, part labels, plan and STEP hashes and measured regions. Check those contents before sharing. Create uses the saved inputs directly and does not look up the originals. The record hash helps detect accidental changes. It cannot authenticate the author. A reader that cannot reproduce the STEP identities refuses the comparison.

The two directional measurements come from separate solid cuts on the reopened STEP solids. Create checks both against their intersection. If that intermediate has a pinched edge or vertex, a separate valid union must account for both amounts. Unresolved results stop the check. Volumes use kernel precision. The viewport uses tessellation.

Feature descriptions and positions help match steps. Repeated or reordered steps can be ambiguous. Plane notes compare explicit levels and overlapping XY envelopes for matching operations. They cannot establish a supporting face, cutter access, clearance or manufacturing suitability. Absence of a note is inconclusive.

Close **Comparison details** with Done or Escape to return to the same pair. If the comparison closes during a seat inspection, Create drops the pending reading. If it closes during STEP confirmation, the export stops before the location picker. Reopen the pair and check the revision before starting another export.

### Change a pocket after raising a boss

A Ø50 mm pocket starts at Z 22 mm and runs 5 mm deep to Z 17 mm. The designer increases the boss height from 12 to 13 mm. Its top moves up to Z 23 mm. The pocket still starts at Z 22 mm, so the revision can leave material over it.

1. Check **Seat opening** for both designs. Read **A Baseline** and **B Revision** separately. **Inspect seat section…** shows how the open area was checked.
2. Choose **Edit pocket start…**. The editor selects **Start Z**. Type a value or choose which dimension to hold. The choices use the dimensions at the start of this edit.

| Set Start Z to 23 mm | Depth | Pocket floor | Effect in this bearing |
| --- | ---: | ---: | --- |
| Keep depth | 5 mm | Z 18 mm | The floor and the mouth both rise by 1 mm. |
| Keep floor | 6 mm | Z 17 mm | The bottom stays put. The cut reaches through the 1 mm cap. |

3. Check the floor below the inputs. **Update feature** rebuilds the solid. **Escape** cancels the draft. These are ordinary dimensions. A later boss edit does not drive the pocket automatically.
4. Compare again. The latest edit becomes the comparison, so A can now show the covered seat while B is clear in the checked area. An aligned start plane only reports the two design heights. Check the reopened solids, including the material added and removed.

If you type Z 22.5 mm, the start is still 0.5 mm below the top. **Compare** keeps **Edit pocket start…** available for that pocket when it can identify a single boss. The next **Keep floor** holds the current floor at Z 17.5 mm and changes the depth to 5.5 mm.

Shortcuts need an unchanged circular pocket aligned with a single identified boss, a unique pocket at that center and valid dimensions. If another extrusion may cover the opening, the editor shows its reference level and asks you to check the start plane. Enter Start Z and depth manually. Round bosses are checked by radius. For other profiles even a nearby bounding box can suppress the shortcuts. A profile change, a repeated center or dimensions that cannot be represented can also suppress a choice. You can still enter dimensions directly. The height readout is the nominal result of subtracting the depth from Start Z, even when another cut changes the final surface.

### Hand a revision to CAM

Choose **A Baseline** or **B Revision**, then **Export STEP (A)…** or **Export STEP (B)…**. Check the selected side, filename, solid volume and full STEP digest. When a single nominal dimension changes, the confirmation also shows its value on the selected side and its history step. Choose a new location or cancel.

Both live and saved comparisons can export the selected solid. The editable design behind the review can be different. **Added** and **Removed** are differences and have no part export. Create reads and checks the STEP again before saving and refuses a changed selection or file. Exporting a part does not create or approve a toolpath.

The optional test command `python -IB tests/design_ui.py --source --comparison-only --retain-exports NEW_DIRECTORY` keeps three synthetic comparisons and the STEP files exported from both sides of each one. Each window size uses its own folder. At the top level, the slot length changes from 36 to 44 mm. In `keep-depth` and `keep-floor` the starting bearing is the same. The revised seat floors are Z 18 and Z 17 mm respectively. Check A and B against the full hashes printed by the test. The matching filenames make a mixed-up revision easy to reproduce.

### Inspect a bearing seat

Open a comparison and choose **Inspect seat section…** in the inspector or search Commands for **seat section**. The button appears when either design contains a round pocket and exactly one smaller through bore on the same center. Both operations must be unpatterned. Create checks the first four qualifying pockets in each history. The seat list identifies the original step numbers and shows the limit when additional seats exist.

- **Plane** switches between the X and Y directions and any distinct directions through measured samples. The initial plane favors the B sample, then the A sample, then X. Check the sign shown in the header. A point outside the current plane stays in Readings.
- **Seat** magnifies the wall on the positive side of the displayed plane. **Full section** shows the entire vertical slice. U is signed distance from the listed XY center along the displayed unit direction. Z is the part’s original height coordinate. Both drawings use one scale. The horizontal guides identify the nominal floor and opening levels.
- Hatching is material from the reopened STEP. Amber shows material present only in A on this plane. Blue shows material present only in B. The full section lists the two directional changes in mm². Use the 3D **Added** and **Removed** views to check the rest of the part.
- **Material above pocket** means a measured point inside the cavity has solid material directly overhead at the same XY. A hollow dot marks air and a solid dot marks material when the measured points lie on this plane and are far enough apart to draw. A local plane can miss a cover elsewhere around the rim.
- **Guarded band clear** applies inside the checked radial interval only. **Seat unresolved** can result from a missing floor, a breakout through the wall, an incompatible pilot, or an uncertain measurement. An unavailable drawing leaves the recorded readings available. Choose **Readings** to inspect the reason, guard, point coordinates, full section area, signed material intervals and file identities.
- If a pocket center moves or repeats, Create keeps separate readings. Shared XY alone cannot establish that two features serve the same purpose. Press **Done** or Escape to return to the same comparison. An existing **Edit step** still takes you to the original dimension editor.

Try a 40 mm through bore and a 50 mm pocket, 5 mm deep. With the pad top at Z 23 and the pocket opening at Z 22, a 1 mm roof can remain above the seat. Raise the pocket to Z 23. Its floor now sits at Z 18. The change adds approximately 706.858 mm³ below the cavity and removes the same amount at the top. A net of zero hides the shift. The overhead calculation excludes a narrow guard at each rim, so its volume can differ slightly from the full material change.

The guarded region is a computational check on the finished geometry. It excludes a narrow band around edges and does not establish tolerances, fit, access or a safe machining setup. The original comparison file format is unchanged. On reopening, the desktop builds the sections again from the two verified solids.

### Measure along Z

Click either drawing or choose **Measure along Z**. A dashed vertical guide marks the same U in both drawings. Only the horizontal position of a click matters. For an exact comparison, type a signed U in millimetres with up to six decimal places. Use Up and Down to move 0.1 mm, then Return to confirm. While editing, Escape restores the last confirmed value. Escape again clears the measurement. Choose **Done** to return to the design comparison.

The A and B readings list solid spans in model Z. **Readings** lists every span, the model XY, the total length on each side and both directional changes. Switching between **Seat** and **Full section** keeps U. The guide can be outside the close-up. Selecting another seat or plane clears it. An empty line establishes only the absence of section material there. A point near an edge, a missing side or an unavailable guard leaves the difference unresolved. This includes a line that just touches a round bore, even if the material hatching looks continuous. The guard also applies to nearby walls in XY. Near a shallow intersection it can exclude a longer distance along U, even when the section itself misses the wall. Create uses conservative bounds at trimmed face ends. A plane lying along a flat wall is ambiguous on that side. Switch planes or check another position away from the edge.

At U 22.5 mm in the example above, A contains Z 0 to 17 mm and Z 22 to 23 mm. B contains Z 0 to 18 mm. Each line contains 18 mm of material. On this line the change removes 1 mm and adds 1 mm. In the full X section that crosses both sides of the bore, it removes 10 mm² and adds 10 mm². These are different quantities from the 3D volume change.

## Four original assemblies

Each project offers named groups, isolation, orbit, explode and rebuild with a single editable mounting interface. Open the component from the assembly and change its dimensions in LOCAL. Inspect its effect on the surrounding geometry. Check common volumes, bore centres and nominal pin diameters independently. Any calculation that cannot establish a result must remain unknown. These examples do not include a general assembly constraint solver or dynamic motion analysis.

## Build the accelerated macOS desktop

Use Apple’s command-line developer tools and a CPython 3.12 installation with wheels for the pinned desktop dependencies. Create a new venv under your account’s home. The same venv builds the bundle, runs the desktop and runs the local modeling workers. Use `--copies` so the checked Python executable stays inside the venv. Keep the venv and its parent directories under the control of your account or the system and disable group and other write access.

Run these commands from the Create source checkout. Choose an unused path for `CREATE_VENV`.

```sh
umask 077
CREATE_VENV="$HOME/.qcam-create-0.4"
python3.12 -m venv --copies "$CREATE_VENV"
CAD_PYTHON="$CREATE_VENV/bin/python"
"$CAD_PYTHON" -m pip install --only-binary=:all: -r requirements-desktop.txt
CREATE_OUT="$(mktemp -d)"
"$CAD_PYTHON" -IB tools/desktop_macos.py "$CREATE_OUT/Create.app" --single-runtime
```

Open the newly signed app on this Mac. The bundle includes native renderers for chat and manual modeling, including Comparison. The Finder launcher records the venv location relative to your account home and checks its ownership and executable each time. Keep the venv at that location with the pinned packages. Rebuild the app if the venv moves. The local bundle depends on your Python installation. For the source desktop without packaged Metal renderers, use `"$CAD_PYTHON" -IB studio/launch.py --single-runtime` to select the same interpreter for the workers.

The assembly gallery is optional. With a working Metal device, generate the local example packs and use a new output name when adding them.

```sh
"$CAD_PYTHON" -IB tools/build_projects.py "$CREATE_OUT/projects"
"$CAD_PYTHON" -IB tools/desktop_macos.py "$CREATE_OUT/Create Gallery.app" \
  --single-runtime --projects "$CREATE_OUT/projects"
```

For the isolated bundle checks, pass that same venv as the reader.

```sh
"$CAD_PYTHON" -IB tests/design_ui.py --bundle "$CREATE_OUT/Create.app" --reader "$CAD_PYTHON"
"$CAD_PYTHON" -IB tests/design_ui.py --bundle "$CREATE_OUT/Create.app" --reader "$CAD_PYTHON" --comparison-only
"$CAD_PYTHON" -IB tests/design_ui.py --bundle "$CREATE_OUT/Create.app" --reader "$CAD_PYTHON" --seat-only
```

## Rebuild the desktop on the prepared Mac

The local Mac bundle uses two environments in the account home. Use the account's existing trusted environments when available. The Finder launcher and assembler expect the UI interpreter at the exact path below. Use a copied venv executable so its resolved target stays inside QCAM Native Run. Keep the runtime and its parent directories under the control of your account or the system, with group and other write access disabled.

For a new prepared Mac, with compatible CPython 3.12 and 3.9 installed, create the environments at unused paths. Use your normal package source or local wheels for these explicit installs.

```sh
umask 077
RUNTIME="$HOME/Developer/Neo/QCAM-Native-Run"
mkdir -p "$RUNTIME" "$HOME/.qcam"
python3.12 -m venv --copies "$RUNTIME/.venv"
python3.9 -m venv "$HOME/.qcam/ocp-7.7.2"

UI="$RUNTIME/.venv/bin/python"
READER="$HOME/.qcam/ocp-7.7.2/bin/python"
"$UI" -m pip install 'PySide6-Essentials==6.12.1' 'shiboken6==6.12.1'
"$READER" -m pip install 'cadquery-ocp==7.7.2'
```

The builder uses Apple's developer tools. Building the gallery also needs a working Metal device to render thumbnails. From the Create source directory, use the venv entry points to verify the dependencies and assemble a fresh bundle. The reader builds all four example packs. The app carries those packs and their thumbnails alongside the native helpers.

```sh
UI="$HOME/Developer/Neo/QCAM-Native-Run/.venv/bin/python"
READER="$HOME/.qcam/ocp-7.7.2/bin/python"
"$UI" -IB -c 'from importlib.metadata import version; assert version("PySide6-Essentials") == version("shiboken6") == "6.12.1"'
"$READER" -IB -c 'import OCP; from importlib.metadata import version; assert version("cadquery-ocp") == "7.7.2"'
OUT="$(mktemp -d)"
"$READER" -IB tools/build_projects.py "$OUT/projects"
"$UI" -IB tools/desktop_macos.py "$OUT/Create.app" --projects "$OUT/projects"
```

Each file-based Metal view checks the private mesh against the requested fingerprint before drawing. If the mesh changed or the path now points to a symlink, the renderer refuses the frame. Rebuild the design to request a fresh mesh.

The resulting 0.4.2 app is ad hoc signed for local use and depends on the prepared environments. Open it on the same Mac. Pass `--projects` as above to include the four-example assembly gallery.

Run offscreen checks serially. These tests explain the required inputs through `--help`.

```sh
"$READER" -IB tests/design_metal.py --renderer "$OUT/Create.app/Contents/MacOS/Assembly"
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER"
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER" --editing-only
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER" --retry-only
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER" --plate-only
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER" --comparison-only
"$UI" -IB tests/design_ui.py --bundle "$OUT/Create.app" --reader "$READER" --seat-only
"$UI" -IB tests/studio_ui.py --bundle "$OUT/Create.app" --reader "$READER" --assemblies-only
```

The separate analyzer, library exports, example session and provider artwork are optional private inputs. For a private plate coverage check add the reviewed archive to the build with `--analyzer` and pass the specific library file via `--library` to the plate test. The source distribution contains neither the archived analyzer nor provider artwork. The separate client and chat skill archives from `tools/package.py` carry engine version 0.1.2.

## Recorded examples

In the private film package, open Watch.html next to Speedpaints. The player matches capture indices when switching lengths. Use Space on the recording to pause, Left and Right to move one second, Shift plus an arrow for one video frame, Z for cursor magnification and F for full screen. The chapter list links to the actual captured operations.

The **Press** selector beneath the video pauses on one recorded tool press. The two buttons step backward or forward. Use the left and right square bracket keys with video focus. The source time belongs to the press in the original recording. The scrubber shows time within the current edit. If you switch from Close-up to Real time while paused, the player keeps the same captured image. The cursor comes from offscreen Qt events. The index includes control names and timings only.

The four original blank-sketch sessions and the optional bearing-seat build use scripted mouse and keyboard events in offscreen Qt. The app renders the geometry and dialogs. The drawn pointer and click halo are based on received events. Real time retains original timing at 60 frames per second. The accelerated edits preserve event order. The 54 second cut retains each changed capture and the 18 second cut samples movement while keeping every press. The short pitch montage joins three sessions and omits intervals. Assembly rebuild footage is generated from the modeling code, separate from the hands-on drawings.

The optional **Mill** recording uses the exact **Slotted plate** STEP export. It opens that file in the separate Create Mill application, chooses a short, pre-existing offline test path and enters stock dimensions through the visible dialog. The older slot path leaves material at both ends and skips the four bores. The final comparison uses a 0.25 mm grid. Both films link to the same editable design and STEP. No path was generated or sent to a machine.

The **Bearing** film follows a seven-feature bearing carrier. Raising the boss from 12 to 13 mm leaves the seat 1 mm below its new top. The 0.4.1 take uses **Edit pocket start…** and **Keep depth** to move the start from Z22 to Z23. Earlier recordings type the new height manually. Added and removed regions each measure about 706.858 mm³. They occur at separate heights. The 0.4 recording also picks a section and measures +22.5 mm along X. At this position A has material at Z 0 to 17 and 22 to 23 mm. B has material at Z 0 to 18 mm. The 0.3 take omits the section tool. Switch to Real time to inspect the full sequence, then download Comparison to reopen the histories together. The player builds a bounded copy of each verified CAD file into the page. The large movies stay alongside it.

An optional **Close-up** cut of this same take magnifies the fields, warning and material report. It requires both `QCAM-Bearing.mp4` and `Proof/Bearing/Edit.json` in the private recording folder. Its 19.8 seconds preserve each press and every distinct capture in the 18 second cut. The player opens this close-up by default when the 0.4 example is present. Use `Watch.html#Bearing-zoom` to request it directly. In the 0.4.1 recording, `Watch.html#Bearing-zoom/45` opens **Edit pocket start…** and `Watch.html#Bearing-zoom/46` selects **Keep depth**. In 0.4.0, press 46 selects the **Start Z** field. For either take, `Watch.html#Bearing-full/51` pauses on the signed U field at real speed. The XZ plane goes through the seat center. U +22.5 mm is a position along X in that plane. Switching lengths keeps the recorded image when the target cut contains it. The original full recording and verification links open separately.

The optional offline player build and checks use the accompanying private library in a fresh folder without Watch.html. No provider or web server is required. The browser check uses an isolated Chrome profile and Playwright.

```sh
python3 -IB tools/watch.py "$FILM_LIBRARY"
node tests/watch.cjs "$FILM_LIBRARY/Watch.html" "$NEW_CAPTURE_FOLDER"
```
