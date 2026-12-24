# Should QCAM plan the whole part next?

**Decision for 0.10 · 22 December 2026 · Hold whole-part automation.**

A programmer can already generate milling operations inside Fusion. QCAM’s strongest demonstration is much smaller. A tool that appears to fit can still collide between two clear positions. QCAM can show the contact and explain which dimension changed. The biggest gap is knowing whether the dimensions on screen describe the assembly in front of the machinist.

**The first thing to fix in the app is the tool source after a rejected import. The first business test is one changed assembly on a repeat job.** Neither requires training another model.

[Current requirements](requirements.md) · [Open the prototype](../README.md) · [California field plan](field-investigation.md) · [Commercial alternatives](competition.md)

## The holder test

Using the included [clamp job](../examples/clamp.qsweep), keep the Ø6 mm cutter, 18 mm projection, 26 mm holder length, fixture, stock and four moves fixed. Change only the cylindrical holder diameter. In move 3 the tool centre passes 9 mm from the side of the clamp. The two overlap in height. That gives an independent prediction before the simulation runs.

| Holder | Prediction at closest approach | Actual 0.10 sweep |
| --- | --- | --- |
| Ø16 mm | 1 mm lateral gap | Four moves completed, 3,888 mm³ removed |
| Ø18 mm | Tangent | Holder contact on move 3 |
| Ø24 mm | 3 mm lateral overlap if continued | Holder contact on move 3 |

Both endpoints miss the clamp in the contact cases. The engine flags contact within its numerical threshold. A completed simulation only describes the specified model. These are synthetic alternatives, with no physical measurements.

In a separate mock export, I gave [QCAMExport](../fusion/QCAMExport/QCAMExport.py) the T23 row from [the example library](../examples/motion-library.json) with three different holder segments. All three produced identical output. The exporter deliberately omits holders and identifiers. [Find tools](tool-selection.md) applies one job holder to every candidate. It cannot reproduce the distinction from these exports alone. The two checks establish an information gap. They do not establish that a shop had a collision.

