# QCAM workspace template

Start the brief with a real action an engineer needs to complete. Choose the nearest existing screen, keep the same input and camera for comparison, and name a result observable in the file or on screen.

## Choose the work surface

| Layout | Where it belongs | Persistent landmarks |
| --- | --- | --- |
| Plate | QCAM Create, including manual sketches, the design stock study, assembly interfaces and chat. The native reviewer also uses Plate for Design, CAM and Inventory. | Paper surface, blue selection, named part or project, units and revision. Put fields and evidence in the inspector. |
| Machine | Machine and fixture context in the separate native Mill. | Graphite header, assembly, selected component in amber, machine reference and a return action. |
| Material | Path playback and final stock checks in the native Mill. | Teal header, event or program identity, local legend and a stable route back to the selected event. |

These layouts describe the task. Switching from a sketch to its nominal stock view stays in Plate. The native Mill owns program playback. Keep nominal geometry, cutter eligibility, simulated removal and physical verification distinct in the interface.

## Reuse before adding

- Use the shared button, icon and text helpers in `studio/controls.py`. Retain BLUE for selection and primary actions, INK for labels, MUTED for supporting facts and BORDER for dividers. Pair colour with text, state or shape. A disabled action must have a visible way to learn the prerequisite.
- For a design comparison, keep A and B in the same model frame, preserve the shared camera and leave the dimensional edit path in the inspector. A section view names its plane, scale, units and source, works with keyboard input and has numeric evidence available when a slice cannot be drawn. Derive measured information from the verified model. For a shared section, match the pixel scale after layout, give the plane a visible name and reset the measurement on a change of basis. Label line lengths in mm, areas in mm² and volumes in mm³. Keep unchecked geometry distinct from zero.
- Start from `studio/window.py` for workspace changes, `studio/design_page.py` for manual history and `studio/stock_panel.py` for playback. Preserve the active document, selection and camera across inspections. A temporary message from a previous workspace must never move a new viewport.
- Keep identity and file actions in the header. Give the model the largest continuous area. Group related numeric fields at the top of a scrollable inspector. Leave the primary action reachable at compact width. Avoid a second control that does the same job.
- Give each action a short verb, an accessible name, keyboard focus, an enabled condition and a visible result. A compact icon needs a tooltip. Register the same live action in Commands only when usable. Test command results after changing workspaces and invalidating the selection.
- Show units at entry and at the result. Keep previous verified geometry until a replacement passes. A missing value is unknown. A cancelled check cannot publish a late result. Offer a way back from a failed edit or stopped renderer.
- Name an affected feature before its history number. Distinguish a proposed dimension from a check of a rebuilt STEP. Show the change in A and B together. A draft shortcut must explain the resulting dimensions and leave final application to the engineer.
- A comparison export names its side, identifies the exact bytes, and checks them again before writing. A difference overlay cannot stand in for a part.
- User text stays plain. No provider is chosen on behalf of the user. An external request requires an explicit Send with the selected recipient and scope visible.

## Copy into a change note

| Prompt | Record before coding |
| --- | --- |
| Task and starting state | Name the designer, desired outcome, existing document, operation and camera. |
| Layout and control | Identify the surface, closest existing widget, live action, shortcut, focus destination and return path. |
| Evidence | Identify the file or revision that supplies each number, its units, and what a zero or an unknown means. |
| Interruptions | List empty, loading, invalid, cancelled, stale and recovered states. Identify what remains unchanged. |
| Compact and wide | Describe what moves, scrolls or becomes an icon at 1024 × 680 and 1440 × 900. |
| Decision | Explain the choice, one plausible alternative and the tradeoff. Append the final decision to [the log](Design-decisions.md). |
| Verification | Record the matched inputs, assertions, screenshots, keyboard or pointer path, and any unverified platform or device. |

## Review before handoff

Run the closest tests from [the manual](Manual.md) with isolated profiles, one Qt process at a time. Check keyboard entry, pointer use, resize, hidden and disabled actions, reopening and cancellation. Include intermediate widths when a control changes layout. Retain real captures privately. Identify offscreen input, foreground interaction, provider use, simulator results and machine evidence separately.

### Recorded controls

Keep the model and the timeline together. Offer one numbered press selector, previous and next actions, and a source time. Let long control names wrap on small screens. Use a native picker with visible keyboard focus. Bind each stop to a mouse-down image in the selected edit. If the press has no visible image, reject that edit during verification. Include tests at both ends of the list, at a clip change, during keyboard and touch navigation, and on invalid links. A bad link must pause with an explanation. Check separate chapter stops on a held image. Never transfer recorded keystroke text into the player index.
