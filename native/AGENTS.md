# QCAM native development

- Read GOAL.md, docs/requirements.md, README.md, the two requirements files and the current Git status first. Keep a single native desktop and reuse the existing reader, review format and store.
- Use the configured GUI Python and isolated reader. The desktop is Qt 6. No game engine, vendor application, web service or machine is needed. Prioritize automatic model-to-simulation behavior in GOAL.md. The first user action after library setup is opening a model. Manual feature or tool choice must never be a prerequisite. Keep reusable simulation code independent of Qt. Keep the optional MCP tools read-only. They can consume user-approved simulation summaries or compare two supplied summaries. No account data, model files or equipment commands belong in those tools.
- Never send instructions to equipment. Separate observed model facts, user labels, reference material and unknowns. All ten listed combinations are unverified. A restored label is evidence only of document persistence.
- Use public nonconfidential source files with recorded hashes. Do not create example models or use customer files. Check visible outcomes with the inspector open and closed, keyboard and pointer, at compact and wide sizes. Exercise rejection, cancellation, competing writes, recovery and cold reopen as applicable.
- Review the runtime diff before refreshing resources.json with the GUI Python and -IB tools/seal.py. Review every new source path before adding it to ALLOWLIST.txt. Use --plugins on POSIX with Node available to check the optional plugin transport, and test the generated bundles separately. Keep the Git index, allowlist and source ZIP inventory identical.
- Run the full `"$QCAM_PYTHON" -IB tools/quiet_check.py scripts/loop.py` command in README.md with both Python paths set, the public STEP pair and catalog. Include --libraries and --mill for the workspace checks. Review runtime changes and refresh the seal before native tests. Verify native dialogs independently only during a planned desktop check. Keep performance measurements specific to the machine and test set.
- Never commit user data, CAD files, inventory exports, drafts, credentials, personal paths, screenshots, environments or binaries. Keep the private recovery profile separate for each candidate. Exercise active edits, same-name drafts, independent pin revisions and interrupted writes in temporary directories. Check the staged diff and identity metadata before any transfer. Public release requires a separate decision.

## QCAM interface changes

Before changing a screen, read [DESIGN.md](DESIGN.md) and fill the relevant lines of the [screen brief](Design/Screen-template.md) in the task notes. Use Machine for equipment context, Plate for model work and automatic CAM, and Material for path and pass review. Keep QCAM’s navigation, controls, shortcuts and state meanings consistent across layouts.

Reuse shared native widgets and design roles. Register the actual controls for command search. Check 1024 × 680 and 1440 × 900, keyboard and pointer, hidden and disabled actions, and unchanged work after a view change. Keep matched public-input captures private. Report design choices, alternatives and any unverified states. Distinguish offscreen checks from foreground use.

## Inspection and temporary stock

Use the same feature, library and program position across views. A table filter changes which rows are visible. Show feature navigates to the exact occurrence. Keep full names accessible when space is tight. In Design, compare the selected face before and after the magnified view settles and check picking with a measurement pinned. In CAM, keep Full, Partial, Unresolved and Unsupported distinct. Check row numbers against the assigned record, including after a library change. In Mill, label entered dimensions as temporary and check repeated visits to the same line. Check a cancelled preview and a separate process reopening the saved path without those dimensions.

## Follow an opening and review a mixed path

In Design and CAM, offer **Show in CAM** and **Show in Design** only when a supported opening can be tied to the same model, review and study. A matching screen number, center or width alone cannot identify a hole. Verify the selected faces, axis and interval again at activation. Check an old command after a model change or library switch. Preserve ordinary resume, measurements and sections. Compare a cancelled library set against an unchanged current opening. Check an accepted switch against a fresh study of the reviewed bytes.

In Mill, preserve previous interpretations and draft keys. Treat a standalone M30 only as a program boundary in the additional Absolute · XY · M30 profile. Keep consent for interpolated temporary stock separate from the profile choice. Verify the whole assessed interval, direction, estimated change and replay at the same event in both time directions. Retain refusal for unknown or incomplete motion. Include the original mixed-path checks with `--mill` and `--arc-examples` when available. Keep the review and receipt free of temporary setup data.

