# QCAM evidence from public files

**22 December 2026 · [Decision and California field plan](field-investigation.md)**

The three tests use different sources. A cutter in a robotics team's library has no established connection to a NIST machine log. Counts of library edits, physical plate instances and benchmark parts cannot be added together as customer jobs. No hosted AI, live Fusion session, machine connection or cutting was used in the tests.

## What the setup sheet knows

The [NIST D2MI package](https://github.com/usnistgov/smstestbed/tree/master/tdp/d2mi/Setup%20Sheets) contains three Mastercam setup sheets for bracket 827-9999-904. I compared tool number, diameter, reach field and holder code in the three original Word files with the [CNC Gym transcription](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/reference/p-01-nist-d2mi-bracket/setup_sheet.md). All 29 row appearances agreed, including three blank reach fields. Keep repeated entries. This is a different project from the plate logs below.

| Entry | [Fixture](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/d2mi/Setup%20Sheets/827-9999-904%2C%20FIXT.doc) | [Operation 1](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/d2mi/Setup%20Sheets/827-9999-904%2C%20OP1.doc) | [Operation 2](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/d2mi/Setup%20Sheets/827-9999-904%2C%20OP2.doc) |
| --- | ---: | ---: | ---: |
| T3 · 1/4 inch end mill · holder C4007-0016 | 1.03 | 1.03 | 1.03 twice |
| T6 · 1/4 inch, 90° spot drill · holder C4007-0016 | Absent | 0.77 | 1.03 |

Values preserve the sheets' reach numbers. Without verifying units and measurement references, do not convert them or substitute controller offsets. T6 differs by 0.26 in the source's units. The same number, description and holder code do not establish the same physical tool. T3 gives a comparison with no recorded reach change. The repeat T3 line in Operation 2 also argues for preserving the original row references.

**Proposed review card, prepared manually.** “T6 has two planned lengths. Which assembly and reference belong to Operation 2? Recorded measurement unavailable. Confirm with the setup owner.” Display the source rows on request. Withhold a result if assembly, reference or revision is unclear. An intentional change is a valid explanation. Nothing in these files establishes a crash or a mistake.

**Scope.** QCAM 0.6 screens selected flat end mills. The spot drill is outside that scope. A field comparison can surface the difference without pretending to know whether a spot drill can make a particular feature. No software integration with NIST or Mastercam is implied.

## Why a tool number can mislead

In a [September 2024 library](https://github.com/frc2052/2052EndMills/blob/8a5d6952d5d9f3dd99c9d9c897268b7f0cfe051c/Omio%20Tools.json), T5 had the description “6mm O-Flute” and a recorded length below the holder of 20 mm. In the [next version](https://github.com/frc2052/2052EndMills/blob/57619b5da6a4f781d90305fceae3d7adf4fe1b54/Omio%20Tools.json), T5 still had that name and value. A comparison using those two fields would look reassuring.

| Library row identifier, shortened | September 15 | November 17 |
| --- | --- | --- |
| dcd8c203 | T5 · 20 mm | T12 · 25 mm |
| ee2e0910 | Absent | T5 · 20 mm |

The original row moved to T12 and its recorded length increased by 5 mm. The new T5 used a different identifier. [Master Tool Manager's matcher](https://github.com/FaceMill/Master-Tool-Manager/blob/d6d9bdd2c365bcb7cda355df04b4733bb5dc0c4b/core/identity.py) linked the original row to T12 by product. The [revision](https://github.com/frc2052/2052EndMills/commit/57619b5da6a4f781d90305fceae3d7adf4fe1b54) cannot tell us which physical cutter was installed. These changes may have been intentional.

### Test 1 · Six Fusion libraries

I ran QCAM 0.6's Godot importer over 16 snapshots from six paths across four projects. The table uses only the latest sampled revision per path. The counts include two standalone holders in the 41 rows. The 25 flat end mills are a subset of the 39 cutter rows.

| Pinned file | All rows | Flat end mills | Reviewable in QCAM | Flat end mills with modeled holder segments |
| --- | ---: | ---: | ---: | ---: |
| [FRC 2052 · Omio](https://github.com/frc2052/2052EndMills/blob/473e21881ed3ae6b4517a37c7eb4bb964257eff9/Omio%20Tools.json) | 14 | 10 | 8 | 0 |
| [Team 4256 · Laguna](https://github.com/Team4256/Fusion360-Tool-Library/blob/a8646e07b77b068ae941afcd856280be1762d31e/2026%20Laguna%20Library.json) | 7 | 4 | 4 | 0 |
| [Team 4256 · 4256ToolLibrary](https://github.com/Team4256/Fusion360-Tool-Library/blob/3e0b49f06eff29d315fbf83cb853a9ffc81f8e63/4256ToolLibrary.json) | 3 | 3 | 3 | 0 |
| [ckoval7 · Langmuir non-ferrous](https://github.com/ckoval7/fusion360-tool-library/blob/229e2cb68ce6903d6af09b7c28522fe45b0e170b/Langmuir-Non-Ferrous-DLC.json) | 5 | 4 | 4 | 4 |
| [ckoval7 · Langmuir flycutter](https://github.com/ckoval7/fusion360-tool-library/blob/4675e5131a8ee923cada08eade3d71bfe9004488/Langmuir-Flycutter.json) | 2 | 0 | 0 | 0 |
| [michaelgrilo · Carbide 3D](https://github.com/michaelgrilo/carbide3d-tool-library/blob/8b1a7274a57755709e82994b22955ec632422776/carbide3d-tool-library.json) | 10 | 4 | 0 | 0 |
| **Total** | **41** | **25** | **19** | **4** |

All 19 reviewable entries lacked a corner radius or taper value under QCAM's rules. Two Omio rows had differing diameters, and four Carbide rows gave no remaining length to grip under our interpretation. Missing fields can reflect a schema convention. We cannot infer mistakes by the authors or estimate prevalence in commercial shops from this convenience sample.

**Revision test.** Within each of the two paths with history, compare consecutive revisions oldest first. Omio contributes eight transitions. The two Team 4256 transitions took place within an hour. Across 84 earlier cutter row appearances, the default one-to-one matcher linked 81, all with continuous row identifiers in the file. Of 47 pairs classified as identical, 39 had no modeled holder on either side. The software compared recorded attributes. The test provided no physical observation.

Matching only a positive tool number would cross identifiers three times. Matching only a trimmed, case-insensitive description gave 13 ambiguous and eight missing results. The three recorded projection changes over the matcher's default 0.05 mm difference threshold were 31.039 to 31.750 mm, 24.638 to 25.400 mm and 20 to 25 mm. All three occurred in the same Omio file. That threshold is a software comparison setting.

**Privacy test.** I restricted the same ten comparisons to flat end mills, retaining 56 earlier row appearances. Of those, 55 had a later row with the same identifier. Each variant uses the same matching algorithm. The original identifiers serve only to check the selected pairs within these files.

| Input to matcher | Linked rows | Links across identifiers | Recorded length edits recovered |
| --- | ---: | ---: | ---: |
| Full source rows | 55 | 0 | 3 of 3 |
| Current QCAM reduced export | 38 | 0 | 1 of 3 |
| Reduced plus original description | 55 | 1 | 2 of 3 |
| Reduced plus a temporary product label | 54 | 0 | 3 of 3 |

The current export preserved the recorded lengths on all 25 flat end mills in the six latest snapshots. It also omitted all four modeled holders and the product information used to link two edited rows. Those edits became unmatched. **Unmatched must stay unresolved.**

For the last variant I assigned one arbitrary, temporary label per distinct nonempty product key within the local test. I passed that label as the product ID to the matcher. No shop field was added to QCAM. The result suggests that local matching is worth testing. Two identical products can still be installed differently, and a temporary label is no guarantee of anonymity.

**How to repeat.** Use [Master Tool Manager](https://github.com/FaceMill/Master-Tool-Manager/blob/d6d9bdd2c365bcb7cda355df04b4733bb5dc0c4b/core/tool_model.py) at the pinned revision. Read the files with `parse_tools_json`, normalize each cutter, then run `identity.match_tools` and [`diff.compare`](https://github.com/FaceMill/Master-Tool-Manager/blob/d6d9bdd2c365bcb7cda355df04b4733bb5dc0c4b/core/diff.py) with defaults. Compare the resulting rows against unique within-file GUIDs. To repeat the reduced trial call [QCAM's snapshot function](../fusion/QCAMExport/QCAMExport.py) on the same raw text before parsing. Map `identity.product_key` on the original rows to session labels in memory. The [import test](field-trial.md#reproduce-the-checks) uses Godot 4.8. No external add-in was installed. The sample pack lists every file revision.

## Test 2 · Twenty recorded NIST plate instances

The [NIST and Manufacturing Technology Centre project](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/README.md) published per-instance machine data and programs for a box assembly. I compared each numbered plate program with the corresponding Hurco04 log, at revision `968279f14ebe`. The 20 logs contain 144,806 delimited records. They are repeated instances of a single plate design.

| Result of a deliberately narrow check | Instances | Interpretation |
| --- | --- | --- |
| Expected name and same positive tool sequence | 14 | The number sequence agrees within the selected window. |
| Expected name absent | 06, 07, 14 | Two logs lack a running program name event. Instance 07 names 06. |
| Same name, different event sequence | 04, 10, 19 | Preserve for review. Events can be missing, repeated, or cover a different part of the job. |

For each file, extract the tool numbers preceding the tool-change command in the form `T<number>M6` or `T<number>M06`. A full controller interpreter would need to handle more forms. Find the first matching `Program_Name_Running` event, then the next `Program_Status` completion. For plate 01 use the unnumbered base program name from its header. Compare the ordered positive `Current_Tool` events in that window. Keep repeats, omit zero and do not infer the initial loaded tool.

For example, the [plate 01 log](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/PartData/Plate-Hurco04-01of20.txt) includes a separate back-face program after the first completion. Counting the entire file would add an unrelated event. For plate 04 the [program](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/NC-Code/NIST_MTC_CRADA_PLATE-4.NC) has three calls. The [log](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/PartData/Plate-Hurco04-04of20.txt) has seven positive events in the window. We cannot establish a cause. None of the 13 distinct event names across the sample reports measured tip-to-holder length, holder identity or a physical tool serial number.

This is an archive comparison. A matching sequence does not validate a setup. A difference is not proof of a bad cut. The review pack includes one audit row per plate and links to both original files. It contains no machine programs.

## Test 3 · Five external solids

[CNC Gym by Helios One](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/README.md) publishes a programming benchmark. Its simulation covers stock and some holder contact. The documented checks omit the actual vise, clamps and fixtures. I used the five public-source STEP solids only. No leaderboard run or independent machine qualification is claimed.

| Model | QCAM 0.6 observation |
| --- | --- |
| [NIST D2MI bracket](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-01-nist-d2mi-bracket/task.json) | 99 faces, three bore segments. It does not explain the bosses, ribs or complete hole pattern. |
| [NIST/MTC plate](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-02-nist-mtc-plate/task.json) | 224 faces, 12 through-hole candidates and four bore segments. The benchmark retained the largest solid. Do not treat the count as an inspection result. |
| [RPTU 03](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-03-rptu-step-block/task.json) | Four blind holes, 10 mm in diameter and 7 mm deep. Their dimensions match the task. |
| [RPTU 07](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-04-rptu-freeform-pocket/task.json) | 17 faces, zero classified features. The pocket and island remain unresolved. |
| [RPTU 09](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-05-rptu-round-pocket-pins/task.json) | Four blind holes and one 75 mm bore segment. That segment alone cannot describe a pocket containing standing pins and islands. |

All five files opened. Their overall dimensions agreed with the task values within 0.001 mm. These are observations of coverage, not machining accuracy.

**Independent geometry check.** The RPTU 07 [task text](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-04-rptu-freeform-pocket/task.json) labels four 6 mm blind holes. I read the [solid](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-04-rptu-freeform-pocket/part.step) directly with Open CASCADE, separate from QCAM's feature rules. Its four cylindrical surfaces each span 90° at radius 3 mm. Sections at Z = 49 and 46 mm show four arcs connected to the same pocket boundary. At Z = 46 mm there is also an island. Neither section contains four isolated circles. RPTU 03 has four full circles at both heights. This is a discrepancy in benchmark metadata. It does not establish an error in the original authors' part.

![QCAM cross sections showing four separate holes on part 03 and four corner radii around a single recess on part 07.](field-sections.png)

The [reference notes](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/reference/p-04-rptu-freeform-pocket/NOTES.md) report a Fusion program with a 6 mm end mill. The tool diameter by itself says nothing about whether there are four holes. Workholding is undocumented.

**Attribution.** The section drawing samples two STEP solids from [Schmitz, Mertes, Schillinger and Wagner, RPTU, 2025](https://doi.org/10.5281/zenodo.17035762), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). QCAM computed and colored the sections. [CNC Gym by Helios One](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/NOTICE) supplied the pinned public examples. NIST data courtesy of the National Institute of Standards and Technology. No endorsement is implied.
