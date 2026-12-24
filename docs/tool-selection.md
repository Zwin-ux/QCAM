# Find tools for a fixed path

The cutter diameter determines how wide a straight pass cuts. Projection is the distance from the tip to the holder nose. Flute length is how much of the cutter can remove material. Three tools can share a diameter and behave differently because those other two lengths change.

## Replay the included job

1. Choose **STEP inspection → Motion check → Find tools**. **L** toggles tool selection. The sample is a saved run with the [five-row library](../examples/motion-library.json), [clamp job](../examples/clamp.qsweep) and [sensor plate](../examples/sensor-plate.step). The job, assembly dimensions and library are invented.
2. Select a tool, then press **R** to replay or pause. The list starts with the model's proposal. QCAM selects the first candidate in that order after all checks finish. The selected row may differ from both the model pick and the candidate as you explore. Hover over a row for the source row, flute and overall length.
3. Select **2 skipped** for exclusions. **Original** or **Esc** restores the original assembly. **Inspect part** exits motion review.

| Tool | Projection | Flutes | What the geometry check finds |
| --- | ---: | ---: | --- |
| T27 | 24 mm | 10 mm | Completes all four moves and removes 3,888 mm³. Candidate for review. |
| T32 | 28 mm | 2 mm | Shank enters uncut stock on move 1. The cut is 3 mm deep. |
| T23 | 18 mm | 10 mm | Holder contacts the side clamp 42.8% through move 3. |
| T37 | 28 mm | 16 mm | Skipped. Its 8 mm diameter would change the 6 mm cut. |
| T40 | 24 mm | 10 mm | Skipped. Radius and taper are absent. |

![The red T23 holder contacts the clamp and the blue T27 holder sits above it](motion.png)

## Use a Fusion export

Install the [local reader](step-inspection.md) once. Open a [motion file](motion.md) or use the included clamp. Drop a single Fusion library JSON on the motion viewer, or press **L** and choose **Open library…**. Start with the [example file](../examples/motion-library.json) to recompute the saved example. The existing [Fusion export script](../fusion/QCAMExport) produces a [local export of tools, holders and operation links](open-files.md). It has only been tested in a mock host.

**Current** or **Inspector** reuses the feature inspector library. A row with missing tip information can only pass that check after explicit square-tip and zero-taper confirmation on the same inspector row. A conflicting measured projection blocks that row. Direct file imports start fresh. Check the displayed source. Workshop measurements from unrelated fixtures are never transferred.

- The existing [import rules](handbook.md#try-a-library) apply. Each assembly also needs a unique positive tool number below 100,000. Duplicates include skipped rows. Dimensions convert to millimetres. The path requires the original diameter within 0.00000001 mm for conversion rounding. Projection must leave exposed shank and length to grip. The model uses the library's LB as planned projection. Verify the reference and measured assembly separately.
- A single cylindrical holder diameter and length come from the job for **every** tool. QCAM assumes the same holder envelope. If a library row supplies a holder it must be a matching single cylinder. Other supplied profiles are held. Compare only tools intended for that setup. Fixture boxes, stock, work coordinates and every tip position also stay fixed.
- Compare 1–12 eligible rows at a time. Larger batches require a smaller export. No silent truncation. A source with zero eligible rows clears the candidate and shows the original job. A malformed file, cancellation, worker failure, time limit or changed STEP/job leaves the previous view with a message. Check the source before reading a result.
- The local worker gets numeric dimensions and tool numbers. It checks that the job and STEP match the earlier import. Each run starts with fresh stock. A conflict, an unfinished path or zero removal disqualifies a candidate. The full comparison must return before results appear. No external AI service or new runtime dependency is required.

**Try a failed proposal.** Open [pin.qsweep](../examples/rptu/pin.qsweep) beside the [RPTU solid](../examples/rptu/9.step), then drop the same sample library. The model proposes T27. No tool completes the offset path without a conflict. The model does not see individual pins. See the [pin experiment](motion.md#two-experiments) and [part credits](../examples/rptu/NOTICE.md).

## Evidence and limits

The [local logistic model](../desktop/geometry/proposal.py) predicts check order from rough bounding boxes, using normalized vertical margins for shank and holder and the smaller margin. It has no tool names, STEP faces, material data or cutting history. A stable tie preserves library order. [Open CASCADE sweeps](../desktop/geometry/sweep.py) decide which proposed assemblies have a modeled conflict. Every eligible assembly gets checked, so the model currently saves no simulation time.

The [training script](../scripts/train_proposal.py) creates 80 single-pass setups with four tools each. Labels come from simulated outcomes. It tests on 40 separate diagonal setups with different diameters. In 33 of those setups some tools completed the pass and others collided. The table counts first picks that completed the pass on those 33 setups. The other seven could not distinguish the selection methods.

| First pick | Completed |
| --- | ---: |
| First row in generated order | 13 / 33 |
| Longest projection | 22 / 33 |
| Largest minimum estimated margin | 32 / 33 |
| Trained model | 32 / 33 |

The model tied the simple margin rule in this small synthetic test. There is no evidence of a real shop advantage yet. The two [public libraries](field-trial.md) tested against the clamp produced zero eligible rows. The Carbide example had 10 skipped rows and Omio had 14, including eight missing tip or taper data. These are limitations of the inputs and scope. No physical cuts were performed.

Reproduce the experiment from the project root after installing the reader. The command prints the fitted weights and counts without changing the shipped model.

```sh
~/.qcam/ocp-7.7.2/bin/python -B scripts/train_proposal.py
python3 -B scripts/check.py --step --geometry
```

**Candidate** means the given geometry completed this one modeled path with nonzero removal. It does not establish finished dimensions, workholding, material suitability, machine travel, feeds, speeds, tool retention or machining safety. There is no NC output. The next useful test is a reviewed historical job with identified tools, measured holders, path and actual outcome.
