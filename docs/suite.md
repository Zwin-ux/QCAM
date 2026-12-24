# QCAM 0.16 · Engineering review

[Create or open a part from Home](start.md). Keep its dimensions, library and simulation together. The first test is whether a programmer can take a STEP file through review and explain their findings to another engineer without walking them through six different examples.

![QCAM opens the sensor plate and compares two tool assemblies](showcase.gif)

## Try the connected project

Select **Sensor plate** under **Examples**. The bundled sensor plate, drawing, built-in tools, default slot replay and local HTML review run without an account or geometry reader. Project opens alongside the model. Toggle it with **Project** or **⌘ B** on Mac. Windows uses **Ctrl B**.

1. Pick **Slot 1** on the plate. The small panel belongs to the selected geometry. Drag to orbit, Shift-drag to pan and scroll to zoom. **Features & faces** opens the more detailed inspector.
2. Choose **Drawing** or press **G**. Select **Measure from here**, then select **Slot 2**. The centers are 74 mm apart in XY. **Show inches** displays 2.9134 in. This is a projected distance. The model stays in millimetres. Front and top include hidden edges. Pins are projected centers and can coincide. Use the rows for ambiguous picks.
3. Choose **Tool coverage** or press **A**. The built-in library has dimension matches on three of ten recognized features. Select the side hole and check the orientation warning. With the local reader, choose **Open library…** and select [motion-library.json](../examples/motion-library.json) to compare another library. **Library changes** lists differences in diameter, flute, projection and overall length for unique tool numbers. That number cannot establish the identity of a physical assembly. Replacing a library clears session measurements. If you changed libraries, select a slot and choose **Compare tools → Reset** before proceeding.
4. Select either slot, **Compare tools**, T23, then **Plan slot with this cutter**. Review the assumed stock and holder. **Generate and check** with the defaults produces a bundled three-layer roughing replay. Press **R** to replay. Changed inputs require the [local reader](open-files.md#local-setup).
5. Return to **Drawing** and choose **Save part review**. Open the new local HTML file. Check both edge views, the feature list, the last simulation and the limits. **Last simulation** returns to that path. Only the selected slot has a checked path. Other features have dimension screens only.
6. Separately open **Project → Holder contact** or **T** on the initial plate. Toggle T23 and T27 with **T**. Save the comparison. This exercise uses different stock, fixtures and moves. [Recompute it from disk](beta.md#repeat-with-edited-input).

## Try your own files

Open a single-solid STEP. Use **Tool coverage → Open library** or drop a library on the review. Repeat with a second library to see differences. The coverage limit is 100,000 feature–tool pairs. Beyond that, compare one feature or export a smaller library. Rejected libraries block the review export. A successful result covers recognized features only.

**Open file** also handles [references](open-files.md) including a DXF outline, STL, PDF text, program text and Fusion exports. The Project list remembers up to three successfully opened file paths for this session and reopens them from disk. **Ctrl Tab** revisits the preceding file from the main view. A reference is independent of the STEP. A DXF or PDF cannot silently change its units. DWG editing, tolerances, hidden-line removal and certified drawings are outside this build.

Save only in an approved folder. Reports include filenames, dimensions and tool information. File switching can discard the prior setup. Changing a library or editing a setup invalidates previous simulation access. No background upload or automated machine commands.

## Why these workflows

Public forum posts are design leads. Individual users describe specific versions and workflows. They do not establish current defects, prevalence or buying intent. The YC-derived guides on design tools, B2B products and AI evaluation informed the workflow map and test plan. We still need to observe working programmers.

| What someone reported | Product response | Test with a reviewer |
| --- | --- | --- |
| An [AutoCAD user switching between drawings and Excel](https://forums.autodesk.com/t5/autocad-forum/autocad-2025-cannot-use-alt-tab-to-switch-between-drawings/td-p/12868935) described rearranging tabs to revisit two drawings. A [second user](https://forums.autodesk.com/t5/autocad-architecture-forum/drawing-tabs/m-p/12725785) reported expensive accidental hover previews on large files. | Session files, explicit navigation and a stable model selection. | Switch views and revisit two files. Record lost selections and re-entry time. |
| A [Fusion user opening DXF in AutoCAD](https://forums.autodesk.com/t5/fusion-support-forum/exporting-dxf-scaling-issue/m-p/9485539) reported an unexpected scale. | Show source unit, overall spans and an explicit display conversion. Keep separate file frames independent. | Have the reviewer establish one known span before comparing files. |
| [Mechanical engineers discussing missing dimensions](https://www.reddit.com/r/MechanicalEngineering/comments/198df2g) described relying on STEP geometry. A [machinist reported scrap from a redrawn tolerance](https://www.reddit.com/r/Machinists/comments/yrnh6n). | Generate reference projections from the actual part. Never infer a tolerance or override the released drawing. | Ask which dimensions came from geometry and which need the original print. |
| A [Fusion user with 240 pockets](https://forums.autodesk.com/t5/fusion-manufacture-forum/selecting-all-pockets-of-the-same-size/td-p/6361700) wanted to avoid individual selections. | Screen every recognized feature against the current library in one action. | Find an opening that needs review without clicking every feature. |
| [Fusion programmers](https://forums.autodesk.com/t5/fusion-manufacture-forum/linking-tool-libraries/m-p/10661047) described keeping copies of tools across documents. [A later discussion](https://forums.autodesk.com/t5/fusion-manufacture-forum/developer-feedback-tool-library-architecture-redundant-tool/td-p/14171071) raised concerns about changes propagating into existing jobs. | Show library differences before relying on them. Leave physical identity and source reconciliation to the operator. | Change a projection, add a repeated number and ask which conclusions remain justified. |

## Acceptance

Run the [engineering loop](alpha.md#local-product-review) and the [extracted package check](beta.md#verify-the-extracted-pack). The package check should print a suite result as well as B1–B4 with the live reader. Test feature selection after resizing, small and large windows, bad files, the return from replay and a change of part with fewer features. See [current evidence](../GOAL.md).

For the first trial, give the engineer a known part, two tool exports and a drawing. Ask for a review another programmer can reproduce. Time the entire handoff including imports, corrections and manual checks. Record which judgments are unsupported, where help was needed and whether the engineer brings another job. Compare with their existing workflow under the [field protocol](field-investigation.md).