Reproduce the geometry check after [installing the STEP reader](step-inspection.md#install-the-optional-step-reader). From the project root on Mac run

```sh
~/.qcam/ocp-7.7.2/bin/python -B -m unittest tests.test_sweep.MotionTests.test_same_cutter_and_projection_different_holder_envelopes -v
```

For a visual check, copy the job and STEP file together and edit only `tool.holder_diameter` in each copy. Open each job at the original 18 mm projection. The [bundled comparison image](motion.md) varies projection instead, so it answers a different question.

## Walkthrough and priorities

I traced the desktop UI, source handling, geometry worker, library filter, Fusion exporter, review log, tests and distribution instructions. I exercised the marked flows in the local Godot app headlessly. The market review uses published sources. No shop, Fusion host, Windows machine or physical cut was involved.

| Stage | Observed behavior | Product decision |
| --- | --- | --- |
| First launch | The sample plate and sample tools are immediately usable. Real STEP files require a separate Python environment. The workshop, browser exercise and inspector have different entry points and scopes. | Keep the fast demo. Give first launch two clear choices, show reader readiness and keep sample identity visible through replay. Make the desktop app the primary product. |
| Inspect geometry | The inspector changes diagram, dimensions and actions for slots, bores, gaps and surfaces. A sampled opening test covers only certain rays. Unknown faces remain inspectable. | Keep adaptive panels and fixed navigation. Prioritize the source, missing information and review action. Never transfer an access result to another same-size feature. |
| Bring a library | **Reproduced.** With Slot 1 selected and the sample active, importing Carbide rejects every row. The warning names the retained library. Opening **Plan slot** replaces the warning and allows generation with the still-labeled sample. | Highest priority before a shop trial. Keep the prior view for recovery, block reuse until explicitly chosen and test keyboard and mouse paths. The current build still has this behavior. |
| Choose a cutter | **Reproduced.** Omio imports eight rows. All eight require review on Slot 1. With the clamp, neither Omio nor Carbide offers an eligible candidate. The files belong to unrelated projects. | Show precise field requirements and source evidence. Do not silently fill missing values or claim a general compatibility rate. |
| Connect to Fusion | The mock-tested exporter keeps selected dimensions and tool numbers. It cannot say which operations use the cutter or which physical holder was fitted. | Use the document’s own operation links. Preserve a local mapping to measured assemblies with the operator’s confirmation. |
| Simulate | Swept volumes catch mid-move conflicts. The checker supports a vertical axis, cylinders, box fixtures and up to 32 straight moves. Contact with the target solid stops the run, which also rules out ordinary finishing contact. | Keep this as a bounded explanation tool. Show what was checked and stop at unknowns. A size match cannot substitute for a sweep. |
| Plan another cut | **Reproduced.** Generate Slot 1, inspect the part, then generate Slot 2. Each independently reports about 1,163 mm³ removed from full stock. The first channel leaves about 533 mm³ in the slot. | Keep the roughing example. A list of these plans would lose stock history, linking movements and unfinished regions. Test two dependent cuts before promising a sequence. |
| Rank alternatives | Rerunning the [synthetic test](tool-selection.md#evidence-and-limits) gives the learned model and a simple margin rule 32 completed first picks each on the 33 mixed cases. Every eligible row still runs. | No demonstrated advantage in this test. Keep the deterministic baseline. Invest in assembly data and real review outcomes before another training run. |
| Save and hand off | The [workshop review log](review-log.md) records practice outcomes. Copied simulation jobs reference a STEP filename. Neither records a live Fusion operation review tied to a physical assembly. | Make a revision-bound report the first deliverable. Keep unrelated workshop measurements separate. No CAD or machine writes. |
| Deliver and maintain | The Mac build is ad hoc signed. Windows has a build script. There is no documented clean-install result on both platforms. The local checkout has no commit history or CI configuration. | Keep distribution supervised. Establish a reviewed source revision, repeatable builds and clean-machine tests before distributing to external shops. |

**What the regression set tells us.** All [12 pinned STEP files](step-inspection.md#evidence-and-limits) reproduced their expected counts. None had a recognized slot. This gives no independent coverage of the slot planner on those files. In a separate [six-library study](field-evidence.md#why-a-tool-number-can-mislead), four of 25 flat end mills had modeled holder segments. The samples are small and unrelated to one another. They show what data can be missing.

## Which direction deserves investment?

Compare options on access to inputs, a useful decision the customer can already measure, and the cheapest alternative they already have.

| Direction | Existing alternative or dependency | Recommendation and evidence that would change it |
| --- | --- | --- |
| Review a changed physical assembly | Fusion [setup sheets](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-SETUP-SHEET-OVERVIEW.htm) already describe operations. [Master Tool Manager](https://github.com/FaceMill/Master-Tool-Manager) compares recorded tooling and finds usage. | **Test first.** Can an operator link an observation to specific operations faster and more accurately? Stop if a label and the existing sheet work equally well. |
| Standalone local geometry checker | Fusion supports [shaft and holder collision modes](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/GUIDD505C759-C325-4C99-BBDD-35FE39B3761F.htm). QCAM needs a comparable path, setup and accurate holder. | **Keep as supporting technology.** Test standalone demand only if a team can supply the missing inputs and needs review outside Fusion. |
| Tool library cleanup | Existing open-source comparison and sync tools already handle many library differences. Missing physical observations cannot be reconstructed from two files. | **Reuse existing tools.** Offer a targeted import explanation. Revisit if multiple shops spend measurable time correcting the same omissions. |
| Whole-part CAM generation | [Autodesk Assistant](https://www.autodesk.com/products/fusion-360/blog/fusion-cam-assistant-milling-toolpaths/) and [CloudNC](https://www.cloudnc.com/fusion) already advertise in-Fusion programming. QCAM has one bounded roughing strategy. | **Defer.** Require a recurring planning bottleneck, a measured comparison against in-CAM options and independent tests of sequential stock, setup changes, entries, exits and finishing. |
| General CAD, robotics or scan platform | Each requires different data, validation and buyers. No calibrated setup scan or robot task has been supplied. | **Defer.** Reopen one specific workflow when a partner supplies an example and an outcome to measure. |

## Cheapest next experiment

1. Ask a programmer to show their last unexpected stop or manual recheck. Record the cause before mentioning tooling. Include a case where nothing was wrong.
2. Have the operator mark the relevant operations on an existing setup sheet. Keep this answer separate. Prepare the [illustrative QCAM report](requirements.md#the-review-a-user-should-get) with the same data and account for the preparation time.
3. Compare complete, correct reviews. If the report wins on real jobs, test a read-only Fusion integration. Autodesk already exposes [operations by document tool](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_DocumentToolLibrary_operationsByTool.htm). It also documents [copies in the document library](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/CAMLibraries_UM.htm). The missing evidence is on the bench.
4. Apply the [decision thresholds](requirements.md#business-decision). If the recurring cause is elsewhere, change the hypothesis before writing more automation.

The proposed commercial value is saved review time and fewer unnecessary rechecks. No interview, willingness to pay or time saving is claimed here.
