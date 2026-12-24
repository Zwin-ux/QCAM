# QCAM 0.16.3 · beta release review

**Engineering preview** · 0.16.3 is a prerelease for feedback with trusted examples. The universal Mac download is Developer ID signed and notarized by Apple. The Windows x64 binary is unsigned and has only had its packaged content checked on macOS. Treat native acceptance and signing as prerequisites for a stable release. Follow your organization’s software policy.

![First modeled contact in the Mac preview](holder.png)

## Changes in this beta

Home shows each example by name. Open a STEP from disk for a project without example links. Use Part properties to check the source unit, extents and volume and copy a file fingerprint for the design review. The saved report includes that same fingerprint. See [Start a job](start.md) for the workflow.

## Simulated first use

These are predictions for a usability test. No interviews or customer results are implied. The local YC guides on design tools, developer tools and B2B software informed the questions about time to first use, workflow friction and repeat demand.

| Reviewer | Likely question | What to observe without coaching |
| --- | --- | --- |
| Fusion programmer | Can I see why the same diameter gives a different result? | Start at Home. Can they find Holder contact under Project, identify the side clamp on move 3 and switch to the 24 mm projection within one minute? |
| Machinist | Does Completed mean the job can run? | Stop if they interpret a sample path as approval. Ask them to name the actual holder, setup and fixture assumptions they would check. |
| Mechanical engineer | Can I use my own part without an account? | Start with a trusted single-solid STEP, install the local reader, measure one known distance and save a review. Count help requests, including installation. |
| Shop IT lead | What is installed and what leaves the machine? | Check platform signature, reader dependencies and offline operation. Inspect Recent, clear paths and locate the saved report. The optional terminal client can share data with its provider. |

Record elapsed time, blockers, incorrect conclusions and whether a reviewer brings a second completed job. Do not count sample completions as demand. [Study protocol](field-investigation.md) · [Public issue template](../.github/ISSUE_TEMPLATE/engineering-review.md)

## Release checklist

- [x] Launch Home with no sample selected. Open the offline holder exercise via Sensor plate and Project without a reader. Check the tool swap and untested remainder.
- [x] Check both extracted packs on macOS against the real geometry worker, changed projection and exclusive STEP creation. Recover a failed wheel download in an isolated arm64 environment using a local wheel. No fresh online download was verified.
- [x] Check native Mac captures at 1024 × 680 and 1487 × 1058, transparent logo, and keyboard flow during beta development.
- [x] Sign the universal Mac app with Developer ID and export the notarized app from Xcode. Check both architectures, the signed resources, the stapled ticket and the extracted package against the build.
- [ ] The build sandbox could not perform the system trust assessment. Run codesign, stapler validate and Gatekeeper assessment on a downloaded copy. Test on clean Apple Silicon and Intel Macs. [Apple distribution guidance](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)
- [ ] On Windows x64 check file properties, icon and Authenticode signature. Test a signed download under normal SmartScreen policy, Explorer extraction, the EXE beside its PCK, taskbar icon and high DPI at 100%, 150% and 200%. [Microsoft distribution guidance](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)
- [ ] On each target run the first minute from [START](START.txt), native Open and Save, invalid files and Unicode paths, local reader installation, relaunch offline, upgrade with saved data, backup and removal. Do not disable OS protections.
- [ ] Validate the exporter in a real Fusion host before claiming compatibility with a live job. Verify the interpretation of Completed with a programmer. Keep physical machining out of this test.
- [ ] For stable distribution check a clean clone, attach the final signed archives, their new SHA-256 sums and current capture. Download as an unauthenticated visitor, compare checksums, repeat native checks before updating the preview links.

## Repeat the package tests

