# Continuous motion checks

QCAM can [generate a roughing path](slot-planning.md) for a supported slot. Generated and imported paths use the same motion checker.

**Find tools** or **L** opens [tool selection](tool-selection.md) on the same motion. **Original** restores the job's initial assembly.

Choose **STEP inspection → Motion check**. Press **R** to replay or pause, select a move to jump to its end, or drag the slider to scrub the checked portion. The dotted line shows the tip path. Press **D** for detail and **F** to fit. Switch between **Show stock** and **Show part** to see what remains and what the design protects. **Inspect part** or **Esc** opens the STEP inspector. Reopen the motion file to replay it again.

![Two views of the same tool position. The red holder reaches the gold clamp on the left. The blue holder sits above it on the right.](motion.png)

*Render from the bundled geometry at the reported contact. Stock reflects completed moves only. The two views share a tip position. Projection is 18 mm on the left and 24 mm on the right.*

## Two experiments

**Holder and clamp** · The [clamp job](../examples/clamp.qsweep) uses the [sensor plate](../examples/sensor-plate.step). A Ø6 mm cutter removes a 108 × 6 × 3 mm channel, or 1,944 mm³. The next move repositions outside the stock. On move 3 the tip travels from X = 62 to −62 at Y = 26 and Z = 17. Both endpoint poses miss the clamp. The holder has radius 12 mm and its nose is at Z = 35. The clamp rises to Z = 39.

The near corner of the clamp is at X = 1 and Y = 35. The first touch should occur at X = 1 + √(12² − 9²), or about 8.937 mm. The solver brackets it at 42.8% of the move. The interrupted cut contributes no volume to the replay and move 4 stays unchecked.

Select **24 mm**. The tool tip stays put and the modeled holder nose rises to Z = 41. This run completes four moves and removes 3,888 mm³. The comparison changes only the exposed shank length. It makes no claim about available tool length, retention or deflection.

**Cutter and pin** · Install the [local STEP reader](step-inspection.md), then drop [pin.qsweep](../examples/rptu/pin.qsweep) onto QCAM. Keep it beside [9.step](../examples/rptu/9.step). The [public RPTU model](../examples/rptu/NOTICE.md) has an 8 mm gap between two pins. The path and tooling are synthetic. A 6 mm cutter plunges into the pocket and moves at X = 1.2. The cutter touches a pin near Y = −4.6 even though both endpoints miss it. In a copy alongside the STEP file, change all four X values from 1.2 to 0 and reopen it. The centered pass completes. Try **Top** and **Show stock** to compare with the finished part.

## Check a local job

Copy the clamp example and its STEP file to a separate project folder. Edit the UTF-8 JSON and keep the `.qsweep` extension. Choose **Open file…** or drop the motion file. The local worker reads the referenced STEP solid for each run. The bundled clamp replay uses a saved result and requires no Python. No controller commands or Fusion toolpaths are imported. Tool dimensions, coordinate alignment and path must be supplied explicitly.

| Field | Contract |
| --- | --- |
| `schema`, `units` | `qcam.sweep/1` and `mm`. All positions are absolute in the STEP reader's millimetre frame. +Z points from tip to holder. |
| `part` | One local STEP filename in the same folder, no paths or symlinks. Use the same origin and orientation for every input. |
| `stock` | Axis-aligned box [xmin, ymin, zmin, xmax, ymax, zmax] enclosing the finished solid. Starts full. |
| `fixtures` | Up to 12 boxes. Each has a unique `name` and a `bounds` array in stock format. Fixtures may touch the stock boundary. Interior overlap with initial stock is rejected. |
| `tool` | Three coaxial cylinders. `diameter` and `flute` give cutting diameter and axial cutting length. `shank_diameter` extends from the flute end to `projection`, measured from tip to holder nose. `holder_diameter` and `holder_length` describe the holder. All sizes 0.01–2,000 mm, with at least 0.01 mm exposed shank. |
| `compare_projection` | Optional second tip-to-holder distance. Each run starts with fresh stock. |
| `start` | [x, y, z] of the flat tip centre. Start outside the stock. |
| `moves` | 1–32 records with `mode` of `cut` or `travel` and `end` in tip coordinates. Straight XY at fixed Z, or vertical Z at fixed XY. Minimum length 0.01 mm. |

No extra or duplicate fields. Coordinates are limited to ±100,000 mm. Use local coordinates near the part to reduce display rounding. Limits include a 64 KiB motion file, 16 MiB STEP, 32 MiB serialized result and 90 seconds per worker. Invalid inputs, failed kernel operations and interrupted reads keep the previous view with an error or cancellation message.

## What the engine computes

- Open CASCADE builds the full swept solid for each cylinder. An XY sweep is an extruded capsule with semicircular ends. A vertical sweep is a longer cylinder. The rendered triangles and playback frames do not decide collisions.
- Contact within 0.00001 mm of the finished STEP solid or a fixture triggers review, including intended finishing contact. For stock, the test requires solid overlap. A coincident channel wall alone is ignored. During travel all sections are checked against remaining stock.
- For cuts only the flutes remove material. A downward plunge lets a trailing shank enter material already cleared by the flutes. A wider shank can still collide. Every accepted subtraction must produce valid topology and agree with the independently computed intersection volume. The viewer switches stock meshes at completed move boundaries. During a move it shows the previous stock.
- A full sweep that intersects an obstacle is narrowed by bisecting swept prefixes. The remaining interval along the path is at most 0.005 mm. This is a numerical stopping rule. The solver reports one conflict if several occur in that interval. For part and fixture hits it marks a nearby obstacle surface from the last clear pose when available. Otherwise it marks the tip. The endpoint note concerns the reported pair only.
- No arcs, ramps, rotations, noncylindrical tool profiles, machine structures, controller behavior, offsets, clearances, cutting forces or measured setup uncertainty are checked. Playback speed is illustrative. A completed run with no conflict gives no machining approval.

Run `python3 -B scripts/check.py --step` to include the motion checks. The [tests](../tests/test_sweep.py) include known channel volumes, re-entry, fault handling, the public pin exercise and an independent point-to-rectangle distance calculation over 256 seeded cases. To regenerate the bundled replay and library results from the project root, run the following command. It replaces the bundled clamp snapshot.

```sh
~/.qcam/ocp-7.7.2/bin/python -B -c 'from scripts.make_step_example import motion_snapshot; motion_snapshot()'
```
