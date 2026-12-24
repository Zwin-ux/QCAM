# Can a machinist trust the tool list?

**QCAM 0.3 · Public examples only · No shop validation yet**

Q wants the software to look at the part and choose from the tools a shop actually has. Start with one question. **Which of these cutters deserves a closer look for this pocket, and what would you need to check at the machine?** If an engineer already answers that reliably in Fusion, investigate the step that still costs them time.

## A two-minute demo

Open **OpenPocket** in the top bar. This is [TanskiSzymon's AI-assisted enclosure design](https://github.com/TanskiSzymon/open-pocket). The author describes it as unbuilt. The green circles identify four identical recesses for magnets. Pick **P3** to zoom in. Press **2** for the top view and **1** to see the whole part.

Choose **Open library…** and open [pocket-review.json](../examples/pocket-review.json). This small exercise uses invented tools. Use **Next tool** and **Review sheet** to see four different decisions.

| Row | What the reviewer sees | What it means |
| --- | --- | --- |
| T21 | Check inputs | The cutting end looks small enough. The export omits its corner radius and taper. Leave these unknown unless independently verified. |
| T22 | Excluded | The red 12 mm cutter outline extends beyond the 10.3 mm pocket. |
| T23 | Nominal fit | The listed dimensions pass this simple screen. The shop still needs to check the actual tool, holder, material, stock, fixture and full motion. |
| T24 | Skipped on import | The exposed length equals the entire tool length. Check how the source defines it before using that value. |

Now choose **Workshop → Shop A → Section**. Toggle **Planned** and **Measured**. In this separate invented example the cutter fits, but the wider holder overlaps the vise jaw by 4 mm when assembled shorter than planned. Ask the reviewer to explain the difference before giving them the answer.

In version 0.4, use the [local review log](review-log.md) to compare T4 and T7 and attach a practice measurement. The public library results below were first recorded in version 0.3.

## What happened with public Fusion files

These libraries come from other projects. Neither documents a job that made the enclosure. The public files were tested locally and are linked here separately from the application archives.

| Source | What QCAM read | Decision |
| --- | --- | --- |
| [FRC 2052 Omio Tools](https://github.com/frc2052/2052EndMills/blob/main/Omio%20Tools.json) | 14 rows. Four unsupported types and two unequal diameter combinations. | Eight rows imported. All eight lack tip geometry information and remain unresolved. Zero nominal fits confirmed. |
| [Michael Grilo’s community Carbide 3D library](https://github.com/michaelgrilo/carbide3d-tool-library/blob/master/carbide3d-tool-library.json) | 10 rows. Six unsupported types. Four flat end mills list the entire tool length as exposed. | Zero rows imported. QCAM explains the reasons and keeps the previous library visible. |

A library can describe a catalog cutter without telling us how it sits in a holder today. This result shows a gap in our inputs. It gives no evidence that these tools failed, that the library authors made mistakes, or that a particular tool should be used. The next check is whether a Fusion user can reconcile the fields with an identifiable assembly.

### Reproduce the checks

From the source folder with Godot 4.8 installed, run the following. Replace the path with a local JSON export. The last command reports aggregate counts and checks that a saved inventory preserves missing values.

```sh
godot --headless --path desktop --import
godot --headless --path desktop --script res://test_library.gd -- "/absolute/path/to/your-library.json"
```

Use `git hash-object` on a downloaded file to compare with the exact samples tested. The Omio file was `e395936b5ce0c9965de350e14000f0083a398137`. The Carbide file was `96f5f286b63802c97974d872e4c5d771ac02a202`.

The [Blender check](../art/openpocket.py) verifies the [identified mesh](../examples/openpocket/NOTICE.md) against the [published CAD parameters](https://github.com/TanskiSzymon/open-pocket/blob/main/hardware/mechanical/cad/openpocket_cad.py). It samples 16 radial directions per pocket. The nominal diameter is 10.3 mm, depth is 2.1 mm and the wall below each center is 0.9 mm. QCAM requires a smaller cutter, at least 2.1 mm of cutting edge, and planned length below the holder greater than 11.7 mm to keep the holder above the modeled rim. This last rule is a conservative screening assumption. QCAM does not calculate holder clearance for this shell.

## A 15-minute machinist review

**Prospective reviewer** — [Gentec Manufacturing in San Jose](https://www.gentecmfg.com/manufacturing-engineering/) lists Fusion 360 and CNC machining. No contact has been made. No participation is assumed.

**Draft invitation**

> Would a machinist who programs three-axis parts in Fusion have 15 minutes to critique an offline tool-selection prototype over screen share? We can use public files throughout. I’d like to see how you normally decide whether a cutter and its holder will fit, then compare our explanation with yours. We don’t need customer drawings, shop files, feeds or machine access.

- **Minutes 0–5** — Ask for their usual process first. “When did a setup last look fine on screen and fail in the shop? What did you discover, and when?” Accept an anonymized verbal example. Record the actual cause, even if unrelated to tools.
- **Minutes 5–10** — Show the public part and ask which information is missing. Then show the tool review and the separate vise example. Ask what they would check, what they would reject and whether Fusion already provides the same answer.
- **Minutes 10–15** — Have them trace one reported dimension to the source field and explain which measurement would settle it. Ask what evidence they would want before changing a tool choice. With permission, record their reasoning in a private copy of the [pilot record](../examples/pilot-template.csv).

**Decision** — Continue to one permissioned historical job only if the reviewer identifies a real recurring mismatch, understands the holds and can specify the missing evidence. Otherwise revisit the problem. Never score the public demonstration as a production success. Keep interview notes out of model training without separate consent. See the [pilot gates](preproduction.md#evidence-required-before-expanding).