From a clean source tree use [build instructions](handbook.md#build-and-test) with matching Godot 4.8 templates. Run the matching command against an export folder containing QCAM.app or the Windows EXE and PCK. The packager builds local test archives only. It uses an explicit asset list, writes two synthetic offline reports, extracts each ZIP to a new directory and checks its contents. It also runs the packaged project with the local Godot executable. That does not exercise the exported Windows runner on a Mac.

~~~sh
python3 -B scripts/package_beta.py build macOS --live
py -3.11 -B scripts/package_beta.py build/windows Windows --live
~~~

Omit --live for the isolated offline check only. See [expected observations](beta.md#verify-the-extracted-pack). Before signing, verify the ZIP contains no private project data. Packaging a signed distribution needs separate signing, notarization where applicable, reassembly and a fresh checksum.

## Original public alpha acceptance

An engineer must be able to answer one question from the geometry in front of them. **What changed between a tool that looks plausible and a setup that hits a fixture?**

The target is a local Mac application, downloadable source and a film made from the same version. Every row below must pass before calling the public release complete. A demo cannot establish that a real job is ready to run.

| Gate | Required observation | How to repeat |
| --- | --- | --- |
| Start clean | Open an extracted build on a Mac. The plate, feature measurements, comparison and bundled replay work without an account, network or Python. No previous shop data is needed. | Follow the [Mac guide](alpha.md) with fresh settings. Verify the app signature and the archive manifest. |
| Open real geometry | With the [local reader](open-files.md#local-setup) installed, open a STEP file from disk. Pick a supported slot or bore, compare a Fusion library and edit a measured reach. The result and the selected row must agree. | Use the [OpenPocket case](handbook.md#compare-cutters-on-a-step-solid). T23 loses its size match at 11 mm. Clear the measurement to restore it. |
| Change the setup | Enter two XYZ corners or drag the draft fixture. Its submitted bounds must match the preview. Preserve edits on return. Reject inverted, overlapping or incomplete boxes. | Run the [two checks](slot-planning.md#introduce-a-conflict) on the left slot. The first must stop and withhold path copy. The second must recompute and finish. A changed setup must never reuse the default preview. |
| Explain a stop | On the clamp exercise, mark the first holder contact at about 42.8% of move 3. The unchecked tail must be inaccessible. Changing projection from 18 to 24 mm must preserve tip position and let the simulation finish. | Drag beyond contact, change projection and replay. Press **L** to see which assemblies failed. The synthetic rank and geometry results remain distinct. |
| Recover | A failed import must be visible. Keep earlier results identified. Cancel a job, return to inspection and open another file without stale overlays. | Run the desktop tests with the reader enabled. Include a malformed library, a changed STEP source, unknown tool geometry and a canceled request. |
| Fit the desktop | Keep inputs and results reachable at 1024 × 680, 1440 × 900 and 2560 × 1440. Exercise keyboard row selection, replay and escape. | Inspect Mac captures and run the layout assertions. |
| Reproduce | Run the desktop, geometry, file parser, JavaScript and Blender checks. Verify the extracted Mac package against the same public examples. | Use [the local loop](alpha.md#local-product-review). Report any absent optional corpus explicitly. Keep shop data out of the repository. |
| Publish | GitHub must expose the reviewed source, license, third-party notices, build instructions, known limits and a working demo link. Verify the public links and clean checkout. | Compare the source manifest with the published revision. Exclude private jobs, local paths and generated build trees. |
| Show it working | A fresh 1080p film must show real inputs, motion and the effect of changing a setup. Show at least three formats with accurate scope. Verify frame counts, full video decode and interface legibility. The preview films are silent. | Follow [film reproduction](alpha.md#reproducing-the-film). Show separate examples as separate examples. |

## Outside this release

No machine commands, cutting parameters, controller emulation, production clearance guarantee or whole-part CAM. Native Fusion archives provide inventory only. Live Fusion validation, actual shop trials, Windows verification and clean Mac installations remain separate milestones.

## Feedback from an engineer

For a reproducible issue, include the version, platform, file type, smallest shareable synthetic case, exact steps, expected result and actual result. Say whether the observation came from the bundled exercise, the local reader or a physical shop. Do not post customer files, proprietary tool libraries or identifying shop data.
