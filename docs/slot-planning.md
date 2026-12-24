# From a selected feature to a checked path

Open QCAM. The plate is a demonstration solid. Orbit with a drag, pan with Shift-drag and press **F** to fit. The inspector changes as you select geometry. Camera controls, the feature list and the place to look for warnings stay put.

| Select | What becomes relevant |
| --- | --- |
| A flat face under **Faces** | Area, XYZ span, normal, a projection when available, **Face on** and a link to its recognized feature when known |
| A side hole | Diameter, depth and a section. **View opening** aligns the camera with the bore. |
| A through hole | **Opposite end** moves to the far opening. |
| **Island pocket** | Island count, floor area and minimum measured gap. **View gap** locates the limiting pair when known. |
| **Bridge example** | **View block** shows a detected overhead obstruction from the side. |
| **Sample plate → Slot 1** | **Centreline** shows the 24 mm line between the rounded ends. **Show 2 alike** highlights the other slot too. Each needs its own clearance check. |

## Try the default path offline

1. From **Sample plate**, choose **Slot 1 → Plan slot** or press **P** on the slot. Use the sample library and T23, a 6 mm flat end mill.
2. Choose **Generate and check**. Press **R** to replay or pause. Scrub the moves and switch between **Show stock** and **Show part**. The unchanged sample uses a bundled result from the geometry engine.
3. The slot is 32 × 8 mm and 7 mm deep. The simulated cutter plunges at one end, cuts along the centreline, then alternates ends for successive layers. Three layers of 2.25 mm reach Z 13.75, 11.50 and 9.25 mm. The last move lifts to Z 21 mm. The centre channel leaves 1 mm at each wall and rounded end, plus 0.25 mm at the floor. About 533 mm³ of the designed slot remains uncut.
4. **Inspect part** returns to the selected slot. **Find tools** in the motion view compares other assemblies on the same moves. See [tool selection](tool-selection.md) for the limitations of that comparison.

## Introduce a conflict

Install the [local STEP reader](step-inspection.md) once for changed inputs and your own STEP files. From the extracted project folder on Mac, run `python3 scripts/setup_geometry.py`.

On **Slot 1** with the default T23 setup, enter `-46,-1,16,-43,1,32` as the extra fixture. The six millimetre coordinates are minimum X, Y, Z followed by maximum X, Y, Z in the part frame. Generate again. The holder intersects the box along the first horizontal pass even though both endpoints clear it. The check stops and withholds **Copy path**. Return via **Inspect part**, clear the box and rerun to compare.

For a completed original plan, **Copy path** puts a [simulation job](motion.md) on the clipboard. Save the JSON as a new `.qsweep` beside the referenced STEP file, such as [sensor-plate.step](../examples/sensor-plate.step). Reopening it checks that file and those moves again. The job does not contain a permanent copy of the part, library or planning history.

## What the engine assumes

- Start from an unobstructed closed top slot along +Z, with straight tangent walls, two semicircular ends, a planar floor and no islands. The centreline comes from the two arcs, including when the slot is rotated in XY. Live planning reopens the STEP bytes and checks the selected revision before regenerating geometry.
- A fresh STEP assumes a solid rectangular blank at the part bounds with no fixtures. Opening **Inspect part** from a motion job preserves its initial stock box and fixtures. Each plan starts again from the blank. Previous simulated cuts do not accumulate.
- Use **Compare cutters** to load a [Fusion JSON library](step-inspection.md#compare-a-library). Verify the source and selected row. An unsupported inspector import blocks generation until the library is selected again. Without a carried selection the planner prefers the first eligible tool in list order. The reach comes from the library. The shank is modeled at cutter diameter. The initial cylindrical holder is Ø24 × 26 mm. Confirm the actual assembly independently.
- The maximum depth per layer defaults to 2.5 mm. The engine divides the cut evenly into 1–15 layers, requires flute coverage from the stock top, leaves at least 0.05 mm radially and on the floor, and retracts 5 mm above stock by default. These are simulation inputs.
- The [motion checker](motion.md) checks the swept volumes between endpoints. A separate check compares removed volume after each completed move with the geometry of a circular plunge or a full centre pass. For the sample, the expected removal is (24 × 6 + π × 3²) × 6.75 ≈ 1,162.85 mm³. A disagreement with the stock calculation withholds the result.

This is a geometric roughing study. It assumes a straight plunge and omits entry suitability, chip evacuation, forces, speeds, feeds, work offsets, machine travel and finishing. It produces no G-code and approves no setup for cutting.

## Extending the interface

[Selection model](../desktop/geometry/selection_model.gd) composes labelled values, a diagram type and action IDs from measured properties. [Selection sheet](../desktop/geometry/selection_sheet.gd) reuses controls, projects face triangles and dispatches known actions. The hole section is a schematic. Complex or degenerate projections may be omitted. The interface uses local rules. File contents and model predictions cannot supply executable UI code.

For another feature, define the evidence and units that distinguish it, the fallback when evidence is missing, and the actions supported by the checker. Preserve inspection on unknown geometry. Test switching between similar features, stale overlays and short windows in [desktop checks](../desktop/test_desktop.gd). Pair each new operation with a known result, a conflicting setup and an unsupported case, as in [slot tests](../tests/test_slot_plan.py).