## Stepped openings and selected feeds

Keep the evidence for a whole opening separate from the result for one wall. In Design, check both hole modes with a temporary datum and return to the same row after inspecting the profile. Test opposite entry directions, a shared mouth plane and a stale model. In CAM, show the scope beside each linked result and in library comparisons. A Full result for one cylinder leaves compound coverage unassessed. Use exact source, geometry and wall ownership.

In Virtual Mill, **This feed** follows the exact working event. Check a repeated visit, a deeper cut, a feed with zero changes and a non-feed row. Pinning during this view preserves the event. Show totals and exact pin lookup when the display limit hides marks. Confirm that a rejected preview keeps the active result and that a new surface starts without the overlay. Measure event drawing independently of stock calculation. Include the original cases with `--rev`, `--recesses`, `--libraries`, `--mill` and `--arc-examples`.

## Plane spacing, pocket differences and assumed rapid paths

In Design, **Measure planes** needs two different planar faces from the same current STEP solid. Distinguish supporting planes from bounded faces, and outward normals from plane angles. Verify face IDs, nonparallel and coincident examples and a changed selection while Commands is open. Keep the original section, camera, active study and saved center measurements unchanged.

In CAM, compare the same pocket under both libraries. Separate the entire footprint below the modeled depth from the corner portions of modeled layers. Show signed B minus A values in mm³ only where both sides have evidence. Check cancellation, sorting, filtering, ties, reverse comparisons and opposing component changes. Keep the original coverage and assignments.

In Virtual Mill, **Compare rapid** requires a paused rapid and the preceding temporary surface of that exact Working revision. Keep the assumed straight segment, nominal flat disk, sample limits and unknown actual motion visible. Check a move whose minimum is between endpoints, a repeated visit, a boundary sample and a large region. The preview must leave the stock and review unchanged. Test stale commands after returning to the same event. Include the original inputs with `--rev`, `--recesses`, `--workbench`, `--libraries`, `--mill` and `--arc-examples`.

## Opening offsets, cutter options and reviewing rapids

Keep **Opening offsets** within the Design plane inspector. Measure a verified entry along the selected plane’s outward normal. Separate the sign, absolute distance and near-plane threshold. A pilot and its wider entry can share a face. Never choose between two entries by a shared face alone. Changing the opening filter or toggling between the two modes must preserve both readings. Invalidate both modes together on replacement.

For a Partial rectangular pocket show distinct modeled reach and corner radius combinations in the existing cutter inspector. Use the original row IDs, counts and tie information. Verify containment witnesses and reversible filtering under both comparison libraries. Never turn a browsed row into an assignment.

In Working Stock or Depth, **Review rapids** compares the original event sequence to the height history before each rapid. Keep counts by event and sampled center distinct. Keep the assumption of a straight segment visible. Test cancellation, stale results, repeated visits, an inert origin line, Back and restart. A blocked scan leaves individual comparison available when eligible. Do not persist temporary stock, lists or pins.

## Paired entry measurements, pocket dimensions and sample spacing

Keep the first datum independent of the second in Opening offsets. Start with a single signed projection. Accept an optional perpendicular plane only after an explicit pick and a live check of the existing plane classification. Test reversed order, a near-perpendicular rejection, replacement, mode changes, a filtered shared face and the near-plane residual on each axis. Never infer an origin or assign a work offset.

For each modeled rectangular pocket record show the measured target, gaps in depth and radius and the change in remaining volume from the automatic preview on that same side. Preserve ties and original row numbers. Test both directions of the depth and corner tradeoff. Keep the current study, holder evidence and assignment unchanged.

In Working Stock or Depth, compare a completed rapid list with one explicit alternate sample spacing. Match events by exact line, visit, leg and index. Keep the two sets of sample centers separate. Show actual grid dimensions and steps. A comparison cannot replace current stock. Verify delayed replies after cancellation or a change away and back, insufficient coverage, refusal, jump and return, and cold reopen. Keep both grids and all comparisons out of save files.

