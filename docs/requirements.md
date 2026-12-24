# QCAM product requirements

**24 December 2026 · 0.16.3 suite beta candidate · Proposed pilot, no customer validation**

Home opens without a document. Offer New, Open, recent files and three example parts. Each thumbnail has a name only. Opening Sensor plate should leave the solid unselected with Project visible. Keep tool comparisons inside the project. Show the library source and expose Reset only when recovery or a return to built-in tools is possible. The library picker describes supported file types.

When opening a real STEP from Home, show the solid and Project. Hide example links in Project and the filename menu. Show Part properties with input units, XYZ dimensions, volume, counts and the hash of the loaded bytes. Copying details and saving a review must omit the parent path. Check a real file, then switch back to a bundled example and verify it cannot display the previous file's details.

[Product review](product-review.md) · [Field test](field-investigation.md) · [Technical limits](motion.md) · [Longer-term ideas](long-term.md)

## Current implementation

The [suite walkthrough and research](suite.md) define the current implementation. [Current evidence](../GOAL.md) tracks release gaps. The holder exercise remains a [regression case](beta.md) inside the broader product.

| Job | Required result |
| --- | --- |
| Start a job | [Home](start.md) opens with no part. New previews a blank or slotted plate. Verify the STEP solid before saving to a fresh path. Canceling New preserves the active part. |
| Review a part | Keep one feature selected across model, drawing, sizing, setup, simulation and return. Reading a different source resets mismatched selections. |
| Check the print | Project actual STEP edges in two views, distinguish source units from display units and measure center spacing in XY. Do not infer drawing tolerances. |
| Check the library | Screen every recognized feature within the documented limit. Show skipped rows, review states and changes between unique library numbers. Block export after a failed load. |
| Try a setup | Carry the selected slot and cutter to the planner. Explain fixture assumptions, motion limits, first contact and incomplete cuts. Keep the current assembly and any alternative distinct. |
| Hand off | Save one offline review with feature dimensions and the last slot check. Keep other jobs, practice records and physical evidence separate. |

## The next decision

**Can a machinist who has just rebuilt a cutter identify exactly which Fusion operations to revisit, faster than with the shop’s current tools?**

Test this on completed jobs first. Start with a manually prepared report and the shop’s setup sheet. Keep QCAM’s local 3D engine for cases where a position or movement explains a difference. Defer automated whole-part planning. A failed part can also come from an offset, a fixture, material, or a different program revision. We still do not know what caused Q’s original failure.

| Person | What they need |
| --- | --- |
| Setup machinist on a repeat job | Identify the assembly on the bench, compare it with the program, and see precisely what to recheck. |
| Fusion programmer | Open the relevant setup and operations, see the source of each discrepancy, and resolve it in Fusion. |
| Shop lead or owner | See whether repeat reviews take less time without missing a change or interrupting a good job. |

