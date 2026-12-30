# QCAM interface design

QCAM is one native desktop. Keep the model or the evidence being examined at the center. A user who learns how to navigate, search, change the view and return in one workspace can use the same gestures in the other two.

**Start with a task.** Copy [the screen brief](Design/Screen-template.md) into the task notes. Fill the relevant lines before coding. Pick the closest existing screen and name the one thing the user should be able to do faster. Keep the reference state, input, selection and viewport size fixed for comparison.

## Choose the layout by what the user is inspecting

| Layout | Use it for | Keep visible | Closest native examples |
| --- | --- | --- | --- |
| 1 · Machine | Virtual Mill assembly, machine references, fixtures and program context | Graphite Mill header, source or model name, active component, units, and a way back. Use amber to identify the selected component on the dark stage. Light reference sheets stay light. | `review_window.py`, `mill_rigs.py`, `mill_machines.py` |
| 2 · Plate | Design, Sketch, plate edits, automatic CAM on opening an eligible STEP with a connected library, Reviews and Inventory | Paper surface, blue selection, workspace rail, existing part or list and contextual inspector. Keep the automatic result accessible without requiring a tool choice. | `navigation.py`, `plate_panel.py`, `stock_view.py` |
| 3 · Material | Mill path, stock removal and pass comparison | Teal Mill header and local legend. Keep event identity and timeline in playback. Use record rows and group navigation in pass comparison. Preserve source position during view changes. | `mill_player.py`, `review_window.py` |

A layout belongs to a task. Opening a stock preview inside Design stays in Plate. Opening Path review inside Mill uses Material. Returning to the assembly restores Machine. A color never establishes that material was removed, a move is safe, or a machine is supported.

## Build the screen

1. **Context first.** Reuse the existing shell, QCAM mark, workspace switcher, document title and Commands entry. Keep each control in its established location. Reserve the left for navigation or selection, the center for the work, the inspector for the selection and the lower edge for progress or playback when applicable. Omit regions without a job.
2. **Use shared components.** Module names below are relative to `qcam_native/`. Use `setup_widgets.action`, `box`, `label`, `rule` and `studio.decorate`. Give icon-only actions a meaningful accessible name, tooltip and focus indicator. A momentary action uses a verb. A persistent mode has a checked state. Show one clear next step without competing primary buttons.
3. **Fit existing content.** Use the 6 px layout gap, 30 px control content height and 5 px radius from `design.py` for standard rows. Preserve established compact toolbars. Use the shared stylesheet for 13 px body, 12 px secondary text, 15 px headings and 21 px large values. Keep units with numbers. Use full names in accessible labels when shortening visible text.
4. **Give color a job.** Use `MACHINE`, `PLATE` or `MATERIAL` and the named roles in `design.py` for shared chrome. Use `layout.style(...)` only with trusted, widget-scoped rules. Keep the stock, axis, clearance and toolpath legends with their renderers. Pair selection with shape, position, text or a check. Keep the selected workspace background steady on hover. Preserve a separate keyboard focus indicator. Pair warnings with the reason and the next safe action.
5. **Register the actual control.** Use explicit button references in `navigation.available` or `ReviewWindow.actions_here`. Filter out hidden, disabled and other-page controls. Reuse the same handler from the button, shortcut and command result. Never infer identity by matching display text or punctuation. Test the visible name and the likely search term. Escape dismisses the current transient action first.
6. **Protect the view.** Use `camera_controls.camera_strip` for a projection row or `presets` for overlay buttons. The shared order is **Iso · XY · XZ · YZ** on **1–4** with the viewport focused. Keep modifiers available to the shell and numbers available to editors. Keep a renderer’s native axes, extra views and plane restrictions. On angle-based views use `sync_projection` after a preset, drag or restore. Between presets none is checked. Fit is momentary. Describe what Home fits in the tooltip. The selected geometry, joint position, program bytes, event and dirty state survive camera changes.

## Verify real states

- Check **1024 × 680** and **1440 × 900** with the same pinned public input. Include the nearest relevant layout transition. Below 1150 the main rail uses icons. Plate sidebars narrow below 1100. Assembly narrows below 1160. Mill shortens Path review below 1080 and hides command and close captions below 1190. These widths refer to the owning widget. Read the constants in `design.py` when changing them.
- Follow the task with a pointer, then the keyboard. Check focus entry, a command result, activation, Escape, return and resize. Try the inspector open and closed where present. Check that focused controls are reachable, names survive compaction, labels and values fit, and the viewport remains usable.
- Check empty, loaded, selected, unavailable and failed states that can occur. Include cancellation, recovery or reopening if the change touches persistent state. Keep the last valid work visible after a rejected input. Identify observed geometry, user labels, references and unknowns separately. Keep all Mill actions virtual.
- Use the quiet runner in [AGENTS.md](AGENTS.md) and the public inputs in [README.md](README.md). Start with `tests/public_workspace_design.py` for cross-layout checks, `tests/public_machine_controls.py` for Machine, `tests/public_studio.py` for the main shell and the nearest feature test. Keep captures in the private handoff outside source. Record offscreen results separately from foreground keyboard, native dialogs and real-world evidence.
- If the same control would be rebuilt in another workspace, extend its shared helper first. Explain any intentional exception and its alternative in the handoff. Keep the guide, brief and tests in sync with changes to a shared rule.

## Repeat the checks

Work from the current candidate's source root. Confirm the branch or archive identity and review any runtime diff before refreshing its seal. The trusted UI and reader interpreters are configured as `QCAM_PYTHON` and `QCAM_READER_PYTHON`. Use the public 48 × 48 mm goBILDA `1123-0048-0048.STEP`, the folder containing `Copenhagen.tools`, and the pinned Mill inputs. Choose a new folder outside source for `PRIVATE_VIEWS`. Each test creates its own subdirectory.

```sh
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_studio.py "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER" --views "$PRIVATE_VIEWS/shell"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_machine_controls.py "$PUBLIC_MILL" --views "$PRIVATE_VIEWS/machine"
"$QCAM_PYTHON" -IB tools/quiet_check.py tests/public_workspace_design.py "$PUBLIC_SMALL_PLATE" "$LIBRARY_FOLDER" "$PUBLIC_MILL" --views "$PRIVATE_VIEWS/layouts"
```

Run these serially. The full loop in README needs both `--libraries` and `--mill` for cross-layout coverage. A matching screenshot alone cannot prove that a command works.

## Worked example · Machine diagram

**Task.** With a referenced machine and a displaced rotary joint, inspect the top projection and fit it without losing the joint position.

**Change.** Reuse the light reference toolbar under the Machine header. Give the four presets one checked state derived from the rendered angles. Register the existing buttons and Fit as Machine camera commands. On an unavailable reference remove the row and its commands. Leave Assembly actions scoped to Assembly.

**Evidence.** Select XY from Commands, zoom, Fit, orbit between presets and switch references. Check the indicated view, joint value, hidden commands and saved orientation when returning. A persistent last-click highlight was considered. It would continue to show XY after an arbitrary orbit, so the diagram reports the actual projection.
