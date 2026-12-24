# Desktop guide 0.16

[Connect Claude Code or Codex to the slot planner](agent.md) · [Test without an AI account](agent.md#test-without-a-model)

## Inspect a part

On [Home](start.md), choose **Sensor plate** under **Examples**. The left slot is selected. The popover shows the dimensions calculated for the selected feature. Click the other slot or a hole, then click empty space to clear. Drag to orbit, Shift-drag to pan, and scroll or pinch to zoom. The orbit control locks out accidental picks. Switch back to the pointer to select again.

- **C** compares the current feature with the active tool library. Check the source name above the results. The initial source is **Built-in tools**. **Open library…** selects another library.
- **I** or **Project → Features & faces** opens the complete feature and face inspector. The ruler opens the drawing. **D** focuses the selection. **F** fits the part. **1**, **2**, **3** select isometric, top and front views.
- **P** opens the planner for a supported top slot. On the bundled plate, use **Generate and check** to replay a three-layer roughing example. **R** plays or pauses.
- The filename menu switches examples. **Motion check** opens the side clamp contact. **Find tools** compares the example cutters on that simulated path. **More actions** leads to Workshop and the edge toggle.
- The folder button or **Command O** opens an [engineering file](open-files.md). On Windows use **Ctrl O**. **Esc** cancels a running import or backs out of the current interaction.

The live reader, including the repeat-job example, needs the [local Python setup](open-files.md#local-setup). The sample plate, motion and tool comparison work without that installation.

## Repeat job

Choose **Repeat job** from the filename menu. The app reads [this practice document](../examples/repeat-job.json) and fills the practice measurements. In setup 1, operations 10 and 30 share document row 1. Operation 40 is suppressed. Setup 2 also has a T23, but its operation 50 uses a different document row. The 24 mm planned projection and 18 mm practice observation differ by 6 mm.

Change the recorded projection to 23.98 mm. Confirm the assembly and reference again, then choose **Check change**. With the sample uncertainty of ±0.02 mm and comparison limit of ±0.10 mm, the interval is within the entered limit. Try 23.90 mm to see an unresolved interval. These values are examples.

For a QCAM v2 document export, select a document row. Record local codes for the job, revision, physical assembly, holder and reviewer. Enter a tip-to-holder-nose distance, uncertainty and shop limit in millimetres. Confirm the reference for every linked use. A tool number alone cannot identify the assembly. The source view preserves all operation rows when the summary is limited to 40.

**Save record** writes a new local `.qimpact` snapshot. **Folder** reveals it. Input edits clear the result. QCAM checks the file digest periodically and on save. Opening a record shows historical text only. The digest detects changes to the export but cannot establish who made it or verify its contents. Use the operating system to remove local records.

The document check and the clamp simulation are independent examples. The exporter has been tested against mocks. The review cannot establish a collision or approve machining.

## Local product review

Run `python3 -B scripts/loop.py` from the source root with the [development tools](../README.md) installed. Append `--geometry` to check the Blender models too. The command runs desktop, reader, Python and JavaScript checks and, when present, the pinned public STEP corpus in `private/bench`. It creates empty CSV headers under `private/pilot` on first use. It writes aggregate decisions to `build/loop/latest.json`, dated snapshots to `build/loop/runs` and a next task to `build/loop/NEXT.md`. It runs on demand. There is no background service or upload.

Only enter completed studies with permission. Use unique case-consistent aliases containing letters, digits, underscores and dashes. Keep the raw files local.

1. In `shops.csv`, use one row per shop, the number interviewed, and yes or no for a recurring problem and acceptance of a specific price and scope. Permission must be yes.
2. In `jobs.csv`, use one distinct job per shop and code. Record revision, independent label time in UTC as YYYY-MM-DD HH:MM:SS, expected state (`changed`, `within`, `unresolved`), space-separated affected operation IDs or a dash, usual time, alternative time, QCAM time in seconds, and whether both baselines were correct. Label before running the review. Include preparation and corrections.
3. Under `private/pilot/SHOP/JOB`, keep the exact `document.json` and the corresponding saved snapshot renamed to `review.qimpact`. Practice records are rejected. The scorer recomputes the result, compares IDs, excludes unresolved and incomplete timings, and measures savings against the faster correct baseline.
4. Read the [decision criteria](requirements.md#business-decision). At least 80% of cases must be usable, with a minimum of eight. Check the original evidence before making a pilot decision. Tests and sample files provide no evidence of shop demand.

## Reproducing the film

*Six millimetres* was captured in QCAM 0.16.3 on Mac. The edit follows Home into Project and returns to the sensor plate. The app captures are silent. The pointer, Mac window frame and focus zooms are editorial additions. The 44-second film and 15-second cut use actual geometry, deliberate camera moves, time compression and a progressive reveal of the DXF outline. The slot test uses an extra fixture beside Slot 1. It stops on move 2. The separate Holder contact example is a separate clamp job that stops on move 3.

Work from the project root on macOS with Godot 4.8 stable, the [local reader](open-files.md#local-setup), FFmpeg, Python 3 and Pillow. Use a disposable copy. The capture script and absolute paths must stay out of app builds. For example, run this in a terminal in a graphical session.

~~~sh
D=$(mktemp -d)
mkdir -p "$D/src" "$D/frames"
rsync -a --exclude .godot desktop/ "$D/src/"
cp -R examples "$D/"
cp art/capture.gd "$D/src/"
printf '\n[autoload]\nCapture="*res://capture.gd"\n[capture]\nfolder="%s/frames"\n' "$D" >>"$D/src/project.godot"
godot --headless --path "$D/src" --import
godot --path "$D/src"
python3 art/trailer.py "$D/frames" "$D/QCAM-Showcase.mp4"
python3 art/trailer.py "$D/frames" "$D/QCAM-Feed.mp4" --short
~~~

The camera records 1,006 source frames. Allow the app to exit. Set FFMPEG to an executable path if needed. The edit checks capture counts and contact states. The STL shot shows the OpenPocket shell by TanskiSzymon under CERN-OHL-P-2.0. [Source and modification notice](../examples/openpocket/NOTICE.md) · [License](../examples/openpocket/LICENSE.txt)