Start with small three-axis Fusion shops that share or rebuild tools. A university lab can test comprehension. Only a shop with a repeated problem and purchasing authority can validate the commercial case. See [California interview candidates](field-investigation.md#california-interviews).

## What exists

**Available in 0.12** — Local single-solid STEP inspection, feature-specific controls, [engineering file previews](open-files.md), a mock-tested Fusion exporter with document-local operation links, fixed workshop exercises, manual practice reviews, straight-motion simulation and rough centre passes for some closed top slots. Rejected inspector libraries block slot generation until reselection. [Try it](../README.md).

**P0.2 through P0.6 are partial.** The [alpha review](alpha.md#repeat-job) compares one operator-confirmed document row with a measurement interval, groups the known operation IDs, invalidates a changed source and saves historical snapshots. Physical identity and completeness still depend on the operator and the export. The [local review loop](alpha.md#local-product-review) separates software checks from permissioned shop data.

**Missing for the pilot** — Live Fusion host validation, a verified link to an actual assembly, source and revision tracking across the entire review, and independent confirmation of exported operation coverage. Native Fusion archives provide only a container inventory here. The script exports status and IDs without toolpath geometry. No real shop outcome or physical machine behavior has been validated.

## Agent connection acceptance

A user can [share one slot](agent.md) with a terminal agent for up to 15 minutes. Do not expose file browsing or machine commands. The operator chooses the library, holder and stock. Lock the extra fixture by default. Every changed setup needs a fresh geometry check, and a stale command must leave the current setup intact. Expose the latest action, reset and disconnect.

On the synthetic left slot with a fixed extra box, the same MCP session must observe holder contact on T23, replay a completed T27 simulation and restore the T23 draft. Repeat without provider credentials. An agent's explanation cannot override a contact, missing data or an unchecked move.

## The review a user should get

**Illustrative report · invented job · no live connection**

> **Recheck 2 operations in Setup A**  
> Plate 42 · Revision C · Assembly A17 · T23  
> The programmer expected 24 mm from the holder nose to the cutter tip. The setup operator recorded 18 mm from the same reference. The holder now sits 6 mm closer to the cut at the same tip position.  
> **A10 Rough slot** and **A30 Clear shoulder** both reference A17. Reopen them in Fusion. **B10 Face** also says T23 but uses a separately confirmed assembly B02.  
> **Motion unchecked.** No fixture model or Fusion path was supplied. Confirm the assembly and rerun the affected CAM checks.

If the tool number is the only link, replace the count with **Assembly unresolved** and show the possible references. If the operator recorded gauge length instead, ask for the matching reference. A length difference by itself cannot establish a collision.

## Build order and acceptance tests

Priorities are proposed work. The interview and replay study can run on a paper report before any integration investment.

| Order | Requirement | Observable acceptance test |
| --- | --- | --- |
| P0.1 | Keep example and imported data distinct | Start on the sample plate. Import the unsupported [Carbide library](field-trial.md#what-happened-with-public-fusion-files). The rejection survives navigation. Disable new plans until the user imports supported data or explicitly resumes the named previous source. Never label a sample result as a shop result. |
| P0.2 | Show the evidence behind each conclusion | Always show the active job, revision, tool source, planned versus observed dimensions, holder source, time and check scope. Missing, assumed and measured values remain distinct. The same tool on the sample plate and a customer job never silently shares measurements. |
| P0.3 | Capture one assembly change | Require a job-scoped document tool link, physical assembly ID or explicit operator mapping, holder identity, units, reference, measurement source, date and reviewer. Preserve original values. A reused T number, ambiguous link, missing holder evidence or incompatible reference stays unresolved. Record the shop’s comparison rule and uncertainty. Never use the kernel’s numerical tolerance as a shop tolerance. |
| P0.4 | Account for all relevant operations | For one saved milling document list each setup and every operation, including nested folders and patterns. Keep suppressed, invalid, missing-path and unsupported items visible and separate. Reconcile totals to the original. Test repeated names, a reordered operation, a copied document and a second setup reusing T23. A partial read blocks any claim of complete coverage. |
| P0.5 | Make a change invalidate dependent results | Change a holder, projection, assembly link, source revision, stock, fixture or coordinate frame. Mark prior dependent findings stale immediately, including on reopen. Cancel a recheck or import a malformed file. The old result remains historical only. An operator must explicitly resolve the discrepancy and recheck in CAM. |
| P0.6 | Return a local review record | Save a new read-only snapshot with job and setup references, operation IDs and labels, observed differences, unresolved rows, evidence sources, reviewer, time, scope and reason. Reopen offline and compare with the original. Preserve the Fusion document. No network transfer, machine output, automatic edits or implicit approval. |
| P1 | Explain a discrepancy in 3D where geometry supports it | Hold the camera, tip path and stock fixed. For [the clamp test](product-review.md#the-holder-test), reproduce the 16, 18 and 24 mm holder results. Label assumed geometry and unchecked moves. With a missing transform, unsupported path or unknown holder, withhold a physical conclusion. The text report still works. |

## Interface contract

Keep the part, view controls, job identity and unresolved count stable. Change the inspector when the selection or available evidence changes. Make the next useful action obvious.

| Context | Show first | Primary action |
| --- | --- | --- |
| First launch | Home shows New, Open, Recent, reader status and explicit offline examples. The toolbar logo returns to Home. Preserve the active part on a failed Home import. Clear paths without deleting files | Create and reopen a STEP, then start the example explicitly |
| Unsupported or incomplete import | Source, rejected count, reasons and previous source | Resolve import or explicitly return to previous data |
| Unmatched assembly | Candidate document rows, setup and identifying differences | Confirm the link or leave unresolved |
| Matched assembly | Planned and measured values on one dimensioned diagram with common units and reference | Confirm or correct evidence |
| Changed assembly | Affected operations by setup, excluded and unresolved rows, reason and original IDs | Review in Fusion |
| Supported simulated contact | First contact, components, motion scope and unchecked remainder | Replay at the same tip position |
| Feature or face without operation data | Geometric facts, diagram and known limitations | Inspect geometry |

**Rules for adaptive UI.** Generate the panel from typed facts and allowlisted actions. Imported text and model output cannot introduce controls, execute actions or remove warnings. Preserve selection and keyboard focus where possible. Test the shortest and longest supported panels at 1024 × 680 and larger desktop sizes, with scaling and keyboard navigation. Use text and units alongside color. New engineering domains need their own source, fallback, validator and test cases. [Current implementation](slot-planning.md#extending-the-interface).

**Keep judgments separate.** A document link can be confirmed, ambiguous or missing. A measurement can agree, differ or be incomparable. Motion can be unchecked, incomplete, in modeled contact or completed within stated assumptions. A stale result cannot resolve any of these. No combined green badge or AI confidence score authorizes machining.

## Integration and distribution

- Use a manually checked record for discovery. If the study supports development, prototype a read-only Fusion export using [CAM.allOperations](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_CAM_allOperations.htm), [operationsByTool](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_DocumentToolLibrary_operationsByTool.htm) and [document-scoped operation IDs](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_Operation.htm). Cross-check a live saved document and an independent setup sheet. Keep the existing minimal JSON import clearly separate. Verify the [measurement reference](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-TL-MILL-HOLDER-GAUGE-LINE.htm) with the operator.
- Keep the Godot viewer and local Open CASCADE worker. Validate input sizes, units, identifiers and schemas. Default to local storage with explicit export and deletion. Keep identifying shop data outside the repository. Record no training data without separate permission. For restricted jobs use aliases and approved local records only.
- Before stable distribution, test clean install, first live import, offline reopen, upgrade, backup, removal and malformed inputs on supported Mac and Windows hardware. Package or guide the separate reader install and show recovery if unavailable. Verify signing and notarization on Mac and signed Windows delivery. [Review the distribution checklist](release.md) before publishing. Interrupted downloads must leave the bundled example working and allow a setup retry.

## Business decision

1. Interview five programmers or setup machinists across at least three independent shops. Ask for the last actual incident before showing a solution. Stop this direction unless at least two shops describe a relevant recent problem or recurring manual audit.
2. With permission, review ten distinct past jobs. Get affected operation IDs and an independent expected disposition before showing results. Include changed and unchanged jobs. Compare usual practice, a low-cost tool plus a labeled setup sheet, and a mock QCAM report. Rotate order and include preparation, entry, correction and follow-up time.
3. Count missing inputs and errors across all jobs. Require at least eight usable comparisons and at least 80% usable overall, including both changed and unchanged jobs, zero missed or extra affected operations, zero misleading resolutions of unknowns, and at least 30% median time saved. Per job use 100 × (1 − QCAM time / faster correct baseline time). A missing or zero baseline is unusable. Require two independent shops to accept a specific price and scope before a paid pilot. These proposed targets guide investment only.
4. If the cheaper method performs equally well, keep the open-source checker and stop pursuing this standalone product. If fixture or revision mistakes dominate, follow that evidence. [Detailed field protocol](field-investigation.md#what-earns-another-month).

## When to revisit whole-part planning

First demonstrate two sequential operations on the same stock, checked connecting moves, and correct invalidation after changing the first cut. Then require independently reviewed examples with real setup transforms, tool changes, supported entry and exit motions, explicit uncut features, remaining material and documented finishing requirements. Show an honest partial plan when coverage is incomplete. Prioritize this work only if programmers repeatedly identify planning time as the constraint and existing CAM automation loses a measured comparison.

Defer autonomous execution, automatic Fusion writes, hosted AI, additional model training, scanning and robot simulation. See the [original workshop goals and Open3D experiment](long-term.md).
