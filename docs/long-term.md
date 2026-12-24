# Longer-term product ideas

[Current requirements and acceptance criteria](requirements.md) govern the next decision. This backlog preserves the earlier workshop, planning and scan ideas for reference. It describes possible work after a successful trial. None is committed or evidence of customer demand.

**Q’s request in shop terms** — Give me the part, the stock it starts from and the equipment I actually have. Propose how to hold it, what to cut in what order, and which of my assembled tools to use for each feature. Show me where the plan could fail. Let me fix it in Fusion and remember what worked on the physical part.

A cutter is the cutting bit. The holder grips that bit, and the vise grips the part. A cutter can fit a pocket while the wider holder above it hits the vise. A tool library describes the planned assembly. The tool sitting in the machine may differ.

## Possible guided shop setup

1. **Set up this shop.** On first launch choose “Set up my mill” or “Explore an example”. Guide the machinist through one machine, a local Fusion library and a vise. Show a dimensioned diagram for every unfamiliar measurement. Allow an incomplete draft and list its missing values.
2. **Bring in a part.** Open a supported job from Fusion, confirm model units, starting stock, material, setup orientation and drawing requirements. Show a scale check. Keep the saved shop unchanged. Explain differences between the sender’s job and this machine.
3. **Propose tools.** Select the pocket in the model. Show a suggested operation, the best eligible assembly in this shop, the runner-up and why alternatives were rejected. Where evidence is missing, request the specific measurement. When no tool fits, say so.
4. **Inspect the decision.** Switch between planned and measured configurations using the same camera. Jump to the limiting section in 3D. Selecting a different tool immediately recalculates the evidence and marks earlier approvals stale.
5. **Return to engineering.** Save a review with the proposed operations, unresolved items and source revisions. After review, hand off to the existing CAM workflow. Later, record the first part’s measured fit and any rework against the same job.

## Longer-term capabilities

These tests describe a broader product. See the [0.10 review](product-review.md) for actual behavior.

| Priority | Requirement | Test to pass |
| --- | --- | --- |
| 1 | Local, versioned shop | Store machine identity, axis directions and travel, spindle interface and limits, work origin, stock, vise location, jaws and shop clearance policy. Reopen offline. Editing a copy keeps the original shop intact. A saved profile never implies the machine is currently set that way. |
| 2 | Tool inventory | Read supported Fusion document and shop library exports, retain units, source, revision and stable assembly identity. Compare by geometry and identity. Show unsupported entries and the reason. A duplicate tool number, unknown material suitability or missing measurement never becomes a confirmed match. |
| 3 | One bounded job type | Begin with a single top-access rectangular pocket with rounded corners in a rectangular aluminum plate, a fixed vise orientation and straight flat end mills. Read the feature from a selected Fusion face and confirm with the user. Reject unsupported shapes, undercuts, extra setups or uncertain units explicitly. Never substitute sample geometry. |
| 4 | Explainable planning | Filter by shop availability, machine compatibility, material, cutter diameter, usable cutting length, assembly reach, fixture access and shop rules. Show a roughing and finishing proposal with accessible evidence for every choice. Rank eligible options by the shop’s preference, starting with fewer changes. Allow rejection and record the reason. |
| 5 | Measured comparison | Record projected length below the holder, actual holder geometry, jaw heights, source, timestamp and who confirmed the setup. Show mismatches and missing information separately. Changing the job, assembly or fixture invalidates previous results. Never resize the virtual cutter silently. |
| 6 | 3D review and handoff | Orbit, pan, zoom, fit, section, isolate and step through operations. Mark checked regions and motions explicitly. For the pilot, export a local review sheet with revisions and limitations. Require full CAM verification by the machinist before physical use. Retain the source project unchanged. |
| 7 | Outcome record | Save target dimensions and tolerances, measurements, pass, rework or scrap, operator correction and time lost. Reopening a previous job shows the observation alongside its original setup. A change to shop defaults requires explicit approval. |
| 8 | Real desktop delivery | One downloadable app per platform, no account required for local review. Test Apple silicon and Intel Macs plus Windows x64 on clean machines. Validate signing and distribution, upgrades, backup and recovery, offline operation, keyboard navigation, 1280 × 800 through 4K, display scaling and malformed imports. Do not upload shop data by default. |

