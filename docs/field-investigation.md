# Is there room for QCAM?

**California field study · 22 December 2026 · Public evidence only**

**Spend two weeks testing one handoff. Keep the desktop geometry engine. Pause work on a full CAD application, generic AI tool selection and training.**

A programmer simulates a cut in Fusion. Later, someone replaces the cutter or puts it back in its holder. The tip can now sit closer to the holder. The original file may look identical. Who notices, and how do they find the operations to review?

The first product worth testing is a small, read-only report attached to the existing job. It would show **which operations relied on the old measurement, what changed, and what still needs a human check**. A shop that already handles this easily has little reason to buy it. Q's original failure is still unexplained.

## The first example to show a machinist

Two [NIST setup sheets](https://github.com/usnistgov/smstestbed/tree/master/tdp/d2mi/Setup%20Sheets) for the same bracket list tool 6, a quarter-inch spot drill, with the same holder code. One operation lists 0.77 for the length out of the holder. The other lists 1.03. Tool 3 has the same value on both sheets.

That is the distinction QCAM could make useful. A programmer can see **which planned value changed** and ask for a measurement tied to the correct setup. These two operations could intentionally require different assemblies. No document here proves what was actually mounted. [See the original records and the proposed review](field-evidence.md#what-the-setup-sheet-knows).

## What changed the decision

- **Tool recommendation is already available.** [Autodesk Assistant](https://www.autodesk.com/products/fusion-360/blog/fusion-cam-assistant-milling-toolpaths/) can suggest milling tools from a Fusion library. [CloudNC](https://www.cloudnc.com/fusion) and [Toolpath](https://toolpath.com/pricing/team) compete on automation. See the [wider comparison](competition.md).
- **Even library comparison has an open-source baseline.** [Master Tool Manager](https://github.com/FaceMill/Master-Tool-Manager/blob/d6d9bdd2c365bcb7cda355df04b4733bb5dc0c4b/docs/USER_GUIDE.md) compares a job with a machine library, includes holder and projection differences and tracks where tools are used. Its [MIT-licensed](https://github.com/FaceMill/Master-Tool-Manager/blob/d6d9bdd2c365bcb7cda355df04b4733bb5dc0c4b/LICENSE) matching code found all three recorded length edits in the histories tested. Compare against it before writing our own.
- **Real records leave things out.** Only 4 of 25 flat end mill entries in six public libraries included modeled holder segments. In 20 [NIST plate records](https://github.com/usnistgov/smstestbed/blob/968279f14ebe96c03c8877eeb1901cf6b4c8fbab/tdp/mtc/README.md), 14 met a strict test for matching program name and tool sequence. Even those 14 lack a measurement tying the modeled extension to the installed cutter. None of this tells us how often a shop loses money.
- **A benchmark can teach the wrong lesson.** The [CNC Gym task for RPTU part 7](https://github.com/Helios-One-Oy/cnc-gym/blob/3ce40c82c254f482932ece71430357747d27636d/tasks/p-04-rptu-freeform-pocket/task.json) describes four 6 mm blind holes. Two slices through the model show rounded corners instead. Version 0.6 avoided calling them holes but missed the pocket around the island. [The 0.10 inspector](step-inspection.md#pockets-with-islands) recognizes this pocket and measures the gap.

![Horizontal sections computed from RPTU parts 3 and 7. One has four separate holes. The other has four corner arcs on one wall.](field-sections.png)

[Measurements, limitations and links to reproduce the tests](field-evidence.md) · [Current QCAM capabilities](step-inspection.md)

## California interviews

Start with one Southern California engineering lab, two nearby machine shops and a Bay Area comparison. The same demonstration can answer different questions. Labs can challenge a geometry judgment. Commercial shops can explain frequency, time lost, purchasing authority and whether their current method already works. **Nobody below has been contacted.** The pages show capabilities and contact routes. They give no evidence of interest in QCAM.

### Who to ask first

| Team and public route | Why this team | First question |
| --- | --- | --- |
| **UC San Diego** · [MAE Student Machine Center](https://sites.google.com/ucsd.edu/ucsd-student-machine-center/home/using-autodesk-fusion) · [Shop manager](https://mae.ucsd.edu/teaching-laboratories/lab-facilities-and-engineering-staff) | The Fusion page links class mill tools, Haas Mini Mill and VF2 resources, parts and setup tutorials. I verified the page. The linked Drive files were inaccessible here. | When a student reopens an older part, how do you establish that the class library still matches the assembly on the mill? |
| **Arc Made Fabrication** · Buena Park · [info@arcmadefab.com](https://www.arcmadefab.com/) | The shop advertises third- and fourth-axis milling and says it uses Fusion for all CAD/CAM. | On the last three-axis job you ran again, what, if anything, had to be checked twice? |
| **Advanced Metal Fabrication** · Camarillo · [tristan@advanced-metal-fabrication.com](https://advanced-metal-fabrication.com/services3.html) | Describes switching Haas VF2 SS mills between production and prototypes and using Fusion to program them. | When the production job comes back after a prototype, which records do you trust and what do you check from scratch? |
| **Redwood Labs** · San Jose · [david@redwoodlabs.tech](https://redwoodlabs.tech/) | [An unusually close part match](https://redwoodlabs.tech/machining/). Aluminum enclosures, a Tormach PCNC 440, Fusion simulation and inspection in one shop. | On a repeat enclosure, how long does it take to verify the cutter used in the deepest recess? |

### Other Southern California teams

| Team | What to learn |
| --- | --- |
| [UCLA Design Media Arts fabrication lab](https://support.dma.ucla.edu/fablab/?page_id=3067) · Los Angeles | Their published Bantam exercise assigns the same cutter to a contour and a pocket. Use the two operations to test whether a reviewer can explain what a changed measurement affects. This is a published teaching example. |
| [Cal Poly Pomona, Computer Integrated Manufacturing Lab](https://www.cpp.edu/engineering/ime/labs.shtml) · 17-1659 | CNC programming, path verification and robotics. Ask where a simulated setup gets rechecked during transfer to physical equipment. Confirm which CAM system they use. |
| [San Diego State, Manufacturing Intelligence Lab](https://mil.sdsu.edu/index.php?mid=home) · [Lab director](https://mechanical.sdsu.edu/people/sungbum-kang) | Researchers work on sensing, machine vision and metrology. Ask what independent observation would settle an ambiguous tool identity. Fusion use unconfirmed. |
| [Harvey Mudd, Laspa Machine Shop](https://www.hmc.edu/engineering/current-student-information/engineering-machine-shop/) · Claremont · [Shop management](https://sites.google.com/g.hmc.edu/hmc-machine-shop/home) | Peer supervisors help users of shared CNC equipment. Ask what information tends to be missing at handoff. Fusion use unconfirmed. |
| [Apex Technologies](https://apextechcnc.com/) · San Diego · chrish@apextechcnc.com | Programs from customer STEP files in Fusion. Ask what has to be clarified between a design and the first machining setup. |
| [RJ Enterprises](https://www.rjenterprise.net/about) · Gardena · info@rjenterprise.net | In-house programming, setup and inspection with Fusion and Surfcam. Ask whether repeat milling work uses Fusion and how setup changes reach inspection. |

### Other Bay Area teams

| Team | What to learn |
| --- | --- |
| [Eagle Eye Machine](https://eagleeyemachine.com/) · San Jose · info@eagleeyemachine.com | Fusion and Mastercam with three- and five-axis work. Which checks happen outside CAM? |
| [Gentec Manufacturing](https://www.gentecmfg.com/manufacturing-engineering/) · San Jose · [Contact](https://www.gentecmfg.com/contact-us/) | Multiple CAD/CAM packages. What survives when the job moves between systems? |
| [WessDel](https://wessdel.com/documents/WessDel%20Equipment%20List.pdf#page=2) · San Jose · [General inquiries](https://wessdel.com/contact-us/) | Multiple Fusion seats. Who maintains tooling records across programmers? |
| [UC Berkeley Physics R&D Machine Shop](https://physics.berkeley.edu/rd-machine-shop) · Berkeley · shop contact on page | Fusion and several other programs. Ask which missing details make them return a researcher's model. Keep separate from commercial scoring. |

## The 15-minute conversation

**Unsent shop invitation** · Subject “How do you check a repeat job in Fusion?”

> Hi, I’m researching how shops bring a milling job back after the setup has changed. Would the person who programs or sets up your three-axis mill have 15 minutes to walk me through the last time that happened? A verbal example is enough. I can bring a public model. I don’t need customer files, machine access or an installation.

**Unsent lab invitation** · Subject “Can we check a public milling example with a shop instructor?”

> Hi, I’m comparing two public STEP models with a tool list. One published exercise describes four holes where the solid appears to have rounded corners. Could a shop instructor spend 15 minutes showing how you’d verify that and which details you’d still need from the actual setup? I can share the sections on screen. There’s no need to run a machine or share student work.

1. **First five minutes.** Ask what went wrong or took longest on the last repeat job. Let them describe the cause before suggesting one. Record who caught it, what changed, minutes spent and how often it happened in the last 90 days. Record “nothing went wrong” too.
2. **Next five.** Ask how they distinguish a library entry from the installed cutter. Show the [T5 example](field-evidence.md#why-a-tool-number-can-mislead). Ask which evidence they would trust. If the real cause was workholding, coordinates, material or a program revision, keep it separate.
3. **Last five.** Ask them to solve it with their current setup sheet. What would the report have to save? Who could approve a small paid evaluation? A compliment or a willingness to try a free demo counts as no purchase commitment.

## What earns another month

Use the field study workbook if available, or a private local record with one row per shop and a separate row per job. Follow the [current scoring rules](requirements.md#business-decision). Count commercial interviews and completed jobs only. Its thresholds are proposed investment criteria. Students, demonstrations and simulated events contribute zero sales evidence.

- **Week one.** Interview five users who actually program or set up three-axis Fusion jobs across at least three independent shops. One coded row per shop. Mark a problem only for a specific recent mismatch or a recurring manual check of this handoff. If fewer than two shops have one, stop.
- **Week two.** With permission, replay ten distinct historical jobs offline across participating shops. Include a known change and an unchanged control. First have a machinist record the affected operations and evidence without seeing QCAM. Use an assembly ID, a job revision, units, reference surface, date and measurement source. Missing or inconsistent evidence stays unknown.
- **Time three reviews.** Rotate their order. Compare the usual process, a low-cost alternative such as Master Tool Manager plus a labeled setup sheet, and a manually prepared QCAM report. Include preparation, lookup, measurement entry and follow-up for each method. Record seconds. Treat a wrong or incomplete baseline as unresolved until it is corrected and retimed.
- **Stop on errors.** Any missed known operation or false flag needs investigation. Use **Clear** for any missed change, including partial misses. Use **Extra flag** for an unnecessary warning on an otherwise correct job. Use **Flag** only when the list exactly matches the known changes. Log details in the notes. A machinist must compare the lists.
- **Continue to a limited paid trial** only with at least 8 usable comparisons out of 10, both types of setup represented, zero known errors, at least 30% median time saved versus the faster baseline per job, and two independent shops explicitly accepting a price and scope. Ask who approves it and record the agreed scope privately. These thresholds cannot establish safety or market size.

If a single labeled dimension on an existing setup sheet performs as well, publish that improvement and stop building a separate product. If the repeated issue is different, investigate the demonstrated cause. No test in this study authorizes cutting, drives equipment or supplies training examples from customer jobs.
