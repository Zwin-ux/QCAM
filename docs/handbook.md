# QCAM desktop handbook

Inspect a STEP solid, measure a drawing, compare Fusion tools and replay a slot setup on your desktop.

![QCAM on Mac, from the 3D sensor plate to a drawing, tool coverage, slot replay and a separate clamp check](suite.gif)

[Try the suite](suite.md) · [File setup](open-files.md) · [Agent connection](agent.md) · [Build status](../GOAL.md)

[Start with **New** or **Open**](start.md), or choose **Sensor plate** under Examples. Open **Project** to move between views. **G** opens the drawing, **A** screens recognized features, **C** compares tools and **P** opens setup for a supported slot. Press **R** to replay. The example sensor plate runs offline. Changed setups need the local reader.

The current build is a 0.16.1 beta candidate. It cannot approve machining or verify an installed assembly.

[Mac controls and demo guide](alpha.md) · [Repeat-job review](alpha.md#repeat-job) · [Local evidence loop](alpha.md#local-product-review)

The folder button previews Fusion tool and operation exports, zipped libraries, STL meshes, DXF outlines, program text, PDF text and Fusion archive inventories. [What each format supports](open-files.md) · [Try three different holders in one mock export](../examples/assembly-review.json)

Local desktop prototype for inspecting a STEP part, comparing cutter dimensions and replaying limited machining simulations. The examples are separate studies. The prototype cannot trace a physical assembly to operations in a live Fusion program or approve a job for machining.

**[Current product requirements](requirements.md)** · [0.10 review and holder experiment](product-review.md) · [California field plan](field-investigation.md) · [Competitive research](competition.md)

Opening a STEP solid takes you to **STEP inspection**. Select a feature in the part or the list. The inspector builds a diagram, measurements and actions from the geometry. Try a side hole and **View opening**, then a slot and **Centreline**. The 3D controls stay in place.

**Try a generated path** · Choose **Slot 1 → Plan slot → Generate and check**. Press **R** to replay three simulated passes. Switch between stock and part, then **Inspect part** to change the setup. The default plate preview works offline. [How to reproduce a holder collision and extend the inspector](slot-planning.md)

**Try tool selection** · Open **Filename → Motion check → Find tools**. Three Ø6 mm end mills follow the same path. T27 completes it, T23 hits a clamp and T32 rubs the stock with its shank. Select a row and press **R** to replay. The offline sample uses simulated data. [How to compare a Fusion library, model results and limits](tool-selection.md)

**Try the motion check** · Choose **Filename → Motion check**. A holder touches a side clamp between two clear endpoints. Press **R** to replay, then switch from **18 mm** to **24 mm** at the same tool position. The sample runs offline without Python. [How to check your own STEP solid and straight moves](motion.md)

Open a STEP part, click a feature in 3D and compare it with flat end mills from a Fusion tool-library JSON export. QCAM checks dimensions locally and explains which tools need a closer look. [Try the comparison and see the public file results](step-inspection.md).

Choose **Filename → Island pocket**. The green floor runs between eight raised pieces of material shown in gold. Click a pin to inspect its height. Press **C**, then select **Sample** to compare cutters with the 8 mm gap. A smaller diameter still requires path review. This example runs offline without Python.

![Render of the QCAM mesh for RPTU part 9 with the closest pin gap marked](island-pocket.png)

The render uses the engine's triangle mesh and face groups. [RPTU model credits and license](../examples/rptu/NOTICE.md) · [How the measurement works](step-inspection.md#pockets-with-islands)

The separate workshop examples use fixed geometry. Compare cutters with four magnet pockets in a published enclosure design. Then see how a tool that fits on screen can hit a vise in a separate camera fixture example.

**[Try the review log and inspection exercise](review-log.md)** · [Public file results](field-trial.md)

[Original fixture acceptance run](preproduction.md) · [Longer-term ideas and Open3D assessment](long-term.md) · [Operator research](operator-research.md) · [Concept art and prompts](concept-art.md)

## Try the Mac prototype

Open QCAM.app from the local build or the Mac archive. This development build is ad hoc signed for local testing. It has no Apple notarization. For another machine, build from source using the instructions below.

### Compare cutters on a STEP solid

In **STEP inspection**, click the floor of either slot on the sample plate. The green highlight covers a 32 × 8 mm slot, 7 mm deep. Try **Bridge example** to see a red obstruction 10 mm above a different pocket. Both examples run offline from bundled snapshots.

1. On the sample plate select a slot and choose **Compare cutters** or press **C**. Choose **Sample**. Click T22 to see the red outline of a 12 mm cutter across an 8 mm slot. **Esc** returns to the feature list.
2. For live STEP imports, install the local [STEP reader](step-inspection.md) once with `python3 scripts/setup_geometry.py` from the extracted folder. Use the **folder** button or drop [the original OpenPocket shell](../examples/openpocket/openpocket-shell.step) into the window. Select any 10.3 mm blind hole.
3. Choose **Compare cutters → Fusion JSON…** and open [pocket-review.json](../examples/pocket-review.json), or drop the JSON onto the selected feature. This example library is synthetic. Only T23 passes the size checks. Its planned reach is 18 mm. The recess is just 2.1 mm deep, but the shell rim sits 11.7 mm above its floor.
4. Enter `11` in **Measured reach** for T23. The result changes to **Review**. Clear the field to see the library result again. The [comparison guide](step-inspection.md#compare-a-library) explains the rules, skipped rows and limits.

**Size match** describes dimensions only. A separate motion check requires explicit tool, stock, fixture and path data. QCAM does not automatically place a STEP part in the example vise, rank cutters for production or generate instructions for a machine.

### Compare tools and save a review

Open **Workshop → Review log**. Compare Shop A’s T4 and T7. Both are 10 mm cutters. The planned lengths are identical but the simulated measurements differ by 8 mm. Select a row and choose **Inspect in 3D** to see where the holder overlaps the vise. In the log, save a decision and reason, then add a practice result. With the default 18 mm pocket, enter 18.070 mm and ±0.050 mm to see a 0.020 mm excess. These are invented values. Reopen the snapshot from **Saved reviews**. See the [guide](review-log.md) for data handling, limits and the next validation step.

### Inspect the fixed enclosure example

Choose **Workshop → OpenPocket → Import JSON** and open [examples/pocket-review.json](../examples/pocket-review.json). This synthetic exercise includes a tool with missing dimensions, one that's too large, one nominal fit, and a skipped row. Choose **Next tool** to compare the first three. Use **Review sheet** for the reason the fourth was skipped. Select **P1–P4** or click a pocket in **Top** view to inspect its diameter. Keyboard shortcuts **1**, **2** and **3** open the full enclosure, top and detail views.

The [OpenPocket design](../examples/openpocket/NOTICE.md) is a fixed example. The author describes it as unbuilt. The cutter outline compares diameters. A nominal fit checks a cutter smaller than 10.3 mm, at least 2.1 mm of cutting edge, and planned projection greater than 11.7 mm. The holder would stay above the rim under that last assumption. There is no ranking, machine travel check, stock, measured tool or fixture check for this shell. No workshop can be approved from these numbers.

### Compare the planned and measured setup

1. Choose **Workshop** if the inspector is open, then **Shop A**. Select **Section** or press **3**. The 10 mm cutter fits the pocket, but the wider holder overlaps the gold jaw. Red marks the predicted intersection.
2. Toggle **Planned** and **Measured**. The planned cutter extends 32 mm out of its holder. The simulated measurement is 24 mm. At full depth that turns 4 mm of clearance into 4 mm of overlap. The review uses both configurations even when displaying the planned one.
3. Choose **Compare T7**. This example assembly clears the jaw by 4 mm. Change actual jaw rise to 13 mm and it fails the example’s 2 mm gap requirement. Choose **Workshop** then **Shop B** to see the same job without T7. Open **Review sheet** to see why each tool was held or excluded. Choose **Shop A** again to reset the example.
4. Use **1** for the vise, **2** for the workcell, **F** to fit, and **Space** to play or pause the loading illustration. Drag to orbit, Shift-drag to pan and scroll to zoom. Press Return when done editing a field.

**This is a geometric study.** The camera fixture checks one endpoint beside one jaw in a pre-existing pocket. Its measurements and machine geometry are illustrative. No path, robot collision, tool retention, material, motion at a real work offset, cutting forces, controller settings or real-world safety are verified in that example. A candidate requires full engineering review. Only **Find tools** uses a trained model, for ordering simulated checks. There is no controller connection, machining output or editable CAD feature history. Live session edits are temporary. Saving a review explicitly keeps the measurements in a separate local history.

## Try a library

**Check the active source before planning.** After a rejected inspector library import, previous entries remain visible for reference. Select a library again to generate a slot plan. Opening a reference file alone leaves the current library unchanged.

1. From STEP inspection choose **Workshop → Set up a mill**. For a synthetic exercise use the name Fixture Lab, interface Example, and travels 300, 150 and 70 mm. Use vise A, planned jaw rise 10 mm and required gap 2 mm.
2. Choose [examples/library.json](../examples/library.json). Two flat end mills load and a drill is omitted. **Save and open workshop** creates a local snapshot. The 3D machine remains illustrative. Travel is used only as a minimum span check for the example pocket.
3. Enter measurements in mm, including for inch tools. For the first sample row enter measured stickout 24, holder diameter 34 and actual jaw rise 10. The same 4 mm overlap should appear. Use **Review sheet** to inspect the rules and copy a plain-text record if needed.
4. Choose **Workshop** to reopen a snapshot. Re-enter the physical measurements each time. **Import JSON** in the inspector replaces the library for the current session, preserving local fixture inputs while clearing assembly measurements. Switching shops discards unsaved measurements.

The local `qcam.shop/1` snapshots contain the machine and vise names, interface, axis travel, planned jaw height, required gap, tool numbers and supported dimensions. They are unencrypted JSON files saved under [Godot’s user data directory](https://docs.godotengine.org/en/stable/tutorials/io/data_paths.html) in `workshops/`. Back up this directory privately. Use a new snapshot to update the library. The review sheet may contain shop data. Copy it only to an appropriate destination.

- For a shop library use [Fusion’s export instructions](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-REF-LIBRARY-EXP-IMP.htm). Export an uncompressed JSON copy from Manufacture → Manage → Tool Library. Verify the geometry in Fusion before interpreting the results.
- For the active document, [QCAMExport](../fusion/QCAMExport) is a read-only Fusion script. Its version 2 JSON includes selected tool geometry, available holder segments, drawing-independent document setup and operation IDs, row links and path status. [Import instructions](open-files.md#from-fusion-to-qcam). Tested against a mock host only.
- The desktop importer reads up to 16 MiB and 5,000 entries under `data`. It accepts `flat end mill` rows in `millimeters` or `inches` with numeric geometry, equal `DC`, `SFDM` and any listed shoulder diameter, no segmented shaft and `LCF ≤ LB < OAL`. A nonzero or invalid taper (`TA`) or tip radius (`RE`) is unsupported. A missing value keeps the row in review until a person independently confirms a square tip and zero taper for that row. Confirmation lasts only for this session. The study interprets `LB` as planned length below holder. Repeated tool numbers are flagged for review, including conflicts with skipped rows. Confirm all fields against the originating library. See [example Fusion fields](https://forums.autodesk.com/t5/fusion-manufacture-forum/is-there-a-published-json-or-csv-fusion-360-tool-library-format/td-p/12397105). The inspector reports skipped rows separately from size mismatches. For a direct import, the review sheet lists the skip reasons. A workshop snapshot retains only the skipped count and row positions with available tool numbers.
- Store personal exports outside the source tree. The app requires no account or remote service. Fusion and LibreCAD are separate products and are not included.

## How the camera fixture calculation works

The plate measures 100 × 60 × 26 mm with a 42 × 24 mm pocket, 6 mm corner radii and a 7 mm wall beside the raised jaw. The demonstration requires the cutting edge to cover the entire wall depth. Example cutter diameters and cutting lengths are based on the [Haas tooling list](https://sales.haascnc.com/sites/default/files/autofs/SapDownloads/MonthlyPriceList/CE/EndUser/Haas%20Tooling%20Price%20Sheet.pdf#page=59). The assemblies and setup values are invented.

The screen treats the holder as a cylinder at its widest diameter. At the closest endpoint it computes the larger of two axis gaps in mm.

```text
vertical   = stickout − pocket depth − jaw height above part
horizontal = 7 + (cutter diameter − holder diameter) / 2
jaw gap    = max(vertical, horizontal)
```

A negative result means overlap on both axes. This is a conservative axis separation. The plate top is checked separately. A mismatch in otherwise adequate planned and measured dimensions also requires review. For each eligible assembly the score is the lesser of the plate and jaw clearances. The largest score wins, with ties resolved in source order. This ranking excludes cutting performance.

## Build and test

[Godot 4.8 stable](https://godotengine.org/download/archive/4.8-stable/) provides native desktop widgets, 3D meshes and animation in one runtime. Install matching export templates for your target. The standard engine suffices. Node is used for tests. Live STEP import also uses a separate Python environment with [CadQuery OCP 7.7.2](https://pypi.org/project/cadquery-ocp/7.7.2/). The workshop and inspection samples have no Python dependency. See [setup and verification](step-inspection.md) for the optional `--step` checks.

```sh
python3 -B scripts/check.py
godot --path desktop
```

The check runner uses Godot 4.8, Python 3.9+ and Node 22+ and honors `GODOT`. Set `BLENDER` to a Blender 5.3 executable and pass `--geometry` to verify both models. [The enclosure converter](../art/openpocket.py) checks the original shell and its display mesh. To regenerate it, run Blender with `--background --factory-startup --python-exit-code 1 --python art/openpocket.py -- --write`. The [model source](../art/build_cell.py) creates [the GLB](../desktop/models/cell.glb). To rebuild the visual parts run Blender with `--background --factory-startup --python-exit-code 1 --python art/build_cell.py`, then repeat the checks. Use the full Blender executable path on macOS.

On macOS build from the project root.

```sh
mkdir -p build
godot --headless --path desktop --import
godot --headless --path desktop --export-release macOS "$PWD/build/QCAM.app"
codesign --verify --deep --strict build/QCAM.app
```

On Windows set `GODOT` to the full path of the Godot 4.8 stable console executable, then run [build-windows.cmd](../build-windows.cmd). Keep the generated EXE, PCK, notices and examples together. The Windows x64 binary was cross-built on Mac. Native Windows verification remains open.

The separate [browser worksheet](../index.html) opens locally and offers a printable 2D review. [camera-nest-mm.dxf](../examples/camera-nest-mm.dxf) is a 2D sketch for inspection in [LibreCAD](https://librecad.org/) or [Fusion](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-INS-DXF.htm). Select millimetres and verify the 100 mm outline on import. It has no depth or machining operations.

## License

The [two RPTU examples](../examples/rptu/NOTICE.md) are licensed under CC BY 4.0. Include their attribution with the inspection snapshot and illustration.

Toolbar glyphs use [Lucide](LUCIDE-LICENSE.txt). QCAM code is available under the [MIT license](../LICENSE). The original shell STEP and STL files and the display GLB are separately licensed under [CERN-OHL-P-2.0](../examples/openpocket/LICENSE.txt). Keep the [OpenPocket notice and source files](../examples/openpocket/NOTICE.md) and [Godot and third-party notices](GODOT-LICENSE.txt) with distributed builds.
