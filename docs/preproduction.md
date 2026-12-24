# QCAM 0.4 · Pre-production decision

This is the historical fixture study. The [current requirements](requirements.md) and [0.10 audit](product-review.md) supersede its roadmap.

**Decision at 0.4** — Ready for a supervised software demonstration on this Mac. Physical production, public release and model training are on hold. No shop has supplied a real job yet. The [public file trial and interview guide](field-trial.md) records our compatibility findings and the next evidence to collect.

**The first decision to prove** — For one known camera fixture, can a machinist identify a usable tool assembly from the shop’s own inventory faster, and explain why the apparently obvious choice fails? The intended first customer is a prototype lab using Fusion and a three-axis mill. Keep the person who sets up the machine in control of the decision.

**What would change our minds** — If the shop already catches this issue quickly in Fusion, or if its last failed parts stem from unrelated causes, investigate the actual bottleneck before building more automation. The [operator research](operator-research.md) explains the hypothesis. Neither the printer anecdotes nor the sample part demonstrate a market.

## Fixed scope for the first demonstration

- The [OpenPocket shell](../examples/openpocket/NOTICE.md) is a separate review of four predefined recesses on an existing open hardware design. Compare imported tool dimensions with the pocket opening and depth, and planned projection with rim height. Missing tip geometry requires explicit per-row review. Never select a winning tool on this evidence alone.
- One rectangular plate with one existing, top-access pocket. The included fixture and shops are synthetic. The animated arm gives context. Only a single holder position is screened, with a simplified cylindrical envelope over a straight jaw.
- One offline app. Enter a mill, spindle interface, total axis travel, fixture name, planned jaw rise and minimum gap. Import supported rows of a Fusion JSON library. Every save creates a separate local snapshot. Reopening one requires fresh jaw and tool measurements.
- Compare the current assembly with the best measured alternative. Only candidates that pass the dimensional screens participate. Rank by the smaller of plate and jaw clearance, then library order. This is a baseline to challenge with shop evidence. Extra stickout can have costs that this score ignores.
- An operator can read or copy the review sheet. The [review log](review-log.md) records a separate local practice snapshot, including the selected row and reason. A later measurement is linked to the saved decision. It never updates the active job. Nothing edits the source library, posts code or connects to machinery. A candidate is a reason for further review. It cannot authorize machining.

## A five-minute acceptance run

Use only the included examples. Keep all machinery offline. First try the example without reading the expected answers.