## Original workshop demonstration

Open one identical job in two saved shops. Require a 2 mm minimum separation in this invented example. The pocket is 18 mm deep. The near jaw rises 10 mm above the part. Both holders are wide enough to extend over the jaw.

| Shop state | Expected decision |
| --- | --- |
| Shop A has T4. The library says the cutter extends 32 mm. The physical assembly measures 24 mm. | Show the planned 4 mm vertical clearance and the 4 mm overlap with the measured assembly. Hold T4. |
| Shop A also has T7, confirmed at 32 mm. | Offer T7 for geometric review, with the same section and 4 mm clearance. Keep full verification outstanding. |
| Shop B only has the shorter assembly and an 8 mm cutter with a 16 mm cutting edge. | Report no eligible tool under the full-wall rule. Do not borrow T7 from Shop A. |
| The operator removes a measurement or changes jaws after review. | Remove the prior recommendation until reviewed. A red overlap, an unknown and a changed setup each require different explanations. |

## Desktop interface

Keep the part in the center. The top bar identifies the shop, job and revision. A compact operation list can open on the left. A single inspector on the right explains the selected tool, measured differences and next action. A bottom strip controls playback. Keep support for keyboard commands and visible focus. Use words and units alongside color. Keep optional chat subordinate to the 3D decision. A loading animation may illustrate context. Show exactly which movements have been checked.

## Should we use Open3D?

**Defer scans until manual measurements have demonstrated value.** The first pilot can use a person’s measurements. We have no calibrated scan from a shop yet.

| Task | Proposed component |
| --- | --- |
| Display the part, tools, section and robot motion, with desktop controls | Keep the current Godot viewer. A change of renderer would leave the measurement problem unsolved. |
| Get the selected feature, tool assemblies and operations | Use [Fusion’s CAM API](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_CAM.htm). The tools copied into a document can differ from the current shop library. |
| Inspect independent STEP solids | The [STEP reader](step-inspection.md) uses [Open CASCADE](https://dev.opencascade.org/doc/refman/html/class_s_t_e_p_control___reader.html) to inspect single solids and compare selected features with Fusion library rows. Registering a part in its actual fixture and handing it back to CAM remain open. |
| Compare a scan of the setup or finished part against the plan | Evaluate [Open3D](https://github.com/isl-org/Open3D) as a separate local tool. It can process points sampled by a scanner and align surfaces. It does not supply shop-specific tool choices or CAM operations. |

### A small test before adding a dependency

1. With the machine stationary, start with an independently measured vise jaw, a known reference surface and a calibrated scan. Capture a matching setup, a known raised jaw, and a partially hidden jaw. Confirm scale and coordinate conventions. Keep the model and raw scan separate.
2. Align the scan to **fixed reference surfaces**. Exclude the moving jaw from the alignment so fitting cannot erase its displacement. Start with known reference points and refine using [Open3D registration](https://www.open3d.org/docs/latest/tutorial/pipelines/icp_registration.html). Reserve a reference feature for an independent alignment check.
3. Compare points near the jaw to the planned surface and report the observed height change along the reference axis. Use [point-to-surface distances](https://www.open3d.org/docs/latest/tutorial/geometry/distance_queries.html) for a deviation overlay. Inside or outside classification requires a closed surface with a defined interior. An incomplete scan cannot prove empty space.
4. Show coverage, registration error, measurement uncertainty, units and timestamp. Return “needs measurement” for insufficient coverage, ambiguous alignment or a difference smaller than the validated uncertainty. Require operator confirmation. Never clear a conflict based on a missing scan.
5. Compare repeatability, error and setup time against manual measurements. Keep the simpler workflow unless the scan catches a relevant mismatch reliably and saves time. Test the optional component independently on both platforms. [Open3D’s current build matrix](https://www.open3d.org/docs/latest/getting_started.html) lists macOS arm64 and Windows x86-64 C++ builds. Verify Intel Mac support separately.

This experiment is a proposal. The current app contains no scan processing, Open3D runtime or sensor integration.