## Slot coordinates, cutter groups and path metrics

Keep Slots inside the Hole table. Compare model coordinates with a verified slot or bore entry, including the height difference. Preserve each mode’s query, datum and selected occurrence. Follow a slot into CAM only after verifying the same source, geometry, opening, study and library. Check through and blind slots, an unmatched slot, paused state, model replacement and an old request after a library switch.

In CAM, group occurrences by the exact library record used for the current result. Keep Full and Partial preview counts distinct. Show the original record and holder evidence. Give Unresolved and Unsupported separate groups. Preserve the earlier filters and require an explicit Show feature to change position. Check ties, duplicate names, a stale study and a missing holder.

On Original or Working path, offer Path metrics only for the current paused review. Keep known rapid chords, measured feed distance and the programmed feed equivalent separate. Show coverage and missing terms. Preserve repeated visits, the current physical line, local display and temporary stock. Check a blocked prefix, a carried event on a comment, unsupported arcs, mixed units, a stale command and restart. These values cannot establish actual travel or cycle time.

## Slot edits, offset sweeps and tapered stock

In Plate, select a through slot by its measured walls and show the proposed overall length with a dashed outline. A blank, invalid or unverified value cannot rebuild the last good entry. Preserve the original, undo and redo on refusal. Use the slot midpoint, directions, width and depth to follow the exact opening after reimport. Recheck the entire solid and all other openings. Preserve STEP copy separately from the full project history, including retained redo steps.

In CAM, exhaust width matches before evaluating a narrower flat cutter for a through slot. Test measured half-width on either side of a nominal tie. Keep the selected library record visible. In section, plan, stock and the machine reference, the widening envelope has no unique cutter center. Test both sides of the transition, the end and reverse seek. Keep the previous archive counts reproducible while showing live coverage from the current engine.

In Virtual Mill, keep the source, project, profile and study identity together. Distinguish programmed endpoints from controller blending, the ideal cone from the nominal diameter envelope and sampled feeds from omitted rapids. Check a changed companion, duplicate feed, refinement, legacy mode, cancelled open, refused replay and cold return with the original folder unavailable. Keep **Path review** searchable at compact widths. Never claim that sampled agreement establishes physical motion or clearance.

## Reopen Plate, inspect a complete counterbore and read relief bounds

For **Save plate project**, preserve the original, the verified cursor and all redo entries. Version 3 carries retained slot edits. A timeline of only side and bore changes retains version 2. Verify every step against the same original and library before replacing an open review. Try a changed source, changed library, cancelled verification, a conflicting destination and a cold reopen. Distinguish saving the timeline from issuing a separate STEP copy.

In a paused CAM study **Show in Design** follows an exact through or blind slot into the Hole table. Keep the selected occurrence visible and permit a return without changing the earlier Design selection. Test identical widths on different walls, a missing cutter, stale commands, a switched library and cancel with the inspector hidden.

Separate verified two-stage counterbores from the existing local segments, totals and assignments. Check the annular shoulder, measured interval and cumulative flute reach from the wide opening. Compare both stage records, ties and the complete nominal volume separately for each library. Preserve the unassessed state where the geometry is ineligible.

On the paired Flower mold in Working Depth, offer **Depth range** on demand. Keep the event, marker and feed-only scope visible. Quantify the interval width separately from removed depth. Verify outward rounding, return to the prior camera, ignored late replies, cancellation, transactional refinement and reopening without the overlay. Keep range results independent of physical machine claims.

## Find through slots, compare STEP solids and inspect a ballnose relief

In Design, include through slots in the summary of the current STEP. Bind the count, width and **Through slots** command to one reviewed body. A late worker, hidden inspector, closed modal or earlier command cannot act on another body. Prove navigation from the summary into the filtered table without a cutter library. Connect a library and check that the exact choice opens in CAM with the saved pin and draft intact.

