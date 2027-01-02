# Create · design chat

## Task
- Layout and user — Plate. A mechanical designer can open an empty workspace, request a part, orbit it and revise one dimension through a different chat provider.
- Closest screens — Create Plate inspection and the offline Create model viewer. The right-hand inspector is a live conversation. Select Dimensions for the current values. Keep the viewport in place.
- Reference — The geometry contracts for P08, F07 and A17 are public examples. Tests use their declared dimensions and isolated output. The live recording uses original production requests, separate from QCAM's independent public-input engineering ledger.
- Camera and checks — Start in Iso. Preserve the view on a dimension change. Use Top to compare circular openings and Front or Right for the wall of a bracket.

## Controls
- Keep the title, revision, mm, geometry and export status in view. Use compact top-level actions and a work surface with a measured grid. Keep chat close to the model with a fixed composer and scrollable history.
- Use native controls, visible focus and the Create Plate accent. Built-in chat interprets a constrained vocabulary. Codex and Grok Build are explicit, optional external recipients. Display the selected provider and data scope before submission. Use plain text for every reply.
- Choose an agent, then use Sign in only if needed. Finish in the browser or cancel in Create. Both paths preserve the draft. Only Send shares a request.
- Send with Return. Shift+Return inserts a line. Escape cancels a pending request. Keep previous revisions selectable. Keyboard orbit and named views share the same camera. Changes to chat provider never resubmit work.
- Preserve the model if input is ambiguous, rendering is slow or service is unavailable. Allow another request after an error. Do not read credentials, private CAD or machine documents. Never infer real-world fit or issue movement.

## Checking a change offline

Start each example from the part named in its row. A web is the strip of material on a straight line between facing hole edges. Hole spacing is measured between centers and can cross another opening.

| Start with | Enter | Check |
| --- | --- | --- |
| **Build P08** | Set the X inset to 18 mm, what is the web between the mounting holes along X? | The X web is 85.5 mm. The shortest web, along Y, is 37.5 mm. Choose **Show on model** to see the X dimension. |
| **Build P08** | Set the slot length to 66 mm, what is the minimum wall from the slot to a mounting hole in inches? | From the rounded end to the nearest hole the wall is 23.284073 mm (0.916696 in). Asking about the outline gives a different dimension. |
| **Build P08** | Set the slot length to 110 mm, what is the web between the mounting holes along Y? | The proposed slot cuts through the line. The part stays at the previous revision. Ask for spacing instead if you want the 42 mm center distance. |
| **Make a flange Ø120 mm, 8 mm thick, with a Ø48 mm bore and 8 holes Ø6 mm on a Ø94 mm bolt circle.** | Use 12 holes, what is the minimum web between adjacent bolt holes? | The new web is 18.32899 mm. Try the same change with 3 holes. The center bore interrupts that web. |

For a pin, name the opening and give the diameter with units. **Would a 4 mm pin fit the mounting hole?** checks the nominal 4.5 mm hole on P08. The result is 0.25 mm radial clearance and 0.5 mm diametral clearance. Real fit depends on the actual sizes and tolerances.

Each request can combine one supported edit and one check. If the question cannot be resolved on the proposed part, neither action is applied. An opening tangent to the measurement line also interrupts the web. The answer describes nominal geometry at the displayed precision. **Show on model** is available for supported linear dimensions.

## Returned inspection sheets

**Review → Read filled ZIP** checks the returned files against the active revision, the **From** comparison and any attached pin check. A verified sheet belongs to the exact model. If the comparison or pin changes, Review keeps the diameter readings and identifies the package that matched when loaded. Check a new return against the changed package before relying on the comparison. A CSV or separately saved worksheet report carries no package match. These files do not authenticate a sender or demonstrate physical fit.

## Evidence
- Main changes live in studio. Standard library workers use the same engine modules as the packaged tools. The optional Qt host displays model, dimensions, status and messages. Keep GUI dependencies out of the model generator.
- Test 1024 × 680, 1440 × 900 and recording size with the right panel open and hidden. Cover keyboard requests, invalid changes, unavailable clients, cancellation, valid replacement, camera input and response handling. Use real offscreen Qt captures, distinguish live provider tests from local fixtures. Leave foreground keyboard and account-dependent limits explicit.
- The recording follows actual actions in the executable. Never recreate the conversation in a video overlay.