| Step | What to inspect | Expected evidence |
| --- | --- | --- |
| 1 | Choose Shop A, press 3, toggle Planned and Measured | The same cutter shows +4 mm clearance then 4 mm overlap at the gold jaw. A red marker attaches to the intersection. The review holds T4 in both views. |
| 2 | Compare T7, then raise actual jaw height from 10 to 13 mm | A candidate with 4 mm clearance becomes a hold with 1 mm clearance under the 2 mm minimum. A positive gap can still fail. |
| 3 | Blank out the jaw measurement | The holder and dimension labels disappear. No assembly receives a confirmed recommendation. |
| 4 | Choose Workshop, then Shop B. Open Review sheet | T4 overlaps and T9 has too little cutting edge. T7 is absent. No matching assembly is reported. |
| 5 | Set up a mill with invented values, using the [README exercise](handbook.md#try-a-library) | Two of three rows load. Measurements remain blank. After entering the example values the first tool shows the predicted overlap. |
| 6 | Reopen that saved snapshot | Machine, fixture, policy and library return. No previous stickout, holder diameter or measured jaw height returns. |

For the second part choose **OpenPocket → Open library…** and open [pocket-review.json](../examples/pocket-review.json). Expect three imports, one skip, one size mismatch, one pending review and one nominal fit. No physical recommendation is available. See [the full exercise](field-trial.md#a-two-minute-demo).

Open **Review log** for the [decision and measurement exercise](review-log.md). Check both the inclusive tolerance boundary and a value one micrometre outside it. Reopen the review in a different example shop and confirm that its measurements stay in history.

## Decisions about existing software

| Need | Decision and boundary |
| --- | --- |
| Native view and interaction | Keep [Godot](https://github.com/godotengine/godot) 4.8. It handles input, camera, mesh rendering and desktop export. Part dimensions and decisions remain in application code. |
| Reusable machine geometry | Use [Blender](https://www.blender.org/) 5.3.1 offline for bevels, materials, normals and the moving subassemblies. [Godot’s glTF pipeline](https://docs.godotengine.org/en/stable/tutorials/assets_pipeline/importing_3d_scenes/available_formats.html) imports both GLBs. Blender checks assembly dimensions and samples each known pocket on the separate shell. End users need neither Blender nor a Python environment. |
| CAM authoring and verification | Keep operations in [Fusion](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_CAM.htm). Its document tool list is a separate copy. The optional exporter is a read-only experiment. Validate the shop export and document copy independently. |
| Independent CAD | Keep [LibreCAD](https://librecad.org/) for the DXF sketch. Evaluate [FreeCAD CAM](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/CAM_Workbench.md) or [Open CASCADE](https://dev.opencascade.org/doc/refman/html/class_s_t_e_p_control___reader.html) when a pilot actually requires a standalone solid. Use the upstream solid kernel for feature extraction. |
| Scanning and robotics | Defer [Open3D](https://github.com/isl-org/Open3D) until there is a calibrated scan. The [comparison experiment](long-term.md#should-we-use-open3d) requires fixed references, an intentionally displaced jaw and a hidden jaw. Investigate an existing robotics stack only with the real robot model, end effector, payload, mounting transform and cell geometry. |
| AI decisions | Start with observable rules. Collect alternative choices and inspection results with permission. Compare an offline ranking model against the locked rule on entirely held-out part families and shops. Eligibility and uncertainty stay independent of the model. |

## Engineering boundaries

Known enclosure features and their screening rules live in [enclosure.gd](../desktop/enclosure.gd). The tool model and fixture ranking live in [tools.gd](../desktop/tools.gd). [workshop.gd](../desktop/workshop.gd) validates the local schema and writes a new snapshot. [setup.gd](../desktop/setup.gd) collects its inputs. [cell.gd](../desktop/cell.gd) and [drawing.gd](../desktop/drawing.gd) visualize the same decision. [review.gd](../desktop/review.gd) validates historic records and computes deviation in micrometres. [logbook.gd](../desktop/logbook.gd) handles the comparison table and practice results. The separate browser worksheet is an earlier 2D study. Use the desktop app for pilot observations.

The visualization uses one Godot unit per mm, with Godot Y up. The displayed machining axes map to Godot X, −Z and Y respectively. Their origin is illustrative. No machine work offset is inferred. Blender exports in metres. A single conversion at the asset boundary scales the five components. The profile’s travel check only rejects an axis shorter than the pocket span minus cutter diameter for X or Y, or the depth for Z. It does not establish reach at a work offset. Spindle and fixture names are labels. The station does not recreate that machine’s actual shape.

There is no test here for retention, stiffness, runout, cutting forces, material suitability, fixturing force, rapid motion, controller behavior or the real machine. The holder envelope can overstate overlap for a stepped holder. The scene omits other obstacles. A gap at the displayed position does not establish a collision-free path.

## Evidence required before expanding

| Gate | Owner and evidence | Decision rule |
| --- | --- | --- |
| Local engineering check | Developer runs the checks and verifies the Mac archive on extraction. | Any failing check, lost unit conversion, silent input reuse or missing build asset blocks the demo. |
| Real problem | Product lead observes a recent failed or slow job with Q and at least one independent machinist. Record when the mistake could first be detected. | Confirm a recurring tool or setup problem with evidence before investing in feature recognition. |
| Real Fusion handoff | CAM programmer compares both library sources, including one inch and one metric case, against actual assemblies. Record version, tool IDs, units, omitted tools and how projected length is defined. | Every supported row must reconcile. Ambiguous or omitted entries stay visible as limitations. A discrepancy blocks reliance on that field. |
| Real job coverage | Engineer adds read-only extraction for one reviewed Fusion pocket, preserving units, revision, feature and stock. Validate against a drawing. | Unsupported geometry must stop the comparison. Never replace a real job with the demo plate. |
| Value test | Two shops, at least ten historical cases, reviewed independently before QCAM. Include controls and no-match cases. | Investigate each known missed conflict. Continue if operators can explain the result and median paired review time improves without hiding errors. This small sample is for discovery. |
| Distribution | Release owner tests clean installs, upgrades, local backup and recovery on Apple silicon, Intel Mac and Windows x64, plus signing and normal OS installation flows. | The current local Mac signature and Windows preset are insufficient for public release. |
| Production | Qualified shop personnel independently verify the entire job in their existing process. | A separate engineering and safety review is required for any future connection to equipment. This release has no such path. |

## How to run the first interview

Ask Q to show a recent project, its original tool list, setup notes and any inspection result, with permission. Before showing the app, ask “Where did you have to leave Fusion to check something?” and “When did you find out the setup differed from the plan?” Then ask the operator to demonstrate their normal decision. Capture time and reasons. Show the two sample shops. Ask them to explain the decision without prompting and identify anything the review missed.

Copy the [blank pilot record](../examples/pilot-template.csv) to a private location. Use aliases, one row per review. Record unknowns explicitly. Leave real-job timing comparisons blank until both workflows support the same part. Alternate which workflow comes first across cases. Count missed known conflicts separately from unnecessary holds and omitted tools. Capture first-part outcomes only from existing shop records. Obtain separate permission before reusing records for training.

**Recovery** — Keep source exports and physical inspection records separate. A new workshop save never edits a previous snapshot. If a profile becomes unreadable, set it aside and recreate it from the source. Preserve a prior app archive when changing versions. Restore only snapshots for a supported schema and re-enter all physical measurements.