Use the shared STEP comparison reader and viewer for **Compare edits** and **Compare stock…**. Compare only verified revisions or snapshot bytes. Check both directional differences and the common volume. Verify region IDs in the local face numbering of each model. Keep measurements separate from display triangles, net volume, coverage and inferred blanks. Show unresolved contact or a failed reader explicitly. Keep the accepted owner unchanged across camera changes, cancellation and close. Test each command and refusal in its actual workspace.

For Stock, move only the selected STEP by explicit XYZ translation in the part axes. Test the exported coordinates, a partial intersection, reversed operands with the opposite shift, a clear gap and close contact. Keep shortfall visible even if the other model is larger. Registration, suitability and physical stock all remain unverified.

In Virtual Mill, use the same **Depth range** and refinement controls on the original paired Bear relief. At both eligible spacings check the source and event, numerical interval, fixed 1 mm color ceiling, uncapped pin, omitted rapids and a feed with no change. Guard active and pending commands against event and context changes. Check the finer center-only grid after leaving the range, cancellation, camera return and reopening without the overlay. Use the unchanged Flower checks to protect flat-tool behavior.

## Review a proposed slot, restore stock placement and play by feed

In CAM, let an explicitly authorized local Link propose one longer overall through-slot length. Bind a proposal to the exact link, document, study, occurrence, faces, library, stock and loaded source. Recheck them on review. End the link before the editable Plate preview. Dismiss and Escape discard only the pending proposal. Keep geometry validation, local Apply, comparison, explicit Save As and version 3 replay behind the existing controls. Prove that no terminal request edits or saves a document. Keep the summary plugins independent and read-only.

In Compare stock, allow a new local .qstock file for a completed result. Pin both ordered STEP and geometry identities, the exported model frame and exact X, Y and Z values in mm. Store no paths, source bytes, regions or measured material. Require a separate Stock STEP choice and verify both sources and the input record around fresh measurement. Confirm the selected inputs, compare quantities, preserve the previous result on refusal and exercise changes during measurement, cancellation and competing writes.

On local Mill paths, start in Events/s. Offer Feed pace by explicit action. Show completed modeled feed time, measurement coverage and omitted timing with the current source event. Handle repeated visits, stationary feeds, blockers, unsupported terms, stops sharing one time and lateness. Keep original speed and source independent of review speed. Preserve the event, stock, camera and source on a failed calculation. Drop the timing anchor on pause or navigation. Keep Published record independent. Never present the clock as cycle time or machine motion.

Exercise the real buttons and Commands, stale activation and keyboard navigation in both layouts, alongside the earlier checks. Preserve Original, Working, stored reviews, projects and automatic model analysis. See the private N51 briefs for the pinned originals and matched states.

## Registered part and blank

Use the pinned NIST spacer, stock and assembly with `--nist` and `--libraries`. Verify the shared frame using the assembly and compare the volumes against the independent dimensions. Check both translation directions, role reversal, missing registration and a fresh remeasurement. Keep the target and the uncut stock distinct. The five cutter studies assess features on the target and cannot certify blank coverage, fixture clearance or machining.

## Keep the desktop quiet

- Reuse one active development checkout with local branches and explicit source checkpoints. Keep candidate proof in the private handoff. Preserve earlier installations, drafts and unrelated changes. Never clone a new tree or install an application just to see a change.
- On the Neo use the trusted UI interpreter with -IB tools/quiet_check.py followed by tests/<script>.py, scripts/loop.py or launch.py --smoke. This runs offscreen, isolates temporary state and permits one wrapped check per user. Use captures of the app widget for visual review. Agent tasks never open GUI windows. Never run a second check against the same desktop while another is active.
- For an explicit launcher promotion, check the installed entry point once with a bounded public input and verify a normal launch. Reuse the current window. Do not launch every fallback or use open -n. Never close user sessions, authorize prompts or discard drafts for cleanup. Verify ownership before closing a disposable process. Keep foreground keyboard and native-dialog evidence separate from offscreen checks.
