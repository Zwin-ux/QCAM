# QCAM · working goal

**Current milestone** · An engineer can start from Home, create or open a solid, review one STEP part, measure it, screen its features with two libraries, plan a supported operation and hand another engineer a reproducible local review.

[Start a job](docs/start.md) · [Suite plan and research](docs/suite.md) · [Holder tests](docs/beta.md) · [Product requirements](docs/requirements.md) · [Public release gates](docs/release.md)

## Next observable outcome

Watch one Fusion programmer try the exercise without coaching. Start with their last real setup interruption. Time the complete handoff and count requests for help. Ask them to measure spacing, identify unmatched features, change a library and explain the supported slot replay. Then show the separate clamp exercise. Can they identify the contacting components, why the outcome changed, and what remains unchecked in under a minute? Can they repeat the comparison on a different input? Record help, errors and whether they volunteer a second case. A recorded walkthrough cannot answer these questions.

If nobody is available, run the Windows package on a clean Windows x64 machine, then try a fresh Mac with no existing reader. Check launch policy, offline example, reader installation, imported input, invalid input recovery and removal. Keep native failures and usability findings separate. Do not add more planning features while these questions are open.

## Evidence · 0.16.3 · 24 December 2026 Pacific

| Gate | Observation | Still open |
| --- | --- | --- |
| Start | Home, logo, Resume, New, explicit examples and recent files. Both extracted packs created a 123 mm slotted STEP, refused overwrite and reopened it on Mac. | Native save dialog, clean installations and first use |
| Suite | Active feature retained through drawing, whole-part sizing, slot setup, seven checked moves and HTML handoff. Two slot centers measured 74 mm apart. | Unaided use, larger shop jobs and cross-platform interaction |
| Libraries | Sample and changed Fusion-format rows compared. Rejected input blocks the part report. | Physical assembly mapping and revision history |
| B1 | Home → Sensor plate → Project → Holder contact or T on the sensor plate. Native Mac captures at compact and larger sizes. | First unaided trial and elapsed time |
| B2 | Same XYZ and camera. T23 contacts the clamp at 42.8% on move 3. T27 completes all four moves. T32 has a shank conflict. | Independent review with a real setup |
| B3 | Local HTML write and readback, matching dimensions, skipped rows, scope, cancellation, escaping and stale result tests | Save dialog on fresh hardware |
| B4 | Recomputed from a STEP solid and Fusion-format JSON. Swapping the two projections reverses the result. | Permissioned shop files and live Fusion host |
| B5 | Both extracted resource packs passed B1–B4 on Mac. Mac Developer ID signature and stapled ticket checked. A native Mac capture build exercised both comparison poses and the full suite. | Native Windows run and signature, clean installations and Gatekeeper download checks |
| B6 | Discovery. Zero interviews, shops, replayed customer jobs or commitments recorded. | Follow the [field study](docs/field-investigation.md). No time savings or revenue claim. |

Engineering run · 949 desktop checks, 69 Python tests, 7 JavaScript tests, Blender checks and 12 public part regressions passed. Public parts cover file parsing and geometry. They do not count as customer outcomes. See the [pack verification command](docs/beta.md#verify-the-extracted-pack).

## Operating rule

Use the first failing software gate as the next engineering task. Add a minimal case, fix the failure, run `python3 -B scripts/loop.py --geometry`, check `build/loop/NEXT.md`, then recheck extracted packages. Update this record only with observed evidence. Review the [engineering prerelease](docs/release.md) separately from the field study.
