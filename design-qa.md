# Mac canvas review

## 0.16 Home and cutter

The [Home capture](docs/start.png) shows the compact window. The selected design was the third concept, a three-flute end mill viewed from the tip. The [transparent mark](desktop/cutter.svg) sits directly on the toolbar and Home sidebar. Keep its center and the space between flutes open. The [launcher icon](desktop/icon.svg) adds a light field for contrast on dark desktops. Both SVGs use the same blade geometry. New and Open share the same light sidebar treatment.

An instrumented Mac export captured Home and the slotted plate at 1024 × 680 and 1487 × 1058. The compact part view retained its selector, anchored dimensions and scale bar. The mockup placed two windows side by side for comparison. QCAM uses a single window and a Home button with Resume. The local comparison files are in `build/0.16/Design`. The final adjustment shortened the Resume label for long filenames. Startup tests exercise a missing file, canceling New and returning to the previous sample. The package test with the local reader creates a 123 mm slotted plate, rejects overwriting it and reopens the same STEP through Recent.

The Mac bundle icon and embedded Windows icons were inspected at 32 and 128 pixels. This verifies the resources only. Native Windows display and interaction still need testing.

## 0.15 suite review

The original visual check below covered only the landing canvas. The [suite walkthrough](docs/suite.md) now exercises the project sidebar, two projections, feature coverage, library changes, setup, replay and part report. The first Mac capture exposed an anchor that followed the old viewport after opening the sidebar. Reprojecting on viewport size changes corrected the leader. The compact playback strip now shortens to keep its controls within the reduced canvas. The original selection card and optional inspector remain available. Mac captures were made from an instrumented copy with the same scene code. Native Windows rendering and independent usability trials remain open.

## Original 0.12 canvas review

## Evidence

The local comparison set is in `build/0.12/qa`. The selected first concept is `concept.png`. The running app capture is [docs/alpha.png](docs/alpha.png). Both measure 1487 × 1058 pixels. These are app window pixels, with no CSS viewport. The app uses a 1440 × 900 Godot canvas with expanded aspect. Both images use the same light appearance, left slot selected, no inspector and no modal. The comparison normalizes both to 790 × 562. The detailed comparison uses identical 670 × 300 crops from x 30, y 230 at native capture resolution.

## Findings and iteration history

- **P1 resolved.** The initial working prototype divided attention between two toolbars, permanent measurements and the model. The new capture has one integrated title row, a live anchor and a four-control dock. The list and advanced actions remain behind the sidebar.
- **P2 resolved.** In `before.png`, the part sat low and lost its ground shadow after the screen-space finish was added. The camera offset, lighting pass order and scale threshold changed. In `after.png` the plate is centered vertically with a visible contact shadow and a calibrated 20 mm bar. The source is on the left in both comparisons.
- **P2 resolved.** The compact layout test exposed a warning measuring 1857 logical pixels high before the text had a width. Giving it a width before wrapping and resizing the popover on content changes fixed the overflow. See `warning.png` and `compact.png` at 1024 × 680. The side-bore message remains textual.
- **Verified.** In `selection.png` both sides show Slot 1, 32 × 8 mm, depth 7 mm, the C shortcut and a leader terminating inside the left slot. See `other.png`, `compare.png` and `inspector.png` for the opposite slot, tool comparison and optional details. Automated tests check placement and return to selection across three sizes.

## Limits and polish

The reference is a concept. The running app retains the actual part geometry and a camera-dependent material. Slot outline, icon weights, edge highlights and shadow falloff differ slightly. The app capture contains the Godot surface. macOS draws its window controls separately. The capture does not verify VoiceOver, physical trackpad feel, Windows rendering, Fusion host behavior or a machine setup. A follow-up can refine fine-edge antialiasing and test more display scales.
