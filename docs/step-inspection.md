# STEP inspection and cutter comparison in QCAM 0.11

Pick a surface in the 3D model to see the dimensions the CAD file supports. The geometry comes from the local [Open CASCADE STEP reader](https://dev.opencascade.org/doc/refman/html/class_s_t_e_p_control___reader.html) through [CadQuery OCP](https://github.com/CadQuery/OCP). Feature names are inferences. Always compare with the source drawing and review unclassified faces.

## Try it

1. On [Home](start.md), choose **Sensor plate** under **Examples** to start STEP inspection. From the workshop, use the top bar to return. **Sample plate** has one pocket, two slots, three blind holes and four through holes. Select the side hole to see the setup direction and depth warnings.
2. Select **Bridge example**. A red marker joins a sample point at the pocket opening to a surface 10 mm above it. The pocket itself is 10 mm deep. Rotate the model to see the difference. Both sample views use local snapshots exported from the included [plate](../examples/sensor-plate.step) and [bridge](../examples/bridge.step).
3. After installing the reader, drop one STEP file into the workshop or inspection view. Alternatively use **Open file…** with Command–O on Mac or Ctrl–O on Windows in the inspection view. Try [the published enclosure](../examples/openpocket/openpocket-shell.step) or a [motion check](motion.md).
4. Click a visible wall or floor to select the feature. Click any unclassified surface to switch to **Faces**. Select **Features** to return. Through holes have empty centres. Click the cylindrical wall at an angle or use the list.
5. Drag to orbit, Shift-drag to pan and scroll to zoom. Keys **1**, **2** and **3** select isometric, top and front views. **D** focuses the current selection, **F** fits the part and **Esc** returns to the workshop. Loading or canceling a part leaves workshop measurements untouched.

The [adaptive inspector and slot planner](slot-planning.md) explain which measurements control each view and when **Plan slot** is available.

## Pockets with islands

An island is material standing above the pocket floor. Choose **Island pocket** in STEP inspection to open the bundled view of [RPTU part 9](../examples/rptu/9.step). Click a gold pin or island for its height. Press **D** for detail at the measured gap, **F** to fit or **1** to orbit from an isometric view. Use **Faces** to inspect any individual surface. [Model credits](../examples/rptu/NOTICE.md)

| Part | Recognized geometry | What limits the comparison |
| --- | --- | --- |
| [RPTU 7](../examples/rptu/7.step) | 70 × 70 mm outer profile, R3 corners, 10 mm depth. One 6 mm high island. | The island-to-wall gap is about 8.58 mm. Twice the corner radius is smaller, so the diameter screen uses 6 mm. The corners are arcs of one pocket. |
| [RPTU 9](../examples/rptu/9.step) | Round 75 mm pocket, 8 mm depth, four curved islands and four 4 mm pins, all 6 mm high. Four separate blind holes. | The smallest gap between distinct floor boundaries is 8 mm between two pins. With **Compare cutters → Sample**, three cutters need review and three are excluded. |

The local reader follows each inner floor boundary to an upward, planar cap. It accepts vertical planar walls, cylinders and certain ruled spline walls with matching XY control points. Floor area plus the projected areas of the caps must agree with the filled outer profile. A drilled or interrupted cap, a tapered wall, a downward hole in the floor or more than 24 islands leaves the pocket unclassified. Its faces remain inspectable.

The reader uses Open CASCADE distance queries on the STEP boundary curves. It checks both island-to-wall and island-to-island pairs and reports the smallest distance found. A segment shows one pair of points at the floor. The cutter ring is drawn at the segment midpoint. Both annotations remain visible through geometry. A separate overhead obstruction takes display priority. If a distance check fails, the midpoint falls outside the floor or the solid exceeds the budget of 1,200 pair queries, the affected gap stays unknown.

For a single cutter covering the whole floor, the smaller of a verified outer corner limit and the measured gap controls the diameter screen. A tool that exceeds a known limit can be excluded. **All other island cases stay in Review**. The gap omits narrow passages on the same boundary, local curvature, holder clearance and the swept motion of the assembly. It cannot establish that a tool reaches the entire floor. No machine command is generated.

In the local reader output, a pocket may include `floor_area` in mm², `islands` and a nullable `gap`. Island face lists start with the cap and continue with walls. Heights are measured from the floor. `gap.between` refers to the outer boundary as 0 and islands as 1…n. `start` and `end` are XYZ locations in mm. Face indices refer to this import only. Older snapshots still work.

## Compare a library

**Check the source shown in the panel.** After import rejection, previous rows remain for reference. Choose a library again before planning. [Open zipped tools and document snapshots](open-files.md).

For a complete movement sequence on a defined setup, use [Find tools](tool-selection.md) in Motion check. The feature screen below only checks dimensions.

Select a feature, then choose **Compare cutters** or press **C**. Choose **Sample** for the [bundled fictional tools](../desktop/geometry/sample-library.json). The plate, bridge and sample tools work without Python. On the sample plate, try T22 in a slot. Its 12 mm ring extends beyond the 8 mm opening. Switch to the pocket. The same cutter now lands exactly on the diameter limit for an R6 corner and requires review.

Choose **Fusion JSON…** to open a [Fusion tool library export](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-REF-LIBRARY-EXP-IMP.htm), or drop a single JSON file on the selected feature. Check the library name before interpreting the results. A failed import leaves the previous library in place. Click the skipped count for reasons. The [import rules](handbook.md#try-a-library) accept a limited set of straight flat end mills. Inch dimensions are converted to mm.

With a saved workshop open, **Workshop** in the comparison panel uses a copy of its current library. The copy starts without fixture measurements or tip confirmations. Choose **Previous**, **Next** or another feature in the model to keep inspecting the same cutter. **Measured reach** is the distance from cutter tip to holder nose in mm. Enter the measurement for that assembly only. Return leaves the field and **Esc** leaves the comparison. Measurements and tip confirmations stay with their row in memory until the library is replaced or reloaded or the app closes. Re-entering inspection with the workshop library active reloads that copy. Nothing updates the original JSON, STEP file, saved workshop or review log.

### What counts as a size match

The [comparison code](../desktop/geometry/cutter_screen.gd) applies a conservative full-wall dimensional screen. QCAM defines these rules. The size match rules below apply to features without islands. See [Autodesk's milling tool reference](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/GUID-A0197982-0082-45AF-B848-8D62CAF57C49.htm) for the tool dimensions.

| Check | Rule for a size match |
| --- | --- |
| Opening | The model shows a supported +Z opening with no unresolved access warning. Through holes require both ends checked. |
| Cutter diameter | Smaller than the hole diameter, round-ended slot width, or the lesser of width and twice the inside corner radius of a rounded rectangle. Exact fits and values within 0.00001 mm of the limit require review. This numerical guard is independent of machining tolerances. |
| Flute length | The cutting edge covers at least the entire wall depth. |
| Planned reach | The tip-to-holder length exceeds the distance from the feature floor or lower end to the highest Z of the part. Keeping the holder above the whole model can flag setups that an actual holder could reach. |
| Measured reach | Optional. If supplied, it must agree with the planned value within the numerical guard, cover the cutting edge, leave length to hold and clear the part top. Blank means only the plan was checked. |

**Excluded** means the cutter exceeds a known diameter limit or the cutting edge falls short under this policy. **Review** covers unresolved cases such as a duplicate number, unknown tip shape, a changed projection, a side opening or an obstructed feature. A definite size failure takes precedence. **Size match** leaves the actual mounting, material, stock, holder, fixture, tolerances and entire motion to verify. Rows retain source order within each group. The ring displays cutter diameter at the reference point. It gives no swept clearance or toolpath. No row authorizes machining.

### Reproduce the shell example

Open [openpocket-shell.step](../examples/openpocket/openpocket-shell.step) with the local reader and select a 10.3 mm blind hole. Load [pocket-review.json](../examples/pocket-review.json). T21 needs tip verification, T22 is too large, T23 passes on the listed dimensions and T24 is skipped because no length remains to hold. The recess is 2.1 mm deep. Its floor is 11.7 mm below the rim. Entering `11` for T23 moves it from **Size match** to **Review**. Clear the field to use its 18 mm plan again.

We also paired the shell's ten detected features with two [public libraries](field-trial.md#what-happened-with-public-fusion-files). Each pair represents one imported row checked against one feature. The public inventories are unrelated to the shell. No one has confirmed a physical machining result.

| Library | Imported / total rows | Pairs | Size match | Review | Excluded |
| --- | ---: | ---: | ---: | ---: | ---: |
| Synthetic pocket review | 3 / 4 | 30 | 4 | 10 | 16 |
| FRC 2052 Omio | 8 / 14 | 80 | 0 | 48 | 32 |
| Community Carbide 3D | 0 / 10 | 0 | 0 | 0 | 0 |

The four matches are the same T23 against four magnet seats. All eight imported Omio rows lack tip data. The Carbide file had no supported rows, so its zeroes describe missing comparisons.

## Install the optional STEP reader

The desktop bundle includes the reader source. Opening new solids requires a separate per-user Python environment. The setup script fetches a binary wheel for [cadquery-ocp 7.7.2](https://pypi.org/project/cadquery-ocp/7.7.2/#files) from the Python package index. Pick a compatible 64-bit CPython build from the wheel list. Allow space for the numerical libraries. A new machine needs internet access during installation. Live inspection runs locally after setup. The reader installation on the development Mac was tested with CPython 3.9.6 on Apple Silicon and a checksum-verified wheel installed offline. A fresh online setup and Windows installation have not been exercised.

From the extracted project directory on macOS, run

```sh
python3 scripts/setup_geometry.py
```

On Windows with CPython 3.11 and the Python launcher, run

```powershell
py -3.11 scripts/setup_geometry.py
```

The script creates `~/.qcam/ocp-7.7.2` or the equivalent in the Windows user profile. To repair an incomplete installation, close QCAM, move just this environment aside and run setup again. The Godot workshop data directory is separate.

## What a measurement means

- Model XYZ uses the imported part coordinates, with +Z treated as the top. Numbers are shown in millimetres. The tests include an inch STEP conversion. Neither coordinates nor the displayed axis set a work offset.
- A cylindrical wall must have complete circular ends and consistent area. Split rim arcs are grouped. Two local planar openings give a through hole. A planar opening and a flat disk give a blind hole. A through hole may connect into another cavity. A complex end yields a **bore segment** with a wall span. The axis can be unknown. This does not infer a drill type, threads, finishing allowance or a full drilling depth.
- A **pocket** requires a closed flat +Z floor with simple vertical walls and a common planar rim. A **slot** also needs two matching half-round ends and two straight sides. The cutter check only uses slot or rounded rectangle dimensions after verifying equal radii, arc angles, straight sides, tangency and area. For other pockets the displayed XY spans may overstate the available width and cannot yield a size match. The XYZ reference for a concave pocket is a point over the interior. Floors interrupted by supported islands use the checks above. The engine skips internal void shells, other interrupted floors, many fillets, through slots and nonstandard geometry. Plane normals, areas, cylinder radii and other face measurements remain available.
- The depth warning uses three times diameter or slot width as a review heuristic. A side-facing opening triggers a setup reminder. Neither rule determines machinability.

### Obstruction checks

The [reader](../desktop/geometry/step_engine.py) casts lines along the outward local axis from each supported opening using the [Open CASCADE surface intersector](https://dev.opencascade.org/doc/refman/html/class_int_curves_face___shape_intersector.html). It samples the centre and two rings of a bore or a floor reference plus a 7 × 7 grid clipped to a pocket. Both ends of through holes are considered. An opening already at the directional part bound has no model extent ahead. Bore segments have no access verdict. The reader stops at 5,000 rays per part and marks unfinished checks.

Red shows an intersecting line and the nearest sampled hit distance from the rim for that end. The annotation can be drawn over intervening material. A thin wall or overhang between samples can be missed. A hit on one line does not establish that every approach is blocked. These lines test the part alone. Cutter comparison uses the access results and separate dimension checks. There is no CNC output.

### File handling

Use trusted local STEP Part 21 solids up to 16 MiB, 4,000 source faces and 180,000 display triangles. Assemblies and multiple roots are unsupported. The [desktop worker](../desktop/geometry/step_import.gd) runs Python in isolated import mode with a 90-second timeout. It rejects responses above 32 MiB. This separates failures from the viewer but provides no OS security sandbox or hard memory limit. The source file is opened read-only. The worker runs a temporary copy of the bundled reader script so the script size does not consume the Windows process command line. Godot releases the script file at completion or cancellation. A temporary unencrypted `.qpart` mesh and measurement file in Godot user data is removed on normal completion or cancellation. An interrupted process may leave a file there. The app does not transmit parts or call an AI service.

## Evidence and limits

The original [OpenPocket parameters](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/cad/openpocket_cad.py) specify four magnet seats at X ±21 and Y ±13 mm, diameter 10.3 mm and depth 2.1 mm. The reader recovered all four plus four 1.6 × 6.5 mm boss holes at X ±35.2 and Y ±20.05 mm. This is a drawing-independent comparison to the published design parameters. The author reports an unbuilt design.

The following results are repeatable import checks on five [OpenPocket](https://github.com/TanskiSzymon/open-pocket) and seven [Original Prusa i3](https://github.com/prusa3d/Original-Prusa-i3/tree/MK3S/Printed-Parts/STEP) files. Counts describe the reader output. There were no recognized slots in these twelve files. The regression checks bounds, face and feature counts, plus the presence of a matching source cylinder radius for each reported bore diameter. The counts are an observed baseline. There is no independent drawing validation for every part, completeness score or physical trial.

| Source | XYZ bounds in mm | Faces | Blind | Through | Pockets | Segments |
|---|---|---:|---:|---:|---:|---:|
| [LCD-knob.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/LCD-knob.stp) | 31.2981 × 36.1407 × 8 | 64 | 0 | 0 | 0 | 1 |
| [extruder-motor-plate.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/extruder-motor-plate.stp) | 48 × 54.85 × 11 | 208 | 1 | 0 | 1 | 5 |
| [fs-lever.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/fs-lever.stp) | 11.675 × 20.7656 × 9.75 | 46 | 0 | 0 | 0 | 1 |
| [openpocket-button-cap.step](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/export/openpocket-button-cap.step) | 6.2 × 3 × 6.2 | 8 | 1 | 0 | 0 | 0 |
| [openpocket-lid.step](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/export/openpocket-lid.step) | 78.2 × 46.2 × 2 | 357 | 1 | 14 | 1 | 4 |
| [openpocket-rf-insert.step](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/export/openpocket-rf-insert.step) | 12.8 × 34.8 × 2 | 24 | 0 | 0 | 0 | 0 |
| [openpocket-shell.step](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/export/openpocket-shell.step) | 80 × 48 × 12.6 | 971 | 8 | 1 | 0 | 1 |
| [openpocket-tray.step](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/export/openpocket-tray.step) | 76.15 × 44.1 × 7 | 154 | 0 | 0 | 0 | 0 |
| [y-belt-holder.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/y-belt-holder.stp) | 21.5 × 26.44 × 18 | 141 | 0 | 2 | 0 | 2 |
| [y-belt-idler.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/y-belt-idler.stp) | 23 × 34 × 25 | 143 | 0 | 2 | 0 | 4 |
| [y-motor-holder.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/y-motor-holder.stp) | 42 × 48 × 19 | 175 | 0 | 2 | 0 | 4 |
| [y-rod-holder.stp](https://github.com/prusa3d/Original-Prusa-i3/blob/MK3S/Printed-Parts/STEP/y-rod-holder.stp) | 27.9546 × 17.375 × 10 | 110 | 0 | 0 | 0 | 7 |

Only the OpenPocket shell from this table is redistributed, with [its notice and license](../examples/openpocket/NOTICE.md). To rerun the full corpus, place the twelve linked files under `private/bench/` with the names shown. [The checker](../scripts/check_parts.py) verifies their Git blob IDs and rejects changed inputs.

## Reproduce the tests

From a source checkout after setup, run

```sh
python3 -B scripts/check.py --step
godot --headless --path desktop --script res://test_library.gd -- "$PWD/examples/pocket-review.json" "$PWD/examples/openpocket/openpocket-shell.step"
"$HOME/.qcam/ocp-7.7.2/bin/python" -B scripts/check_parts.py
```

Add `--geometry` to the first command to check Blender meshes. The second command reports library totals and a separate summary for the imported solid. The third requires the public files described above. The Windows equivalent interpreter is `%USERPROFILE%\.qcam\ocp-7.7.2\Scripts\python.exe`. The [STEP tests](../tests/test_step.py) generate solids in temporary directories. Run [make_step_example.py](../scripts/make_step_example.py) with the same environment to regenerate the two original STEP examples and all three inspection snapshots. The desktop checks cover actual file transfer into the viewer, picking at three window sizes, cancellation and error recovery.

### How to use a second model

Keep one owner for the implementation and acceptance checks. Give an independent reviewer only a small geometry problem and ask for counterexamples, expected coordinates and a failure mode. For the initial reader Gemini Neon High proposed an overhung bore, a bridged pocket and a concave pocket control. Convert useful suggestions to deterministic fixtures. The tests verify a 15 mm overhead hit, a 10 mm bridge hit and a marker outside the solid peninsula. The local code review separately identified a sealed cavity and the wrong approach direction for an underside countersink. For 0.6, Gemini 4 Neon High reviewed a synthetic dimensional problem. Regression tests check a quarter-inch cutter against an R3.15 corner, short flutes and a holder exactly level with the part top, and a nominally flat tool whose geometry specifies a radius or taper. No model decides whether to run a machine.
