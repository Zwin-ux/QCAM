# QCAM · holder comparison and package tests

The [suite plan](suite.md) supersedes this narrower milestone. These regression gates still apply.

**Working goal** · Deliver a local Mac-first QCAM beta candidate. From an extracted build, make one synthetic holder collision understandable in under a minute. Compare two same-diameter cutters at the identical tool tip and camera, explain first contact, untested motion and assumptions, and save a private offline comparison. Recheck with a real STEP and an edited Fusion JSON locally. Exercise failure, keyboard, compact UI, geometry and packaging. Provide a reproducible demo and pilot protocol. Distinguish tested builds, customer evidence and unresolved release risks. Preserve the public open-source alpha and trailer as a separate release milestone.

## The decision

A Fusion programmer needs a reason to reopen an operation after a cutter changes. Ask them to choose between two Ø6 mm assemblies on the same path and point to the evidence. The example isolates projection. A user's two tools can differ in several dimensions. A separate [repeat-job review](alpha.md#repeat-job) checks operation links and measurement provenance. A motion result alone establishes neither.

## Build in this order

| Gate | Shippable behavior | Evidence required to advance |
| --- | --- | --- |
| B1 · See the problem | From the sensor plate open one offline example. Start at the first holder contact. | Home → Sensor plate → Holder contact reaches T23, move 3 at 42.8%. Both endpoints miss contact. No Python, account or key needed. Verify keyboard and 1024 × 680. |
| B2 · Isolate the change | Match a stopped run with an independently completed cut. Keep the camera, job and tip position. | T27 at 24 mm and T23 at 18 mm alternate at XYZ 8.9344, 26, 17 mm. T32 shows the earlier shank conflict. No match for missing or divergent paths, an empty cut or an incomplete run. A wrong model pick loses to geometry. |
| B3 · Take evidence away | Save a local comparison that opens offline and explains its origin. | Compare sample and fresh runs. Verify numbers, untested remainder, escaping, no source paths or scripts, cancellation and stale result handling. |
| B4 · Bring another input | Read a STEP solid and run the same check with an edited Fusion export. | Recompute via the local worker. Changing a projection must change a result. Reject bad input visibly. Never replace it with the sample. |
| B5 · Hand it to a reviewer | Extract a clean build with examples, licenses and setup instructions. | Verify the packaged flow, record platform and build, run the engineering loop. Track signing, Windows runtime and clean-machine tests separately. |
| B6 · Decide whether to invest | Let an engineer try the task unaided, then compare against ordinary practice. | Record mistakes, elapsed time, requests for help and a voluntary second job. Apply the [business gates](requirements.md#business-decision) before a paid pilot. No customer record can be inferred from B1–B5. |

## Implementation boundaries

- **Input** · One job per comparison. Parse Fusion rows and reject ambiguous geometry. Carry source, omissions and assumption labels with the batch. Show the original job when no cutter is eligible.
- **Decision** · The existing model orders rows. The local geometry worker checks each eligible assembly. Pair only results from the same batch. Match the stopped path prefix to the completed path before transferring the hit fraction. A stopped move ends at its own first hit.
- **Display** · The 3D view and export read the same reports. Switching pairs changes the selected assembly and seeks to the matched position. It never reruns or extrapolates the stopped path. Editing the job invalidates the comparison.
- **Evidence** · Save a historical record only on request. Keep current calculations, sample replays, public corpus regressions and permissioned field records distinct. No hosted model, telemetry, automatic Fusion edits or machine output.

## One-minute demonstration

1. From Home choose **Compare holders**. From the sensor plate use **Project → Holder contact**. Ask which Ø6 mm cutter to investigate. Point out the first contact between two clear endpoints and the untested rest of the motion.
2. Switch to T27. Read the same tip coordinates and the new projection. Replay the complete four-move path. Return to T23. Save the comparison.
3. Ask the reviewer what still needs checking. Listen for holder geometry, real stickout, fixture placement and the source CAM path. Time an unaided attempt separately. The one-minute target is a hypothesis.

## Repeat with edited input

Install the [local reader](open-files.md#local-setup). Open `examples/clamp.qsweep` with its neighboring `sensor-plate.step`. Drag `examples/motion-library.json` onto the simulation. The footer should identify a local calculation. Select T23, press **T**, and save a new HTML file. The report contains names, setup dimensions and coordinates. Keep it local unless the owner approves sharing.

In a copy of that JSON, change only `geometry.LB` from 18 to 24 on tool 23 and from 24 to 18 on tool 27. Drop the edited copy. T23 should now complete the cut and T27 should hit the clamp. Compare the two saved reports. This checks a synthetic job recalculated from disk. The labels in the sample descriptions are descriptive text and do not drive the geometry.

## Verify the extracted pack

Use Godot 4.8 stable. Set `PACK` to the absolute path of `QCAM.app/Contents/Resources/QCAM.pck` or the Windows `QCAM.pck`. Set `EXAMPLES` to the extracted examples folder. From this checkout run

```sh
godot --headless --main-pack "$PACK" --script "$PWD/scripts/check_beta.gd" -- "$EXAMPLES" --live
```

Omit `--live` for the offline check. Require the B1–B3 success line, plus B4 for a live worker run. Check for script errors. Loading a pack with Godot on another OS tests the packaged content only. Open each native executable separately before claiming support for that platform.

## First engineering session

Start with the last actual setup interruption before showing the example. Ask for the ordinary way of checking it. With permission, work locally on a completed case. Agree on the expected affected operations and disposition before opening QCAM. Record the time from receiving files through a correct decision, including setup and corrections. Follow the [field protocol](field-investigation.md) and [local evidence loop](alpha.md#local-product-review). Ask whether they would bring a second job. Keep names and customer files out of this repository.

Run `python3 -B scripts/loop.py --geometry` after changes. Read `build/loop/NEXT.md` for failures and the next field question. A missed contact, false resolution, substituted sample or stale comparison blocks the demonstration. Missing field evidence blocks commercial claims. Keep whole-part planning, live control and additional training out of this milestone.
