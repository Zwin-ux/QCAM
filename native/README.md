# Create Mill

Create is the desktop product name. Existing QCAM launch commands, profile locations and file formats remain compatible.

Open a local part with **Open file** (⌘O) or drop one STEP file, DXF drawing or Create Mill project onto Home. Choose **Review folder** to return to saved work. **Mill** opens Virtual Mill. A library, login or sample job is optional.

See [Contributing](CONTRIBUTING.md), [Security](SECURITY.md) and the [source boundary](REDISTRIBUTION.md) before sharing code or reports.

[Inspect a part](#inspect-a-part) · [Automatic CAM](#automatic-cam) · [Virtual Mill](#virtual-mill-in-n51) · [Assemblies](#inspect-an-assembly) · [Plugins](#plugins)

## Run from source

From the repository root, run `cd native` first.

Use two existing, trusted Python environments. The tested Mac configuration is Apple silicon, CPython 3.12.16 with [Qt Essentials](requirements.txt) and a separate CPython 3.9.6 with [Open CASCADE bindings](requirements-reader.txt). The reader runs in a child process. Keep its virtual environment path intact. The launcher installs nothing.

From the extracted source directory, set the two absolute executable paths for this session.

~~~sh
export QCAM_PYTHON="/absolute/path/to/gui/bin/python"
export QCAM_READER_PYTHON="/absolute/path/to/reader/bin/python"
./Launch\ QCAM.command --check
./Launch\ QCAM.command --fusion-library "$FUSION_LIBRARY" "$PUBLIC_PLATE"
./Launch\ QCAM.command --fusion-library "$FUSION_LIBRARY" --fixture "$PUBLIC_JAW" "$PUBLIC_DRAWER"
./Launch\ QCAM.command
~~~

If executable permissions were lost, run **"$QCAM_PYTHON" -I -B launch.py** with the same options. Pass a STEP or saved review path to open it directly. Windows desktop behavior has not been tested.

**First launch without a reader.** If the CAD environment is missing, open Inventory to work with local records. To restore geometry, set QCAM_READER_PYTHON to the reader interpreter, run the check again and relaunch. The launch check imports the native libraries. Source files never specify the interpreter to run.

**Use public, nonconfidential files only.** Local drafts are unencrypted. This candidate adds ownership checks for interrupted input replacements. It never scans earlier versions for files to delete.

## Inspect a part

Open a single STEP solid in **Design**. Choose **Holes & slots** beside Measure or press ⌘K and search for *bore coordinates*. The table lists through holes, blind holes and any unresolved bore segments separately from slots and pockets. It shows the indexed faces, the model coordinates of the entry and the outward axis. A dash means the geometry could not be established.

Select a verified entry as the temporary datum. The table subtracts that entry from each center using the original axes. The detail shows the absolute entry and straight-line 3D spacing, including height. **Full precision** shows the stored numbers in the detail. The datum lasts until you close the table and leaves the design origin alone.

Use ⌘F to find a feature or face, arrows to browse, and Return or **Show feature** to inspect the original feature. Escape clears a search first, then closes the table. Browsing and cancelling keeps the review, selected feature and camera. Accepting selects the feature in the brief. An edge-on bore or a blind floor facing away turns to Entry when the free camera is available. A section can hide the selection. On a single free-view solid a magnified view sharpens after the camera settles. A saved measurement stays pinned.

**Through slots.** The Design inspector shows their count and width when the model has verified through slots. Click this row or search for *through slots* with ⌘K to see only these entries. Clear the search to see other verified slots. This works without a cutter library.

**Slot coordinates.** Open **Holes & slots** or find *slot coordinates* in ⌘K. Select **Slots**. Read a through or blind slot’s recorded rim center, axis, width, overall length and depth. Search for an exact face such as F28. Choose a slot or a bore entry in the datum list to get signed differences and the straight 3D center distance. Choose **Model origin** to return to absolute coordinates. These measurements stay in the dialog.

Use **Show in CAM** to follow a slot into an existing automatic study of this part. A recognized slot without a matching cutter can still lead to its exact result. With no current study, the dimensions remain available in Design. Closing the table leaves your earlier selections unchanged.

**Opening offsets.** In **Measure planes…**, switch to **Opening offsets**. You can also find the plane inspector with ⌘K and *opening offsets*. Start from A or pick a datum face. Select a verified entry by face or by row. A positive signed offset is on the outward side of the infinite plane. The distance is the absolute value. The near-plane label groups values within 0.00001 mm and keeps the residual in the details. A shared face can belong to two entries. Use the list to pick the intended one. Switch to **Plane pair** to continue your earlier measurement.

**Measure from a second face.** In Opening offsets, set a datum and choose **Add second datum**. Choose a flat face perpendicular to the first. Each column measures the same entry along its own face’s outward normal. For example, on the short goBILDA plate, F10 gives −16 mm from F27 and −8 mm from F25. The order of the columns follows your picks. The two measurements do not set a work origin. An incompatible replacement leaves both values intact. **Remove second** keeps the first datum and opening.

**Measure planes.** In the Design inspector, choose **Measure planes…** in Summary, or choose **Measure from F…** on a selected flat face. You can also search ⌘K for *spacing* when the control is available. Pick two different flat faces on the whole model. To enter an exact face number, use ⌘F, type the number and press Return. Choose A or B to replace it. Escape clears the filter first, then closes the measurement. The original section and saved center dimensions stay in place.

The angle between the infinite planes can differ from the angle between their outward normals. Parallel planes also show their perpendicular spacing. Two bounded faces far apart on one plane can read as coincident. The result says nothing about their nearest edges. This inspection is temporary and needs one supported STEP solid. No library is required.

**Stepped profiles.** When a counterbore or countersink can be verified, switch from **Indexed bores** to **Stepped profiles** in Holes. The rows start at the wider entry. Read both diameters, total depth, axis and the two wall faces. A counterbore also has a shoulder. A countersink has an included angle. To find a profile by both walls, type their face labels together, for example *F63 F69*. Pick a wide entry or a supported ordinary bore as a temporary datum. **Inspect profile** opens the geometry with the measured faces selected. Close it to return to the same row. Each mode remembers its own search and datum while Holes stays open. No tool library is required.

**Follow a hole.** With a study of the same solid, select a supported through or blind hole in Geometry and choose **Show in CAM**. Create Mill pauses on that exact occurrence in Openings. In CAM, pause on a hole and choose **Show in Design** to see the corresponding faces. The commands are also in ⌘K when available. These actions check the part, current study and opening identity again before switching. Holes without a matching cutter can still be inspected. A section may conceal the selected wall. For a slot, **Show in Design** opens its measured row in **Holes → Slots**. Inspect the full set of walls and any floor. Press Escape to clear a search, then again to cancel and return to the paused CAM view. Select a different row and choose **Show in CAM** to move there. The final stock view has no current opening to follow. Ordinary workspace switching keeps the two selections independent.

## Automatic CAM

**Modeled coverage** shows the result beside the active Fusion library. The machine reference remains unverified. If a saved plate requires a different library, reconnect the original library and open the plate again. A failed match leaves the current workspace unchanged.

For automatic simulation, choose **CAM setup → Connect Fusion library**, then open a STEP solid. Create Mill finds supported openings and shows the simulated cutter coverage automatically. Use Play, Space, the timeline or the arrow buttons. Click any highlighted opening to inspect its result. Inspect cutters and holders lists the eligible records, exact ties and exclusions. Select a row to see its own embedded holder dimensions and exterior. Browsing leaves the automatic assignment intact. Inspect returns to the unchanged design.

On macOS, **Startup library** → **Remember current** stores the absolute path and the SHA-256 fingerprint in the private N51 profile. A later launch can use that library only if the bytes still match. An explicit launch library takes precedence. If the file changed, reconnect it and review the new coverage before replacing the preference. **Forget** removes the preference and leaves the current study open. The default lasts one session.

**Find gaps.** Open **CAM** or press ⌘6. Look up an occurrence such as `#12`, a face such as `F32`, or an assigned cutter such as `row 6`. Filter by **Needs review** for Partial, Unresolved and Unsupported. Partial shows the modeled remainder. Unresolved identifies a recognized opening without a matching cutter. Unsupported marks geometry Create Mill could not assess. Use **Next** in the inspector to visit the gaps in order.

**Group by cutter.** In Browse, check **Group by cutter** to see which records were used in the current study. Each row keeps the original record number. Read Full and Partial preview counts separately. Unresolved and Unsupported each have a group when present. Select a row and choose **Show openings** to narrow the occurrence table to those results. Search or filter within the group. **Back to cutters** returns to the same group. Clear **Group by cutter** to restore your original search. **Show feature** seeks the selected occurrence. Grouping changes no assignment.

**Inspect a Partial pocket.** Open its cutter records and turn on **Depth and corner options only**. An option has no other modeled shape that reaches as deep with as small a corner radius and improves at least one of those dimensions. Multiple records can describe the same shape. The detail explains when another record covers the whole modeled envelope. Clear the check to see all original records, including exclusions. Browsing and filtering preserve the automatic preview.

**Compare a browsed cutter.** In the detail for a modeled Partial pocket, compare the measured depth and corner radius with the record’s modeled reach and radius. The signed volume change is the material left by this record minus the material left by the automatic preview in this library. A positive change leaves more material. Read the contributions from below the last modeled layer and from the corners together. A smaller corner remainder can mean fewer modeled layers. Selecting a row changes no tool assignment.

For an unresolved bore or slot the inspector can show the measured difference from one condition of the current model. The comparison uses declared flat cutters failing one dimension. Create Mill omits a single difference when width and flute failures compete or equal distances point in opposite directions. A difference describes this nominal sweep. It cannot establish a machining tolerance or suitability. Inspect cutters and holders for the full exclusion list.

**View an opening.** Focus the Openings plot and press 1–4 for Iso, XY, XZ and YZ. Use F to frame the selection, **Entry** to look along a verified axis, and Home to fit the part. Dashed bounds can locate rejected faces without inferring a center. Use Shift-drag to pan.

**Compare a stock model.** In CAM, pause the study and choose **Compare stock…** in the inspector or through ⌘K. Use **Choose stock…** for a different single-solid STEP. The part stays fixed. An XYZ shift in mm moves the stock from its exported coordinates in the part axes. Start at 0, 0, 0 to compare both files as supplied. Enter a translation only if you know how they relate. Choose **Compare**.

Read **Excess** for stock outside the part, **Shortfall** for part material missing from the stock and **Shared** for the intersection. A larger stock volume can still leave a shortfall. Select a region for its bounds and supporting faces, then use **F** to frame it. The loaded snapshot lasts for this dialog. Choose the file again to read changes on disk. This comparison does not align models, revise the virtual blank, verify registration or assess physical readiness.

**Keep the stock placement.** After a successful comparison, choose **Save registration…**. Pick a new .qstock file. It records the part and stock fingerprints and the exact XYZ translation in millimetres. Keep both original STEP files separately. Return to **Compare stock…** for the same part and choose **Open registration…**. Pick the .qstock file, then the matching stock STEP. Renaming a file is fine if its contents are identical. Create Mill verifies both models and measures them again. The order matters. Reversing part and stock changes the question. This file contains no paths, model bytes, results, stock approval or setup instructions. Its checksum detects inconsistencies and cannot authenticate an author.

**Check the whole counterbore.** The CAM inspector lists verified counterbores separately. In Browse, select either wall. The section starts at the wider opening. The upper list still reports local coverage of each segment. The whole result gives the shoulder depth, through pilot and two nominal cutter records, including the flute length required from the wide mouth. On the cover example the pilot extends 4.5 mm below the shoulder and requires 7.5 mm of reach. The same row can serve both roles.

**Compare libraries** shows the two stage choices for each library. The through pilot volume starts below the shoulder to avoid counting the wide section twice. Check original row identities and ties in the details. Full nominal coverage describes just those two ideal volumes. Counts, assignments and the shared summary retain their original local scope. Countersinks and unverified compound geometry remain unassessed. **Locate** shows the original walls.

**Compare libraries.** Select one to eight Fusion exports. A is the active study. You can cancel while Create Mill checks the files. It reuses the ordered geometry of the current STEP study, reads each selected path and ranks matching library exports once per comparison. A stopped or incomplete comparison keeps the active library. Switching to a reviewed file checks its contents again and builds a fresh study. One selection opens its comparison directly. Multiple selections show coverage, holders and changes against A in picker order. **Inspect changes** opens the comparison with one B. **Unresolved in every library** filters to the same occurrences unresolved in A and all selected exports. Check the fingerprint next to repeated names. A positive volume difference means B leaves more material.

**Why counts can differ from an older plate project.** Compare libraries uses live results. On the 69-opening goBILDA plate, compare Copenhagen.tools (A) with Carbide3D.json (B). B now has 64 full results and 5 losses. The earlier rule required a width match for through slots and gave 24 full results and 45 losses. Create Mill still uses that rule to verify older plate records. Choose **All features** and select opening 44. A uses a straight sweep. B covers this slot and 39 others with a narrower cutter and an offset sweep. Choose **Lost full coverage** to see the five remaining losses. Escape closes this comparison and leaves A paused.

**Read a pocket comparison.** Select a recognized rectangular pocket to see **Pocket material remaining**. Below modeled depth counts the full footprint through the depth gap. Corners in modeled layers counts the corner portions only in the layers the disk reaches. B can leave less material in total while leaving more in those corners. A positive **B minus A** value is additional material. If either library lacks a modeled result for that pocket, the missing breakdown and differences stay unavailable. The values describe the local end shape, independent of the playhead.

**Inspect A** and **Inspect B** let you browse either cutter record. When several partial previews remove exactly the same modeled volume, the cutter inspector shows the selected row and the other tied records. Each record keeps its own reason for missing Full. The lowest normalized Fusion ID breaks the tie. Inspecting another record preserves the automatic preview.

**Show feature** keeps A and brings the selected occurrence into view. **Use library B** explicitly switches after checking the file again. A missing or changed file leaves A intact. Changing a library does not teach Create Mill a shop preference.

**Enlarge hole.** On a verified rectangular plate, select a round through hole in the simulation and choose Enlarge hole. Enter a larger diameter in mm. Rebuild and analyze creates a separate solid, reimports it and checks every opening and the volume difference. Compare Original and Variant. Save STEP copy requires a new filename. The original stays open. Reopen the copy to run another study. The export is geometry only with a fixed neutral STEP header timestamp for repeatability. Feature order can change. Recheck fixtures and motion for each new part. Unsaved previews are temporary.

**Sketch.** Choose Sketch on a verified plate, or press ⌘5 on macOS. The positive stock face supplies the outline and round openings. Dashed slots are references. Select a circle, type a larger diameter and choose Apply, then Review enlargement to check a single bore change against the solid and all openings. The enlarged copy has its own cutter analysis. The profile check covers editable contours only. An open, crossing, touching or duplicate contour blocks it. Construction geometry is excluded.

Use S, L, R and C for select, line chain, rectangle and circle. Click points or use the arrow keys and Return. Shift makes finer moves. Home centers the cursor. Option bypasses snapping. Escape ends a chain. General sketch changes are temporary and cannot create a solid. Save a reviewed enlargement before closing.

**Reopen one bore in Variant.** From Variant, Save plate project writes the original STEP bytes, including any header metadata, and one verified enlargement to a new version 1 .qplate file. For a sequence of edits use Edit plate. Connect the same Fusion library and use Open to rebuild and revise it. Save revision writes only the compact .qrev record. Open it while the identical source plate and library are active. The app finds the bore from the axis and center and rebuilds the child before showing results. Original and Variant switch between states. Saving a different diameter creates a new project. These files do not include fixture placement, library contents, review notes, a general sketch or draft recovery.

**Virtual Mill.** Choose Mill or press ⌘4 on macOS. Open a local UTF-8 text document up to 1 MiB and 50,000 physical lines. The left pane preserves original bytes. Apply a line edit in the working copy, undo or redo up to eight edits, and use ⌘F to search either pane. Move between changed lines and expand SHA-256 to compare full document identities. For complex edits the app groups ranges and flags them. Return and Shift-Return move between exact, case-sensitive matches. Escape closes search. Lines longer than 2,048 bytes have a clipped, read-only preview. Search still reports the absolute byte offset. Edits stay separate from the original. Choose **Path review** to evaluate the supported subset, or **File** for local reviews, receipts and optional drafts. The open STEP, virtual translation, machine references and vise study remain independent. No machine connection or command export is provided.

**Link.** In an opening study on the Mac, explicitly allow access for ten minutes. Any process under this local account can then read dimensions and tool results, navigate playback and propose a larger through hole or a longer through slot. A proposal stays pending until dismissed or opened for review. Opening it ends access. Stop link, leaving the study, switching to Fixture or Motion, changing libraries or expiry revokes the link. Terminal clients have no save command. A separate assistant may send results to its provider. Use public inputs.

**Pocket removal.** Press P in Cutaway to inspect corner material from above. Teal shows the nominal layers and amber shows where the modeled disk cannot reach the target profile. Only a full result counts as covered. When no disk covers the entire target, Create Mill previews the largest supported volume and reports the remainder. An unsupported profile has no preview.

**Fixture.** Open a single-solid STEP with the Fixture button. Inspect the actual part and fixture together, initially aligned by bounds center. Source restores the relative positions from both exported files. The XYZ fields change the fixture center relative to the part center in millimetres. These are illustrative placements. Click either result to locate the shared solid or closest points. F focuses, X toggles X-ray, and Home refits. VF-2SS projects the same fixture in the table and travel references.

The part check compares the original STEP solids. The final pocket check compares the fixture with the entire modeled removal volume of the selected rectangle, independent of playback position. A gap in one comparison can coexist with overlap in the other. Contact near the modeling resolution is uncertain. A failed check stays unassessed. The fixture and placement last only in this simulation session.

When a blind floor is verified, Create Mill opens Cutaway at that feature. Orbit the local section, scrub to the floor and compare it with the original mesh in VF-2SS. This view keeps the published [drawing](https://www.haascnc.com/content/dam/haascnc/pdp_feed/mld/vf-2_mld__1_2023.pdf#page=5) and [catalog](https://legacy-aem.haascnc.com/content/haascnc/mx/machines/vertical-mills/vf-series/models/small/vf-2ss.html) table widths separate. The reference placement is illustrative.

A nominal flat disk is evaluated on supported circular holes and straight slots, through or blind. Blind slots and closed rectangular pockets currently require an upward-facing (+Z) rim. Sharp corners retain material. Only local volumes are shown for these recesses. A supported disk can cover a hole directly or in one circular sweep. A blind slot requires a width match. Through slots use the width match first, with the offset option below. Stock shows cumulative removal from a virtual rectangular blank when the STEP geometry and volume support it. Use Result to jump to the end. Amber outlines mark unresolved openings. Next takes you to each one. Drag to orbit, Shift-drag to pan, scroll to zoom and press Home on the model to fit. Openings shows local coverage on the original design. The section applies only to the selected opening. A tie uses the lowest Fusion ID for display. Session changes do not alter saved reviews.

**When a flat cutter is narrower than a through slot.** If there is no eligible width match, Create Mill considers a flat cutter at least half as wide as the measured slot with enough declared flute length. A value nominally at half width can fall below the transferred measurement. The usual ranking picks the largest eligible diameter and uses the library ID to break ties. In an offset sweep, the maximum center offset is half the difference between the slot and cutter widths. Playback first deepens and extends the cut, then widens its envelope. The widening phase has no single cutter position, so the cutter marker disappears. The removal estimate describes nominal geometry. It supplies no approach, entry or motion plan.

For the verified REV plate, Carbide3D’s 3.175 mm flat cutter covers ten 3.2 mm slots in this model. Compare against Copenhagen to see the unresolved slots. The detailed terminal study reports `slot_sweep.mode` and `center_offset_mm` for assigned through slots. The optional assistant summary still receives counts only.

**Save a motion setup.** In Motion use Save after the assessment finishes. A fresh .qmotion file records source identities, fixed orientation, fixture placement, group, offsets, direction and the selected measurement. Open the same part, fixture, library and optional spindle inputs again and use Open in Motion. This reloads the settings on those inputs and recomputes the measured pose. No paths or measured results are loaded from the record. The local checksums verify consistency only.

**Motion.** Open a fixture, then Motion. Create Mill uses the embedded holder of the assigned Fusion record. Add a spindle STEP to include it. The two bodies translate as a fixed group. Choose Across X or Down Z. Y and Z locate the holder base relative to the part center. The Z field is the endpoint for a downward pass. Adjust the jaw under Fixture. Each result selects a measured pose. Play pauses when it crosses the selected overlap. Show pose returns to that measurement. F focuses it and X toggles transparency.

**Spindle assembly.** Choose a STEP or a ZIP in Motion. For an assembly, select a STEP member if needed and check the solids that belong together. Click directly in the 3D view or use the arrow keys and Space. **Checked only** hides the others. Set the source axis pointing from the mating datum into the body. Enter that datum in the source frame in millimetres. Apply moves this point to the center of the holder’s top plane and aligns the axis to +Z. Cancel keeps the previous check. **Solids…** reopens this editor. A reported axial face diameter comes from the largest coaxial exterior cylinder spanning 360°. Cutouts are possible. It does not identify a spindle model.

The reader takes a single self-contained STEP root with at most 128 solid occurrences. A group holds up to 16. ZIPs up to 64 MiB can contain multiple STEP members. The chosen member must be at most 16 MiB with a compression ratio up to 200. The reader opens no external references. When only the command-line desktop launch option --spindle is used, one upright solid defaults to its bottom center. For a different assembly, load it from Motion to choose the group.

For the exact [HTNC project kit](https://github.com/tdkton/5_DOF_ROBOT_CNC/blob/455c819e043ddf5af2bfc1bdbc5e61364370472f/CAD_Design/HTNC%20800W-1500W%20KIT.step), Create Mill recognizes the pinned five-solid file and initially checks the three spindle solids of product 71 with source axis +Y and datum at the origin. The example uses [community Langmuir data](https://github.com/ckoval7/fusion360-tool-library/blob/main/Langmuir-Non-Ferrous-DLC.json). Neither file verifies Haas hardware or mounting compatibility. The VF-2SS spindle remains unverified.

The solid worker checks the ends and subdivides intervals. For interval length L with endpoint gaps a and b, rigid translation bounds the gap from below by (a + b − L) / 2, reduced by a numerical band. Every interval of every component must be accounted for to report separation. An overlap is one positive common solid at the indicated pose. The percentage does not establish first contact. A sampled gap does not establish the global minimum. Uncertain or failed checks leave the pass unresolved.

No AI model has been trained. These geometric comparisons cannot establish machine behavior, stock condition, material response or physical clearance. Cutting trajectories, spindle rotation, acceleration, the complete housing and controller behavior remain outside this check. VF-2SS compares the part to the [published axis travels](https://www.haascnc.com/content/dam/haascnc/pdp_feed/mld/vf-2_mld__1_2023.pdf#page=4) with illustrative centering. Actual setup and controller behavior remain unknown. Assemblies still open for inspection. Missing or unsupported profiles never create a cutter.

**N51** is a native Python and Qt 6 preview. It opens your files and keeps local drafts separate. This checkout launches without Godot, a cloud account, an external example folder or a machine connection.

## Virtual Mill in N51

**Resume with stock.** On an eligible Working path, set the stock and preview it. Choose **File → Save project with stock…**. A new unencrypted `.millproject` includes both complete programs, any paired evidence, the selected event and display, blank bounds in mm, flat cutter diameter, spacing and the XY arc choice. Keep it private. Use **File → Open review or project…** to inspect the settings and explicitly approve rebuilding. The engine verifies the review and resamples the stock before replacing the current work. Playback starts paused. No grid, pins or rapid summary are stored. Ordinary reviews, receipts and drafts still omit these settings. No simulation establishes physical clearance.

If interpretation stops before there is a path to draw, the empty plot shows the blocking line, the reason and how far Create Mill got through the program.

Open **Mill** with ⌘4. Use **Program** (⌘1 inside Mill) to open an existing local program, check the interpretation assumptions, and choose **Path review** (⌘2). An unrecognized file defaults to **From program**, which requires explicit units and distance mode. **Absolute · XY** starts with absolute XYZ and the XY plane. The optional **Absolute · XY · M30** profile also recognizes a standalone M30 as an end marker. Create Mill does not simulate the machine effects listed in the [LinuxCNC manual](https://linuxcnc.org/docs/2.9/html/gcode/m-code.html). Earlier profiles keep their interpretation and saved positions. Older readers may reject reviews using the additional profile. The two CAMotics modes concern specific producer output and project examples. A producer declaration does not change the interpretation. Diagnostics report the first unsupported line and leave the rest unassessed.

Use the **Mill** menu beside Create Mill to change workspaces and pause this review. Return through Mill to resume the same session, including its working copy, camera and selected event. Close ends the review. A parked session lives in memory only. Save a review for use across launches. Press ⌘K to see commands available in the current workspace.

* In a compact Path window, switch the left panel between **Event** and **Source**, or **Motion** and **Records** on a published trace. The two toolbar toggles also let you show both panels or use the full width for the plot. Create Mill remembers each layout separately for path and material views while the review window stays open.
* **Playback** starts paused. Focus the plot or the event timeline and press Space to play or pause. Left and Right step across events including repeated visits to one line. At a blocker, step back to the last assessed frame. Press F9 for a line breakpoint, F8 or Shift-F8 to visit stops, and **Stops** to configure pause conditions and inspect warnings. Stops and camera positions are local view choices. The default rate is events per second.
* **Feed pace** switches a local Original or Working path from Events/s to the measured feed clock. Press Play separately. At 1×, a measured feed waits its programmed-feed equivalent. Choose ¼× or 4× to review slower or faster. A frame shows a completed event. Rapid moves, state changes, end markers and unavailable feed times add no wait. Use steps or Stops to inspect events that share a time. A pause discards any partial wait, so the next feed starts its full wait on resume. The reading counts measured feeds and shows whether the review covers only an assessed prefix. A stationary measured feed reads 0 s. **Actual cycle time and rapid travel are unknown.** Click Feed pace again to return to Events/s. Published record keeps its original transport.
* **Path metrics…** shows the selected move and the assessed path for the paused Original or Working copy. Check the source line, visit and leg. Lines without a move of their own show no selected measurement. The feed equivalent uses each measurable move’s own programmed rate. Supported XY arcs follow the interpreted curve. Check the counts for missing distances and rates. A known rapid chord joins two recorded endpoints. Actual travel and cycle time remain unknown. Changing display units leaves the underlying review and the event rate intact.
* **Inspect** a trajectory by clicking a segment. Click again for a coincident pass. Drag to orbit, Shift-drag to pan, scroll to zoom, Home to fit, and 1–4 to select projections. **Original path** and **Working path** use one interpretation. For eligible original LinuxCNC inputs a separate **Published record** shows the upstream trace. Agreement on reported coordinates is specific to that record. A trace can also exist for a program that stopped.
* **Set stock…** appears on an eligible **Working path**. Enter Min and Max XYZ in program coordinates and a vertical flat cutter diameter, all in mm. Choose a maximum sample spacing from 0.125 to 1 mm. Check the actual grid before choosing **Preview stock**. The blank and tool are your assumptions. The grid is limited to 8,192 samples per side and 1.6 million total. A coarse grid can miss removal between sample centers. A finer preview can exceed the work limit.
* **Temporary stock** follows assessed feeds through the selected event with a single vertical flat cutter. A complete path with an assessed end is required. Create Mill excludes stopped programs, tool selections, non-XY drilling cycles and unchanged programs reserved for paired project stock. Details lists the applicable restriction. Stock and Depth are sampled estimates. Zero lowered centers cannot establish absence of contact. Use XY to locate a tip below the entered floor. Reach, holders, work offsets and physical clearance remain unassessed.
* **Change or clear stock** by opening Set stock again. Cancel preview or press Escape to retain the last accepted view. The entered assumptions belong to the current Working revision. Drafts, saved reviews and receipts omit them. A saved temporary view returns paused to Path at the same recorded event.
* **Depth range** is available for the unchanged Flower mold and Bear relief pairs in Working **Depth**. Pause, then choose **Depth range** in the material strip or through ⌘K. The XY colors show how far apart the two depth bounds are, in mm. A narrow range can describe either deep or shallow cutting. Pin a cell for its depth interval below the blank top. The inspector gives the removed and remaining volume intervals for the modeled feeds through this event. The whole-cell bounds include spatial variation missed by a center sample. Rapids, controller behavior, tool deflection, collision and physical clearance are outside this model. **Refine** computes a smaller grid spacing and its ranges together. Cancelling retains the previous result. Toggle off to restore the prior camera. Request the overlay again after reopening.
* On **Bear relief**, the range calculation models the paired Ø3.175 mm upright ballnose over the feed moves. Use the 0.50 or 0.25 mm grid. **Finest range** means that the next refinement is available only in ordinary Depth. Switch off the range for 0.125 mm center sampling. The brightest color means a width of 1 mm or more. Pin a cell to see its full numerical interval. A feed can leave the bounds unchanged even when the tool moves.
* **Paired stock** uses an exact original program and its paired public project. Samples follow the modeled feed sweeps only. XY exposes sample depths and earlier contacts. XZ and YZ show sections. The bear and flower reliefs use a sampled height field. **Coverage** on Rotating squares and Scorpion gives a lower and upper volume for a single flat layer. A cell is proved full by one sweep. Unresolved cells may include fully covered material. Click for the first possible contact. **Refine** halves the maximum spacing down to 0.125 mm at the same event. Cancel retains the earlier grid. The center estimate is never a production volume or a physical clearance check.
* **Probe a sample.** With the stock or depth view focused, press P to enter XY. Click to pin a sample or move it with Shift and the arrow keys. Comma and period visit previous and next cuts of that sample. In Coverage they visit the first possible and first proven full coverage. Backspace clears the pin. XZ and YZ sections follow the pin. Rulers in XY use program coordinates.
* **Find a cut.** In Stock and Depth, use the brackets [ and ] to jump between events that lower at least one sampled point. Read the feed’s estimated volume, sample count and signed distances to the stock floor and sides. The nominal outline follows the cutter diameter. These readings cannot establish tool contact or machine clearance.
* **Compare paired grids.** After refinement the inspector compares estimated volumes against the previous pitch at the same event. The difference can have either sign and gives no error bound. A pinned location follows the finer cell containing the previous center. A tie goes to the higher index. The comparison is temporary and rebuilding a saved review recomputes the selected grid.
* **File** can save an unencrypted local .millreview with the source, working copy and any paired evidence. Reopen it to reevaluate those exact bytes and return to the selected line and event. A smaller JSON receipt records identities and review results without program text. Its checksum supports comparison, not authentication. Changes invalidate the previous study. On macOS turn on local drafts explicitly if wanted. After an interrupted save check the destination before continuing. Use a fresh name when another window owns the copy.
* **Machines** (⌘3) separates searchable catalog rows, local definition diagrams and two independent Vismach mesh assemblies. The vertical mill uses XYZ simulation settings. The router sliders are illustrative model coordinates. Select a component, isolate it, inspect its parents and reset the pose. A matching model name cannot establish a machine configuration. The two assemblies keep their own poses for this session. A fixed camera frame makes relative travel visible. Home refits. In the mill model, each carousel index represents 36 degrees of illustrative rotation.
* **Fixture** (⌘4 inside Mill) opens the original Carvera Air vise. Select an occurrence, enter a relative translation in millimetres and measure. Select a pair and press F to focus the shared geometry or closest points. X toggles X-ray. Home frames the assembly. Expected contact is a note. Static gaps, shared volumes and uncertain pairs stay visible. These edits are session-only and do not place the vise relative to a toolpath.

### Inspect a tapered cut

Open the original CAMotics `examples/vcarve/vcarve.ngc` with the unchanged `vcarve.camotics` beside it. On those program bytes, Create Mill suggests **Nominal XYZ endpoints**. An older saved review retains its original interpretation. The nominal profile accepts a single supported G64 declaration before the first motion. It follows straight programmed endpoints and leaves [controller blending](https://linuxcnc.org/docs/stable/html/gcode/g-code.html#gcode:g64) unmodeled.

Choose **Path review** and switch to **Stock** or **Depth**. In XY, pause at L12, event 8, at 0.25 mm maximum spacing. Use **This feed** to see which points changed. L13 repeats a position and adds no lowering. Pin a sample and step through the next feed. Open Details for the verified project, tool assumption, grid spacing and stock limits. **Refine** halves the maximum spacing to 0.125 mm. The integral of sampled depths can change in either direction.

The paired estimate models the single upright pointed cone described by that project, 2 mm in diameter and 2 mm high. The program has no explicit tool call. Only the recorded feeds lower a sample. Some rapid endpoints lie below the stock top. Travel between rapid endpoints, real cutter shape and machine behavior are unknown. There is no verified conical Coverage or entered flat-stock result here.

With the wrong or missing companion, review the path and choose **Recheck files** after restoring the original pair. A modified Working copy has no claim to the Original stock. A saved review uses its embedded inputs. Opening an invalid review or cancelling while opening from the player preserves the current paused selection. A previous version may refuse the new profile.

### Inspect one feed

In **Stock** or **Depth**, choose **This feed** on an eligible study, or use ⌘K to find it. The path pauses in XY. The base shows the running result. The line shows this event’s path and the marks show which sampled centers first dropped below the top, or dropped deeper on this feed. A feed can have a path and zero changes. A state, rapid or end has no feed layer.

Click a sample to pin its change without leaving the current event. Step forward and back to see the same point on different visits to a source line. The historical controls still take you to another change deliberately. Above 16,384 changes, Create Mill hides all sample marks for the event and retains the path, totals and exact pin inspection. Zoom and pan while in XY. With an assessed feed selected and the view focused, press **F** to see the feed up close or **Home** to fit the stock. This changes the view only. A different projection or a new result clears the layer. It is a temporary display setting.

### Review rapids

Pause in Working **Stock** or **Depth** after entering temporary stock. Choose **Review rapids…** (compact **Rapids…**) or find it in ⌘K. Create Mill compares each assumed straight rapid with the heights left by the earlier feeds. Filter the list by Face below, Edge unresolved or Unassessed. A count of events differs from a count of sampled centers. The same location can appear on several events.

Use the arrow keys, Home or End to browse. **Go to event** or Return takes you to that visit and leg. You can inspect its individual centers with **Compare rapid…**. Choose **Back to rapids…** and **Return to start** to recover the exact working line, even a comment. Navigating elsewhere or changing setup ends this visit. Closing the list before a jump leaves the path untouched.

The list has a limit of 8,192 rapids and a separate work limit. If the comparison stops, no partial list is shown. A known rapid can still be inspected individually. The list, pins and entered stock are temporary. Neither the assumed segment nor any sampled height establishes actual travel, contact or clearance.

**Compare spacing.** In the completed list, choose **Other max** and then **Compare spacing**. The second calculation uses the same program, stock dimensions, flat disk and interpolation choice. Check the actual XY steps on both grids. Changed categories means at least one type of observation appeared or disappeared for that event. Counts only means the same types occurred in different numbers. Sample centers can differ between the grids.

**Go to event** and **Compare rapid…** use the current stock. **Back to rapids…** restores the comparison. **Current only** restores the previous list, filter and row. Escape cancels an active calculation. A refused comparison leaves the current list available. No alternate dimensions, marks or results are saved. Actual rapid travel and conditions between samples remain unknown.

### Compare one rapid

With temporary stock open in Working **Stock** or **Depth**, pause on a rapid with known, different endpoints. Choose **Compare rapid…** or find it in ⌘K. Create Mill assumes a flat disk traveling on one straight segment. It compares the lowest face height at each sampled center along that segment to the height just before this move. **Face below** means the signed difference is negative beyond the numerical guard. **At floor** means no stock is left at that center. A center very close to the XY boundary is **Edge unresolved**.

Click the plot or enter a **Sample ID** for the exact location, heights and segment fractions. The fractions run from 0 at the start to 1 at the end. A lowest point can fall between the endpoints. Above 16,384 centers the counts and individual readings remain available with the marks hidden. Closing the detail returns to the same event. A rapid never removes material in this preview. The actual path is unknown. This comparison cannot establish contact or clearance.

### Include interpolated XY arcs

For an eligible Working path, open **Set stock…** and enter the blank and flat cutter dimensions. If there are level, center-offset XY arcs shorter than a full turn, **Include interpolated XY arcs** is required for this estimate. The box starts unchecked. For unequal endpoint radii, Create Mill varies the radius linearly with turn angle along its visual curve. Actual machine motion is unknown. The status reads **Temporary · Interpolated XY** through every event in this preview, including straight feeds.

The solver bounds the distance from each candidate sample center to that curve independently of the display. A center lowers at most once per event. A possible lowering that cannot be resolved at the cutter edge stops the estimate. Complete circles, changes in arc height, multi-turn arcs and other planes are outside this preview. The saved review keeps its profile and position. The temporary setup, interpolation choice and estimates stay out of the saved review and receipt.

### Inspect one motion

In Working path, Original path or Published record, press F in the plot or choose **Focus motion** to pause and frame the selected move in the current camera. Home restores the full plot or isolated range. A layer must be visible. A blank, a state change or a stopped line cannot be used to frame the previous move. Center coordinates carry explicit axis labels in plane order, including Cz then Cx in ZX. A closer view can refine the displayed arc. Paired overlays retain their common drawing tolerance. This does not change the stored events or the receipt.

### Inspect published motion

* **Compensated paths.** Choose Published record and then Compare passes. Switch groups with Page Up or Page Down in the plot. Hide a pass to see the paths beneath it, drag to pan or press F to frame one motion. Home fits all three passes. The arrow follows the selected feed, the cross shows an arc center, and a dashed radius links the center and the two ends. The sweep uses the printed endpoints and center. When their radii differ the display interpolates between them. Each entry shows a point. Dotted feeds follow the off marker. Save and Back both use the selected physical record row. The filters and zoom are temporary.
* **Door latch cam.** In Published record, jump by operation, level or radius. A radius interval starts with the marked arc and includes later moves until the next marker of that type or the level end. Level names include the operation since equal depths can occur in different operations. Values in these labels always use mm. F8 and Shift-F8 visit the next and previous range start. Changing the marker type keeps the cursor still.
* **Inside corners.** In Published record, select one of six marked contours, then choose Match to switch between corresponding local motions in XY and ZX. The source plane order is X,Y for G17 and Z,X for G18. The XZ camera is a view direction. Motions outside the paired intervals have no match. Newly opened cam and corner examples isolate a range. Toggle Isolate to show the entire path. Moving beyond all marked ranges restores the whole view. Playing the record still follows every motion. The Match button switches between the XY and XZ views when either is active. Other camera angles remain unchanged.

All three originals still stop at line 1 in the local assessment. Create Mill reads separate byte-pinned LinuxCNC test output. It does not execute macros or calculate cutter compensation. The baseline in Compensated paths compares literal lines in order against the printed XY endpoints, arc centers and turn signs. This assumes absolute XY and incremental IJ in G17. There are no source numbers in the record. The two side passes have group labels only. Edited working copies lose comparison and marker controls.

For the private reference library, add `--mill-library "$PUBLIC_MILL"` to a launch or choose the external inputs folder in **Examples**. Use `--mill` with one of `editor`, `cycles`, `record`, `passes`, `corners`, `relief`, `stock`, `coverage`, `machines`, `vmc`, `router` or `holding`. Use `--mill-file` with a local program or .millreview instead for direct review. The library is optional and excluded from the source package. The tests use the external LinuxCNC 2.9.10, CAMotics 1.2.0, Autodesk machine and Carvera files with identities recorded in the corresponding readers. Add `--mill "$PUBLIC_MILL"` to the candidate check below to include the library phases. Include the original `camotics/examples/vcarve/vcarve.ngc` and `vcarve.camotics` named in `tests/public_mill_vcarve.py`.

## N51 measurement trial

In Design with a model open, press ⌘K and search DI or DIST. Press Return and select two feature centers on the model or in the lists. M still toggles Measure. In 3D, verified coplanar circular through openings with matching approach axes show the gap between the selected rims alongside their center distance. Choose **Rim gap** to see the two nearest entry points. Saving still pins the center measurement. A named or completed pair prompts before a switch would discard it. On a supported single solid, drag to orbit, Shift-drag to pan and use F to frame a selection. A dimensioned local section shows the verified through diameter and thickness. Escape cancels measurement. Simulation remains hidden during a measurement. This build keeps drafts in its own N51 profile.

## N51 workspace

**View controls.** In the machine diagram or assembly choose Iso, XY, XZ or YZ. With the view focused, keys 1–4 use that order. Home fits the view. A free orbit between presets clears the check. Search for a view with ⌘K in the active workspace. Only available actions appear. A view change leaves the design, machine position and simulation event alone.

For contributors, use the [design guide](DESIGN.md) and the [screen brief](Design/Screen-template.md) before changing a workspace.

The left rail switches between Design, Plate, Sketch, CAM, Mill, Reviews and Inventory when available. It collapses to icons on narrower windows. Hover for the command and shortcut. Press ⌘K to search available actions. Use the up and down arrows and Return to choose one. Escape returns without acting. On Windows use Ctrl in place of ⌘.

- **Plate** (⌘7) opens a verified rectangular through plate. Select a side and drag its arrow or type a signed offset in mm. In a true edge view use the model list and a typed offset, or rotate back to see the arrow. A positive move extends that side. Select a round through opening to enlarge its diameter. Select a through slot to edit **Overall length**. The preview extends both rounded ends equally, holding width and midpoint fixed. The dashed outline is proposed geometry. Rebuild reimports the result and repeats the study. While a preview is pending, either rebuild or discard it to switch targets or move through history. A rejected or cancelled rebuild keeps the preview and the prior solid.
- **History** supports up to 12 plate edits. Select a step or use Undo and Redo. Choose **Revise step** to change a value and replay the later operations. A failure keeps the prior history. A successful new edit made at an earlier step replaces the redo branch.
- **Compare edits** measures the current rebuilt step against **Original** or the **Previous** step. Teal shows material added and orange hatching shows material removed. Inspect both numbers before looking at the signed net. The viewer can frame a selected region with **F**. Face numbers belong to their respective STEP snapshots. The reported volumes come from the solids. Triangle meshes are optional display aids. An unresolved comparison leaves the edited plate and its cutter study unchanged.
- **Save plate project…** (⌘S in Plate) stores the original STEP with its metadata, the cursor and all verified edits in a new .qplate. You can save on Original when there are redo steps. Reopen with the identical Fusion library. The original and every step are checked before the editor opens. A project retaining any slot edit uses version 3 and needs the version 3 reader introduced in N49. Side and bore histories still use version 2. Earlier single-bore projects open in Variant. **Save STEP copy…** writes one new solid for the displayed rebuilt step without an editable timeline. Neither action replaces an existing file.
- **Switching projects.** If Create Mill asks whether to save pending changes, Cancel keeps the fields in place. Applying the first change after inspection may create a private recovery draft. In that case Save shows the review preview and offers a new .qbrief. A plain setup outside a review session uses .qsetup. A change to the incoming file during the prompt stops the switch.
- **Version 1 and 2 project counts** use the original width-match rule for through slots in the saved record. Reopening validates that whole record and runs the current analysis. The live coverage can increase when a narrower cutter is eligible. A change to the plate, bore, library or intervening history still requires an exact verified rebuild.
- **Final stock** shows the automatic result at the selected history step. Compare the blank, the STEP solid, modeled removal, excess and remaining volume. Amber marks unresolved material. Choose another history step to compare. Use **Back to plate** before editing or saving a STEP. Saving the design exports the rebuilt solid, never a sampled stock surface.
- **Library changes** pause playback. On the same part, an unfinished study keeps the identified opening, fraction and stock camera. A completed study without a fixture starts again. A loaded fixture retains its opening, spindle orientation and offsets even at the end. Changing the library in Edit setup keeps unapplied text in the editor. The new library requires fresh results. A missing holder can prevent a Motion result. A rejected library leaves the previous study in place.
- **CAM geometry** (⌘8) opens the automatic profile and floor observations. Search for a dimension, exclusion, type or exact face number such as F64. Combine terms to narrow the results. Face numbers start at one. Hover a face option for its zero-based terminal index. Choose Detail to see an axial profile or trimmed floor. In Part, click a surface, drag to orbit, Shift-drag to pan and press F to frame. Unclassified surfaces remain selectable. These observations do not increase cutter coverage.
- **Setup review** is available from a completed Motion study. Check the inputs, all pairs and any missing evidence. Select a pair to show its recorded position. Previous and Next visit the nearest earlier or later measured fractions. Between them the pose is illustrative. X-ray and sections affect only the display. An excluded pair needs a reason. Restore it explicitly or close the review to return to the full results. The study does not establish machine registration or first contact.
- **Drawing** opens an ASCII DXF reference up to 4 MiB and 20,000 entities. Review the layer list and omissions before measuring. Confirm compatible source units before reading a distance. Unsupported entities, frozen and off layers do not supply geometry for picking. Measurements and layer changes stay local to the view.

For the same automatic geometry observation in a terminal, use the configured reader and run `"$QCAM_PYTHON" -IB tools/spindle.py regions --part "$PUBLIC_STEP" --library "$PUBLIC_LIBRARY"`. This command leaves the STEP and connected study unchanged.

- **Design** (⌘1) returns from simulation to the current model. Choose Simulate to go back. On the stock viewer use 1–4 for Iso, XY, XZ and YZ or 5 for Low. The face-on view depends on the STEP opening axis. On the short goBILDA plate it is YZ. An edge-on view hides the opening targets. Home resets the view. These controls leave the study unchanged.
- **Sketch** (⌘5) can project a validated revision. Select the center bore on a verified plate and choose Copy as guide. Edit the linked bore through Edit bore, Rebuild and analyze, then Project to sketch. A detached construction circle keeps its earlier size. A missing or ambiguous source blocks the projection. Undo restores the prior sketch. The source study stays open.
- **CAM** (⌘6) in a study opens the feature browser. Search by opening number (for example #1), name, dimensions, record or rejection reason. Filter by type and coverage. Show feature opens that occurrence on the original model. Opening the browser pauses playback and ends any active terminal grant. In a pocket cutaway choose Depth (D) and Corners (C) to locate the material below reach and the separate residual inside reachable layers. The terminal also returns pocket_residual when this division is known.
- **Mill** (⌘4) has a Producer dialog. Enter a producer and evidence reference, optionally a release, post, revision and settings. Keep the declaration for this session or save a fresh .qproducer file (up to 4 KiB). It stores metadata and original identity only. Reopening a text document always starts with unknown provenance. Load the declaration explicitly against the same original bytes. Pending and edited working copies are excluded. All declarations remain unverified.
- **Reviews** (⌘2) and **Inventory** (⌘3) keep separate working state. Open the inspector with ⌘⌥I where available. Desktop gestures are local and do not issue any machine instructions.

## Plugins

**Code → Terminal** offers **Open** to use an existing login and **Sign in** to start the installed client's own login flow in the local Finder app. Command availability only indicates that Create Mill found the executable. Create Mill checks only for commands in `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. If a command is absent, **Install guide** opens the provider's documentation. **Check again** repeats discovery. From source or on unsupported platforms, copy the command into a trusted terminal. A pasted command runs in your current directory, so choose an empty folder first. [Codex](https://learn.chatgpt.com/docs/auth) uses `codex login` and [Claude Code](https://code.claude.com/docs/en/cli-reference) uses `claude auth login`. Sign-in may open a browser.

The Finder handoff uses `~/.qcam-assistant` as a private starting directory. It sends no file path or summary to the command. The directory is not a sandbox. Each client has its own account, local permissions and network settings. Create Mill cannot confirm an account state or a completed sign-in.

**Code → Share review** shows the exact counts available from the current view. **Show feature** or **Show line** takes you to the first flagged CAM opening or the working program blocker when available. **Copy summary** is enough for a browser chat. **Share for 10 minutes** makes those counts readable by applications under the same local account. Use **Stop sharing counts** to end new reads. If the wider CAM Link is active, choose **Stop link** in CAM before enabling a summary share. Assistants may send results to their provider.

Use **Code → Plugins** to find the Claude Desktop extension, ChatGPT plugins or local Claude Code and Codex marketplace. For the two terminal clients, keep the extracted Create-Mill-Marketplace folder in a permanent location. Open Terminal in its parent folder. Review each command, copy it with **Copy 1** or **Copy 2**, and run the two in order. Create Mill never installs a plugin from that panel. See the [setup and privacy guide](docs/plugins.md) for the individual packages and their limits. No Node runtime is needed for ordinary desktop work or a pasted summary.

## Local terminal

After setting the two Python paths, an engineer or a terminal agent can analyze all recognized features with one command. No face or tool selection is required.

~~~sh
"$QCAM_PYTHON" -IB tools/spindle.py analyze --part "$PART" --library "$FUSION_LIBRARY"
~~~

Results are one JSON object. Each feature includes the source key, status, reason, tool ID when available, ties, holder availability and local remaining volume. `axis` is the outward unit normal at the opening. For a slot or a rectangular pocket with a distinct long side, `length_axis` is the in-plane unit vector along its length. Both signs describe the same line. A pocket within 0.00001 mm of square has no such field. Neither vector specifies a travel direction. `analyze` and `evidence` give lengths in mm and volumes in mm³. An unknown volume is null. The engine never adds local volumes to claim a whole-part result.

In **Compare stock**, **Part** and **Stock** show the individual solids in their measured positions. **Overlay** shows both without the opaque change regions. **Changes** restores the excess and shortfall colors. Selecting a region returns to Changes. In Plate, **Compare edits** uses the same controls with **Before** and **After**. The viewing controls preserve the measured volumes and camera.

Use `stock` to compare a separate single-solid STEP against the same target and automatic study. Choose exactly one placement. Use `--offset 0 0 0` for the exported coordinates or supply the known translation in mm. `--registration` reimports both models and checks a saved registration. Rotation is fixed.

~~~sh
"$QCAM_PYTHON" -IB tools/spindle.py stock --part "$PART" --library "$FUSION_LIBRARY" --stock "$STOCK" --offset 0 0 0
"$QCAM_PYTHON" -IB tools/spindle.py stock --part "$PART" --library "$FUSION_LIBRARY" --stock "$STOCK" --registration "$PLACEMENT"
~~~

The `target` object contains the same feature results as `analyze`. Separate totals give the shared, excess and shortfall volumes in mm³. Each region has XYZ limits in part coordinates and one-based source face numbers where known. Repeat with `--part-sha256`, `--library-sha256` and `--stock-sha256` from the result to require the same inputs. A small or zero shortfall cannot establish setup clearance or tool access. The command writes no review or program.

For a separate translation check, inspect the spindle first. The following grouping applies only to the HTNC example.

~~~sh
"$QCAM_PYTHON" -IB tools/spindle.py evidence --part "$PART" --library "$FUSION_LIBRARY"
"$QCAM_PYTHON" -IB tools/spindle.py replay --part "$PUBLIC_SMALL_PLATE" --library "$FUSION_LIBRARY" --revision "$BORE_REVISION_FILE"
"$QCAM_PYTHON" -IB tools/spindle.py inspect "$HTNC_STEP"
"$QCAM_PYTHON" -IB tools/spindle.py simulate "$HTNC_STEP" --solids 1,2,3 --axis=+Y --datum 0 0 0 \
  --part "$PUBLIC_DRAWER" --fixture "$PUBLIC_JAW" --library "$LANGMUIR_LIBRARY"
~~~

Use **members** with a ZIP, then give **inspect** or **simulate** the ZIP and **--member** with the exact name. Provide **--archive-sha256** from the listing and **--sha256** from inspection to reject changed bytes. Pin analysis inputs with **--part-sha256** and **--library-sha256**. The translation command defaults to the first recognized feature with an assigned holder. Select another by its one-based **--feature** number. The returned start and end locate the holder base in the part frame. A measured overlap reports a specific source occurrence. Only a separated result has a positive interval bound. A failed command returns a JSON error and exits nonzero.

Commands run offline without opening a window, modifying a document or connecting an account. Treat filenames as untrusted data. Use only authorized public files with an external assistant. A terminal client can transmit tool results under its own settings. No MCP server or live editing session starts here.

### Preview a longer slot

In the verified source folder, run **analyze** first. Use its `sources_sha256.part`, `sources_sha256.library` and the one-based feature number of a **Through slot** from that exact report. Enter the desired overall length, including both rounded ends.

~~~sh
"$QCAM_PYTHON" -IB tools/spindle.py preview-slot --part "$PART" --library "$FUSION_LIBRARY" \
  --part-sha256 "$STEP_DIGEST" --library-sha256 "$LIBRARY_DIGEST" \
  --feature "$SLOT_NUMBER" --length "$LENGTH_MM"
~~~

A successful response includes the original and revised opening, their current coverage, the measured decrease in mm³ and the geometry fingerprints. Feature numbers can change on reimport. The command uses the Plate rebuild and returns local JSON only. To keep the new solid, repeat the edit in the desktop and choose **Save STEP copy** after checking the result. This command is separate from the count-only plugin and has no access to an active desktop review.

### Compare, preview and navigate

~~~sh
"$QCAM_PYTHON" -IB tools/spindle.py compare --part "$PART" --library "$FUSION_LIBRARY" --against "$SECOND_LIBRARY"
"$QCAM_PYTHON" -IB tools/spindle.py variant --part "$PUBLIC_SMALL_PLATE" --library "$FUSION_LIBRARY" --feature 1 --diameter 15
"$QCAM_PYTHON" -IB tools/live.py status
"$QCAM_PYTHON" -IB tools/live.py show 1 --revision "$REVISION"
~~~

Compare accepts --against-sha256 in addition to the two original input pins. Variant is a dry run on a supported plate. The diameter example applies only to the original small goBILDA plate. For live navigation, take REVISION from a fresh status after granting Link. See tools/live.py --help. The link uses owner-only named pipes under ~/.qcam-link with bounded messages. A forced exit can leave the study pipe behind. If access fails, check for an active session and inspect the private folder before any cleanup. The app refuses to replace an existing entry.

**Propose a longer slot.** In an active CAM study of a supported plate, grant **Link** only to local programs you trust. Run `tools/live.py status` with the same Python as above. If `propose-slot` is available, use `tools/live.py propose-slot FEATURE LENGTH_MM --revision REV` with the one-based CAM opening number of the verified through slot and the current revision from status. Enter the new **overall** length, end to end, in millimetres with up to six decimal places. The width and center stay fixed. The request only offers an edit. Click **Review slot** on the proposal or find **Review slot proposal** in Commands. Review ends the link and opens the same editable Plate preview used for a manual edit. Check clearance, choose **Rebuild plate** and compare. Save a separate project only if you want to keep it. The **×** button or Escape clears the pending offer. A changed study or expired link requires a fresh request. There is no file or machine command on this link.

## Assembly loading

The assembly reader computes component limits from the original solid geometry. For curved faces inside proven component bounds it can skip the expensive search for tighter face bounds. Those internal envelopes are excluded from individual face measurements. The displayed triangles and the placement hierarchy still come from the STEP transfer. N22 reviews use the earlier face data format and must pass the original geometry and receipt hashes. Those legacy opens may take longer.

When opening another review of the exact assembly already in the viewport, Create Mill can reuse its mesh. It compares the full STEP bytes and reader format, rechecks the geometry and rebuilds the index. Selection, hidden parts, sections, notes and the catalog revision always come from the document being opened. Changing the model or leaving the document ends reuse. There is no persistent mesh cache.

## Inspect an assembly

1. Open a self-contained STEP assembly in Workspace. In the brief, **instances** count placed parts and **unique parts** count distinct leaf definitions. A single component can contain several solids.
2. Click a visible part or press ⌘F. Search by name or instance number and press Return. **Next copy** steps between placements of the same definition. **Properties…** shows the instance path, original labels, model bounds, sum of solid volumes and placement. Overlapping volumes count separately.
3. Select a branch to isolate it or hide a part to inspect the interior. Use the section controls to clip the display. **Show all** restores hidden parts. Escape clears search or isolation before clearing selection.
4. Add a note and use ⌘S to preview and save a new **.qbrief**. Reopen it with N51. The review embeds the source, hierarchy and selected path, section and visibility state. Each path belongs to one exact STEP file.

Assembly inspection supports one embedded root, solid components and a single supported length unit. External links, unresolved parts and mixed units are outside this scope. Limits include 16 MiB STEP, 256 hierarchy nodes including the root, 12 levels below it, 8,000 faces and 280,000 display triangles. The static mesh is approximate. Large files can take time to open. Feature grouping and center measurements apply to single solids.

## Inspect a solid

1. Click **Open file…**, press ⌘O or drop one local STEP solid into Workspace. Home creates no example files. All model measurements use millimeters, including when STEP declares inches.
2. In **Review brief**, select a recognized group by type and size. Use the arrow keys to step through its members. Choose **Browse all faces** to find a numbered surface, inspect area and extents, or look at geometry outside the recognized groups. Recognized groups can be incomplete.
3. Choose **Measure** or press M with the canvas focused. Click two marked hole openings or verified slot centers, or use the two lists. **3D** includes all three model axes. **XY**, **XZ** and **YZ** give a projected distance. Signed offsets always run from A to B. A projected zero can be a valid result for different centers. Reverse swaps the direction. Free points and arbitrary pocket markers are excluded.
4. Give the measurement a name and choose **Pin centers**. Escape cancels the unfinished measurement. Keep up to 24 pins. Choose a pin to inspect, rename, update or remove it. The newest or last updated pin appears on the model. **Dimensions** hides it without deleting it. Clipped or very close endpoints may have no on-model label. Read the pin in the brief or reset the view.
5. Add a review note. **Source evidence** separates actual and declared file names, header text, your labels and document references. A name discrepancy alone does not establish a revision change. **Verify a STEP file…** compares bytes to the embedded model without changing it. The comparison is temporary.
6. Use ⌘S, inspect the preview and save a fresh **.qbrief** outside the checkout. The review contains the STEP files, applied inspection, any full attached inventory and the pinned catalog revision. Move only the review to a different directory and reopen it. The reader rebuilds the geometry and recalculates measurements. A changed identity or inconsistent measurement is rejected.
7. Use N51 to open reviews saved here. Earlier unmeasured reviews retain their original evidence when read. This version leaves older local draft profiles untouched.

Use **Reviews** for a separate part review with a drawing or CSV, and **Inventory** to edit a local catalog. A setup (.qsetup), a catalog (.qcatalog) and a review folder are distinct documents. A .qbrief embeds its reviewed inputs. Old folders that relied on an externally staged sample need the original source.

## Set aside a review

The first applied change in Workspace creates a **Local draft** containing the model, attached inputs, inventory pin and your latest applied edits. An untouched open creates no draft.

1. Open a STEP, select a feature and add a note in the brief.
2. Choose **Set aside** or press ⌘N. Home lists unfinished reviews with their notes and pinned item revisions. Matching titles also show short IDs.
3. Open another STEP file or review. Edit it and set it aside. You can also open another document directly with ⌘O. Create Mill checks the active working copy before switching. A rejected file leaves the current review open.
4. Select a draft by clicking it or using the arrow keys and Return. After restarting, a single draft resumes directly. With multiple drafts, choose one on Home. **Refresh** picks up changes from another window. Only one window can edit a particular draft at a time.
5. Choose **Save review** and a fresh filename to keep a portable .qbrief. **Discard draft…** asks before removing only this working copy. Saved files and other drafts stay intact.

An explicit file on the command line opens independently when the drafts are readable and no save remains unconfirmed. Otherwise recovery takes priority. Normal close retains applied draft changes. Apply or revert outstanding setup fields before switching.

## Resume an interrupted review

Create Mill verifies the local draft and records the approved destination and review hash before attempting a save. A draft is unsaved. Create Mill never publishes it in the background. If interrupted, open the draft labeled **Check save** and choose **Check destination**. Setting it aside preserves that check for later.

| Result | Next step |
| --- | --- |
| Exact review found | Continue with the confirmed file. No second copy is written. |
| Destination empty | Keep editing or deliberately save again. |
| Different file found | Choose a new name. The other file stays intact. |
| Cannot verify | Check storage, then check again. Editing and saving stay paused. |

After an empty or conflicting check, the local draft retains the previous destination and expected hash. These describe the previous attempt. A later edit stays unsaved. Hover over the local draft status to see the previous destination. Only a confirmed save or explicit discard clears the working copy. **Keep local draft…** makes a separate portable .qdraft when a save is unconfirmed.

**If storage fails**, keep the window open. Check free space and close other N51 windows using the same draft. Create Mill warns when the latest edits are unprotected. Saving stops if the private copy cannot be verified. Preserve an unreadable recovery folder intact before investigating. The journal and its input snapshot belong together.

**Local cleanup.** A confirmed destination stays saved even if clearing the local copy fails. A pending removal has a separate retention warning. Retry cleanup after restoring access. Create Mill verifies the original folder and exact local files before removing them. A pending save with no durable cleanup record still requires a destination check after restart. Avoid creating another revision of the same file.

**Privacy.** The local folder under Qt application-local data is **N51/Drafts**. On the Mac it is **~/Library/Application Support/QCAM/N51/Drafts**. Each independent review folder contains Review.json, a private input snapshot and a session lock while in use. Keep all its files together. Two drafts of one model each use their own disk space. The files include unencrypted inputs, notes and the destination path after a save attempt. Keep this folder private and outside sync services. Cleanup.json, when present, records the exact file identities pending removal. The input snapshot alone can predate the latest edits. Before writing input bytes Create Mill records the slot, folder identity, reserved file identity, previous draft and expected new checksums. The journal selects which snapshot is live. Retry cleanup only removes a verified inactive file. If storage fails before a discard decision is recorded, the draft stays open. Check storage and choose Discard draft again. An unreadable file blocks cleanup. If first journal verification failed, Discard checks the original folder, journal identity and input again. A partial file, altered file, unexpected link or an unverified journal can require manual investigation. The Mac build uses the system exclusive rename operation when creating a journal or cleanup record. A crash before the rename can leave private staged metadata. Do not delete files by name alone.

Recovery covers applied Workspace review edits. Unapplied setup fields, standalone setups, other workspaces and independent inventory edits have separate save behavior. Use the version that created the draft to resume it. N51 leaves N49 and earlier profiles alone.

If the reader fails, check both configured executables with **--check**. A rejected import leaves the current document open. A missing or altered runtime file calls for a fresh copy of the source.

## Optional local Finder build

On the Mac with the existing Qt and reader environments, a shared Python library and Apple command line tools, build in a new directory outside the checkout. Add `--mill-library "$PUBLIC_MILL"` to the build command to set the starting folder for optional public examples without bundling them.

~~~sh
"$QCAM_PYTHON" -IB macos/build.py --reader-python "$QCAM_READER_PYTHON" "../QCAM local"
open "../QCAM local/Create Mill.app"
~~~

This candidate ships as source only. The optional build produces a bundle that copies verified Python source and renders its icon from code. It uses relative paths to the two existing runtimes. Rebuild if either environment moves. This ad-hoc signed launcher is specific to the local machine. It has no Developer ID signature or notarization.

## Check the automatic workflow

Use the two original goBILDA plates below, the [REV Robotics 24 mm plate](https://www.revrobotics.com/content/cad/REV-41-1793.STEP) and the five original public Fusion exports specified by filename and digest in tests/public_cutters.py. Keep them outside source. The CAD models and public libraries have separate origins.

~~~sh
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_cutters.py "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_openings.py "$PUBLIC_PLATE" "$PUBLIC_SMALL_PLATE"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_simulation.py "$PUBLIC_PLATE" "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_stock.py "$PUBLIC_PLATE" "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_machine.py "$PUBLIC_PLATE" "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER" --rev "$REV_PLATE" --blind "$PUBLIC_FLOORS/Ko-Base.STEP"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_rev.py "$REV_PLATE" "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_automatic.py "$PUBLIC_PLATE" "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER" --rev "$REV_PLATE"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_recesses.py "$PUBLIC_FLOORS" "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_recess_view.py "$PUBLIC_FLOORS" "$LIBRARY_FOLDER"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_floors.py "$PUBLIC_FLOORS" "$LIBRARY_FOLDER"
~~~

## Check the candidate

The complete command below covers terminal slot proposals, saved stock placements, feed pace, the Design slot summary, Plate change regions, STEP stock excess and shortfall, Bear ballnose ranges, plate replay across versions, two-way slot navigation, two-stage counterbores, bounded relief, verified through-slot edits, saved coverage compatibility, offset slot sweeps, paired tapered stock, slot coordinates, cutter groups, path metrics, paired perpendicular datums, browsed pocket dimensions, alternate rapid sampling, opening offsets, pocket options, whole-program rapid summaries, plane spacing, pocket comparisons, assumed rapid segments, the hole table, Openings camera, cross-view selection, coverage search, cancellation during library comparison, XY arc stock and fresh-process reopens of both straight and mixed working paths. Use the full --workbench inputs under --recesses for the CAM checks, including MINI-display-box.STEP and MINI-fsenzor-box.STEP. For the optional assistant workflow, include **--plugins** on POSIX systems with Node available as `node`. This adds the protocol checks, local Design and CAM handoffs with **--libraries**, and the Virtual Mill handoff with **--mill**. The ordinary checks exercise first use, package composition and the Code panel. Mac checks use mocked launch requests and inert clients. Account sign-in, foreground keyboard behavior, native dialogs and real client installation need separate observation.

Routine Mac and Linux development uses tools/quiet_check.py with the configured GUI Python. The wrapper runs a single check at a time in a temporary home and sets Qt to offscreen. Use launch.py --smoke for a disposable launch and --check for a dependency check. Interactive Finder launches and direct commands are outside its lock. Mac bundle diagnostics also use offscreen Qt. Only an explicit desktop session should open the GUI. Keep normal app sessions and recovery folders untouched.

For the registered stock comparison, set `PUBLIC_NIST` to an external folder containing [three NIST model originals](https://github.com/usnistgov/engineering-design-models/tree/dc4ed1c352bfa7fa0976c6abc6074a7a40aa1d5a/models/PTC/V20/web_demos/models/tool_motions). Use `spacer.prt.hh.sat.stp`, `stock.prt.hh.sat.stp` and `tool_motions.asm.19` together. The test reads the assembly as text to verify the common frame, then derives the nominal volumes from the STEP records independently of the solid kernel. It checks five libraries, stock X translations of 0, +1 and −1 mm, reversed roles and a fresh process reading the saved placements. At +1 mm the target lacks 6,018.840 mm³ of material. These models document a nominal design. There is no physical measurement. Omit `--nist` to skip both paired checks.

For the optional mixed-path checks, place the original [LinuxCNC bug424_long.ngc](https://github.com/LinuxCNC/linuxcnc/blob/86cdca76fa2a36274c432caa21952b23c267989a/tests/trajectory-planner/circular-arcs/nc_files/violation_checks/bug424_long.ngc) and [CNCjs g2-arc.gcode](https://github.com/cncjs/cncjs/blob/b2a1b800c4419cdd1e94367609ea2e68afd47fe1/examples/gcode/g2-arc.gcode) together in a separate external folder named by `PUBLIC_ARC_EXAMPLES`. Keep the original bytes. The tests check both SHA-256 values and never execute the programs. Omit the `--arc-examples` argument if the originals are unavailable. This leaves both arc checks outstanding.

Use existing public, nonconfidential data only. The acceptance pair is the manufacturer's goBILDA [48 × 144 mm plate](https://www.gobilda.com/1123-series-pattern-plate-1-x-5-hole-48-x-144mm/) and [48 × 48 mm plate](https://www.gobilda.com/1123-series-pattern-plate-1-x-1-hole-48-x-48mm/). For independent draft checks, supply an existing Create Mill catalog with two or more active public records. Keep those documents outside the source tree. The runner never downloads them.

~~~sh
"$QCAM_PYTHON" -IB tools/quiet_check.py scripts/loop.py --step "$PUBLIC_PLATE" --second "$PUBLIC_SMALL_PLATE" --catalog "$PUBLIC_CATALOG" --libraries "$LIBRARY_FOLDER" --nist "$PUBLIC_NIST" --rev "$REV_PLATE" --recesses "$PUBLIC_FLOORS" --fixtures "$PUBLIC_FIXTURES" --spindle "$HTNC_STEP" --bearing "$PUBLIC_BEARING" --spindle-archive "$PUBLIC_BEARING_ZIP" --wheel "$PUBLIC_WHEEL" --workbench "$PUBLIC_FRAME" --mill "$PUBLIC_MILL" --arc-examples "$PUBLIC_ARC_EXAMPLES"
~~~

PUBLIC_FRAME holds the unmodified [Prusa frame drawings](https://github.com/prusa3d/Original-Prusa-i3/tree/529e5ad6892ce3b25015b7cca7f0481b8335a76c/Frame) MK3v8b.dxf and MK3-front-plate.dxf. With --workbench, include the additional MINI-display-box, MINI-inspection-door, MINI-fsenzor-cover and COVERCHECK_TOP originals in PUBLIC_FLOORS with the .STEP suffix and the hashes in tests/public_regions.py. Omit --workbench to skip the drawing and geometry browser checks. The history and plate design checks use the two existing public plates and libraries. The setup review uses the existing fixture and spindle inputs.

HTNC_STEP is the unmodified spindle kit linked above. PUBLIC_BEARING is the original goBILDA 1613-0516-0008.STEP. PUBLIC_BEARING_ZIP is the [original bearing ZIP](https://www.gobilda.com/content/step_files/1613-0516-0008.zip). PUBLIC_WHEEL is the original [3624-0014-0096 wheel STEP](https://www.gobilda.com/content/step_files/3624-0014-0096.zip). Omit --wheel to skip the missing-label test. Omit --spindle-archive to skip ZIP checks. Omit --bearing to skip the curved bore comparison. The holder and spindle tests include the original jaw, drawer and community library. The runner does not generate fixtures.

For blind feature checks put the five unchanged public files below in PUBLIC_FLOORS using the displayed names. These are geometry inputs only. They do not establish production processes or the intended library. The tests check file hashes. Omit --recesses to skip these five models.

- [MAGNETIC_PLATFORM.STEP](https://raw.githubusercontent.com/prusa3d/Original-Prusa-CW1/a7493605c046df34e3d93fcdf99599c78ccd857c/PARTS/MAGNETIC_PLATFORM.step)
- [MINI-fsenzor-box.STEP](https://raw.githubusercontent.com/prusa3d/Original-Prusa-MINI/853bc30c4b10190f1d669ed6d0a567e333c28f21/STEP/PRINTED%20PARTS/MINI-fsenzor-box.stp)
- [COVERCHECK_BOTTOM.STEP](https://raw.githubusercontent.com/prusa3d/Original-Prusa-CW1/a7493605c046df34e3d93fcdf99599c78ccd857c/PRINTED%20PARTS/STEP/COVERCHECK_BOTTOM.step)
- [Ko-Base.STEP](https://raw.githubusercontent.com/slnubla/Ko-No.1/f1e5c6d2a4774f45b032937ecc0ba476012e9642/V1/Base.step)
- [Ko-Case.STEP](https://raw.githubusercontent.com/slnubla/Ko-No.1/f1e5c6d2a4774f45b032937ecc0ba476012e9642/V1/Case.step)

For the optional --fixtures checks, also supply --recesses. Put the unchanged files below in PUBLIC_FIXTURES under the displayed names. The pose is an independent numerical test. No shop setup or compatibility is implied.

- [Voltavox.step](https://raw.githubusercontent.com/sphawes/voltavox/3489ef75f1e1b72a7acf64d6484b85c19455734b/3d-prints/drawer.step) from the Voltavox drawer design by sphawes
- [straight-jaw.step](https://raw.githubusercontent.com/Rincewind76/carvera_vise/eaa1eb7091027477d0988c187ef02c75b535ef53/CAD/aluminium/11%20Straight%20jaw%20Al%2088x15x10%20%282x%29.step) from [Rincewind76's Carvera vise](https://github.com/Rincewind76/carvera_vise/tree/eaa1eb7091027477d0988c187ef02c75b535ef53)
- [Verkstaden5.tools](https://raw.githubusercontent.com/verkstaden5/verkstaden5-fusion360-tool-library/main/verkstaden5-fusion360-hobby-en.tools) from Verkstaden5. The simulation reader accepts this plain JSON version 35 format as well as the existing bounded single-member archive. Its branch can change. See tests/public_fixture_workflow.py for required SHA-256 digests.

The simulation gate runs all 15 plate and library combinations, desktop playback and an automatic launch. Omitting --libraries, --nist, --recesses, --fixtures and --rev skips simulation checks. Supply the original `3624-0014-0096.STEP` as `--wheel` to verify repeated component identities and section visibility after opening a saved wheel review in a new process. The runner verifies a fresh source extraction, application launch, input semantics, real-file review, failure paths, independent cold processes and explicit save reconciliation. It reads the supplied originals and checks their hashes again on exit. Use the quiet runner for background checks. Use --report with a new external JSON filename to record timings. An optional --draft-views path stores screenshots **and the full first reviewed model embedded in a receipt** in a new external directory. Use only shareable inputs. The input restart check stops four separate processes at the input and journal write boundaries. macOS and Windows add a fifth exit immediately after installing a new journal. Only macOS has been exercised for this extra check. Run native keyboard tests sequentially. Verify native file pickers separately. Older unit fixtures in tests are isolated from the application and this gate. Historical test counts are separate.

For the assembly check, place the unchanged manufacturer STEP files for goBILDA [1613-0516-0008](https://www.gobilda.com/8mm-id-thrust-ball-bearing-15-5mm-od-5mm-thickness/), [1614-0016-0008](https://www.gobilda.com/dual-bearing-pillow-block-8mm-bore/) and [3624-0014-0096](https://www.gobilda.com/96mm-omni-wheel-14mm-bore-50a-durometer/) in a separate folder. Use the original SKU.STEP filenames. The test checks each input hash and writes screenshots and model-bearing reviews to a fresh external directory.

~~~sh
QT_QPA_PLATFORM=cocoa "$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_assemblies.py "$PUBLIC_ASSEMBLIES" "$NEW_RESULTS"
for review in "$NEW_RESULTS"/*/*.qbrief; do ./Launch\ QCAM.command --smoke "$review" || exit 1; done
~~~

The [source allowlist](ALLOWLIST.txt) and [packaging notes](REDISTRIBUTION.md) govern source packaging. See the [goal](GOAL.md) and [requirements](docs/requirements.md). All ten combinations of optional labels remain E0. Static inspection establishes no controller compatibility or physical clearance.
