# QCAM 0.4 · Does the tool choice hold up?

**One part. One feature. One decision we can revisit.** A prototype machinist should be able to point to the tool they would consider, show what could go wrong and come back after inspection. The engineer designing the part needs to know whether a different assembly, a revised setup or a design change was necessary.

## Try it on this Mac

1. Open **Workshop → Review log**. The current job is Shop A’s simulated camera fixture. Select T4, then T7, using the mouse or arrow keys.
2. Both 10 mm cutters are listed with 32 mm below the holder. T4 measures only 24 mm in this exercise. The wider holder would overlap the clamping jaw by 4 mm. T7 has 4 mm of separation in the same section. The solid vertical line means contact. The dashed line is this example’s 2 mm minimum.
3. Select T4 and choose **Inspect in 3D**. Switch between **Planned** and **Measured** to see the interference. With T7 selected, open **Review log**, choose **Shortlist for CAM review**, enter the reason and choose **Save review**. A candidate can still fail elsewhere. The shortlist action is unavailable for held, changed, excluded and unresolved rows.
4. In the saved review, choose the tool used in the exercise, or leave it unknown. Try the invented inspection values below. Enter **0.050** in the tolerance field. Pick an outcome separately if known. A rework entry requires whole minutes. Choose **Save result**.
5. Reopen the entry from **Saved reviews** after switching shops. The original finding, choice and outcome stay together. Use **Current job** to see the new shop. **Back to 3D** or Escape returns to the live scene. A historical review cannot load measurements into a machine setup.

| Invented measured depth | Difference from 18.000 mm | Result with ±0.050 mm allowed |
| --- | --- | --- |
| 17.950 mm | −0.050 mm | Exactly on the lower limit |
| 18.050 mm | +0.050 mm | Exactly on the upper limit |
| 18.070 mm | +0.070 mm | 0.020 mm beyond the upper limit |

An out-of-range depth does not tell us which tool caused it. A part could also need rework for a different feature despite this measurement being in range. The app keeps tool choice, measurement and outcome separate. The values here describe a software exercise. They are not machining instructions or tolerances for a physical component.

**Enclosure exercise** — Choose **OpenPocket**, press **2**, then click one of the four recesses. The detail view labels the selected pocket and cutter. Open **Review log** and check that the corresponding pocket number and 10.3 mm nominal diameter follow you. This view compares diameters and tool lengths. It has no jaw measurements, verified assembly or automatic winner. The [public examples](field-trial.md) let you test missing geometry and tools skipped on import.

## How the log relates to Fusion

[Autodesk’s tool assembly guide](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-TL-MILL-HOLDER-GAUGE-LINE.htm) distinguishes gauge length from how far a cutter projects below the holder. QCAM interprets the exported LB field as the latter. Verify this interpretation against the exact assembly during any future shop trial. Never substitute a gauge length for this input.

[Autodesk’s manual inspection workflow](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-RECORD-MANUAL-INSPECTION.htm) already records measurements and deviations. QCAM’s experiment is to keep that kind of evidence next to the earlier tooling decision. The app accepts manual practice entries only. It has no live connection to Fusion inspection, a measuring instrument or a controller.

## Local data and limits

- All entries are practice records, including entries based on an imported tool library. Each review captures the feature and target, app version, shop label, setup context, supported tools and finding for each row, QCAM’s ranking when available, reviewer selection, decision, note and UTC time. It leaves out tool descriptions, file paths, supplier data and cutting recipes. Notes and shop labels can still contain private data.
- Draft decisions follow the selected row while the current table stays open. Switching reviews, returning to 3D or closing the app discards unsaved entries. Save the decision before leaving. Saving another review creates a new file.
- Reviews live in the unencrypted `reviews/` folder under [Godot user data](https://docs.godotengine.org/en/stable/tutorials/io/data_paths.html). Back up the folder privately. Keep each `.qreview` with its matching `.qreview.results/` directory. Results are separate, timestamped files linked to the exact name and contents of the review. Renaming or editing it breaks that link. A damaged result may be omitted. Recover both from a known backup. These are ordinary local files, with no guarantee against tampering.
- Inputs use positive decimal millimetres with up to three fractional digits, through 100 mm for the reading. The symmetric tolerance must be smaller than the nominal value. QCAM compares integer micrometres. It does not model instrument uncertainty, calibration, geometric tolerances or asymmetric limits. Whole rework minutes range from 0 to 10,080. Missing values stay unknown.
- A setup snapshot and a review serve different purposes. A setup reopens without prior physical measurements. The review shows what was recorded then. No data is uploaded, used to train a model or sent to a machine.

## What we need to learn before building AI

**Test the failure first.** Have one machinist explain a past mismatch in their usual process before showing this example. Identify the first moment the real cause was observable. If it was an offset, a loose fixture or a drawing change, record that. A better cutter ranking might have made no difference.

**Test the decision next.** For a permissioned historical case, match the source revision, feature, setup, tool assembly and inspection result. Verify that the part and shop data agree before comparing choices. QCAM 0.4 cannot read arbitrary parts. Keep real case notes separate in the [pilot template](../examples/pilot-template.csv) until a reviewed feature import exists.

**Measure value before training.** For the [proposed pilot](preproduction.md#evidence-required-before-expanding), compare the same supported job with and without QCAM. Count missed conflicts, unnecessary holds and time to an explainable choice. Count unknown outcomes separately. Investigate every missed known conflict. The public examples can verify software behavior only.

**A future model should rank eligible alternatives.** Keep known geometric exclusions and missing measurements outside the model. Obtain separate consent for training, hold out whole shops and part families, and compare against the existing clearance rule. Require a human to review the complete CAM job. A click or a saved shortlist alone is insufficient evidence of a successful part.
