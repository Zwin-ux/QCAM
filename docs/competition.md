# Can QCAM compete?

**Decision memo · 22 December 2026 · Desktop CNC milling**

See the [0.10 product review](product-review.md) and [pilot criteria](requirements.md#business-decision) for the current decision. The comparisons below include an earlier 0.6 snapshot.

**Pause the broad product. Run a small customer test.** Fusion already suggests cutters from the user's library. Others sell automated programming, part analysis, inventory tracking and setup checks. A credible reason to try QCAM would be a faster answer to one question on a real job.

> We replaced this cutter. Which operations in the current Fusion file need a second look, and why?

The first potential buyer is the person responsible for programming and setup at a small shop that uses Fusion for three-axis milling. Look for repeat jobs, tools that get rebuilt or shared, and a handoff between two people. A designer who sends everything to a supplier may never have the needed measurements.

## What buyers can already use

This review covers published capabilities, pricing pages and shop reports. No competing products were benchmarked hands-on. All prices below are USD as displayed when checked. An advertised feature says little about how often a shop uses it.

| What the buyer wants | Existing option | Implication for QCAM |
| --- | --- | --- |
| Ask an assistant to program a part | [Autodesk Assistant](https://www.autodesk.com/products/fusion-360/blog/fusion-cam-assistant-milling-toolpaths/) helps create setups, find suitable tools in the library and generate milling paths. [Fusion help](https://help.autodesk.com/cloudhelp/ENU/Fusion-Autodesk-Assistant/files/AA-AGENTIC-PROMPTS.htm) documents agent usage and token limits. | The customer can start in the CAD window they already use. |
| Automate milling with the shop's tools | [CloudNC CAM Assist for Fusion](https://www.cloudnc.com/fusion) uses local or cloud libraries, checks some geometry issues and generates strategies. Pricing is quoted. | A broad programming assistant would have to compete on real job results and integration. |
| Check machinability and pick tools | [Toolpath](https://toolpath.com/pricing/team) offers free analysis and vendor recommendations for up to 10 parts per month. Own-tool analysis starts at $40 per seat per month billed annually. Fusion CAM export starts at $125 on the same basis. | Matching geometry to an inventory already has a commercial price anchor. |
| Compare tooling in existing files | [Focus CAM](https://marketplace.autodesk.com/apps/d1250fe3-f9df-4444-b0a5-34e4cef98dc4) compares two CAM documents, including older versions, for free. [Advanced Tool Library](https://marketplace.autodesk.com/apps/b8f7ab48-f2e1-4e96-ba8d-cf74de6c7b0c) checks the active setup against a library and lists at $10. | A report of changed tool parameters alone is a weak paid product. |
| Find a holder issue | [Fusion's shaft and holder controls](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/GUIDD505C759-C325-4C99-BBDD-35FE39B3761F.htm) can check collisions and, for supported strategies, calculate a longer modeled tool extension. | Check whether the physical assembly agrees with the values the simulation used. |
| Automatically check a Fusion setup against a shop profile | [Adom Bridge's technical documentation](https://wiki.adom.inc/adom/fusion-bridge/files/docs/MECHANICAL.md) describes checking tool projection, holder changes, machine limits and simulation results. | A close technical competitor. Its documentation alone cannot establish installed base, reliability or commercial availability. |
| Track physical tooling | [Tooling Metrics](https://support.toolingmetrics.com/en/start-here/tool-lifecycle/) connects tool assemblies, physical tool IDs and machine slots. It has a [Fusion connector](https://marketplace.autodesk.com/apps/28a3d965-d981-4560-90e4-1e2f6744a224) and [lists $49 per active user per month](https://toolingmetrics.com/eng/pricing) for its small-shop plan. | Avoid asking teams to maintain a second inventory. |
| Compare the CNC setup with simulation | [Vericut and Scytec](https://scytec.com/cgtech-vericut-integration/) can compare programs, tools and offsets against a connected machine. [Caron ToolConnect](https://www.caroneng.com/products/toolconnect/) moves measured tool data from a presetter to the control using tool identification. | Some shops already have stronger data and automation than a file can supply. Avoid starting there. |
| Get a general engineering assistant | [MecAgent](https://mecagent.com/) automates CAD work. [CoLab AutoReview](https://www.colabsoftware.com/product/autoreview) flags issues including machining access. Autodesk also offers [AI connections to Fusion](https://www.autodesk.com/products/fusion-360/blog/autodesk-fusion-mcp-explained-connect-ai-workflows/), including cloud manufacturing tasks in public beta. | Adding chat or connecting a model to CAD is easy to imitate. |

Autodesk has also [announced CAM programming that learns from user changes](https://www.autodesk.com/products/fusion-360/blog/ai-powered-workflows-coming-to-autodesk-fusion/). Treat that as a product direction. The case against competing on generic tool suggestions already stands on documented capabilities.

## What actual shops say

- [Focus Mfg.](https://focusmfginc.com/2023/05/09/forging-ahead/) describes building its own Fusion check after spending time auditing tool lists. Its examples include inconsistent holders. A shop with enough motivation may solve this internally.
- [Wolfram Manufacturing](https://wolframmfg.com/toolconnect-saves-4000/) reports six scrapped parts and about four hours of diagnosis after a measurement was taken from the wrong surface. Its account promotes a product it integrates. This is one failure, with no evidence here of how often it happens.
- [Tormach users](https://forums.tormach.com/t/fusion-tool-setup-770mx-mill/2045) describe approximating holder geometry, checking exact dimensions only when warranted, and concerns about reusing a tool number after a physical change. A workflow that demands detailed data on every tool could cost these users more time than it saves.

A local example of the kind of team to interview is [Swope Design Solutions](https://www.swopedesignsolutions.com/product-fabrication-and-prototyping/), which describes running engineering and prototyping equipment together in San Francisco. Its page does not establish that the team uses Fusion, has this problem or wants QCAM.

## One job to test

Start from an existing Fusion operation. Show the tool and holder that operation expects. Ask for one physical measurement only when the shop can identify the assembly, its measurement reference and the relevant job revision. Highlight the operations using that assembly and show what evidence changed. Affected operations require a machinist's review in CAM. An unknown tool identity or inconsistent measurement reference should stay unresolved.

**Example using invented numbers.** An operation assumes 18 mm from tool tip to holder nose. A replacement measures 11 mm from the same reference. The feature floor sits 11.7 mm below the highest part surface. QCAM can show the 7 mm change and the 0.7 mm shortfall against its conservative screen. That shortfall alone cannot establish a collision. A measurement from a different reference cannot support this comparison.

**At the time of the 0.6 study.** [QCAM 0.6](step-inspection.md) screens selected STEP features against Fusion JSON rows. In the public shell test, the eight supported Omio rows all lacked tip data. A second public library had zero supported rows. Those results identify an input problem in this prototype. They do not quantify market demand. QCAM cannot yet trace a measured assembly through a live Fusion operation list.

**What looks feasible.** Autodesk's [operation API](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_Operation.htm) exposes a document-scoped operation ID and the assigned tool. Its [CAM library guide](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/CAMLibraries_UM.htm) explains how copies work. Autodesk also documents [operationsByTool](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_DocumentToolLibrary_operationsByTool.htm) for tools in the document and [allOperations](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_CAM_allOperations.htm) including nested operations. A read-only check is plausible. Linking that copy to a particular tool on the bench remains the hard part. A tool number alone cannot establish that link.

## A two-week decision test

The numbers below are proposed decision thresholds. No shop has agreed to participate or pay.

1. **Find five Fusion programmers or machinists across at least three shops.** Ask them to show the last job they had to stop or recheck after setup changed. Record the actual cause, who found it and time lost. Let them describe it before mentioning tool projection. If fewer than two independent shops can recall a recent relevant incident or recurring manual audit, pause here.
2. **Replay ten completed jobs offline with permission.** Use a local mock report and the existing prototype. Include unchanged jobs and known changes. Ask the machinist to label the affected operations first. Keep any deliberately inserted test errors separate from real incidents. No machine connection or cutting.
3. **Compare with the cheapest credible alternative.** Time the current process, then Fusion with a labeled setup sheet and [Master Tool Manager](https://github.com/FaceMill/Master-Tool-Manager) or the closest low-cost option the shop uses, then the QCAM mockup. Rotate the order across comparable jobs. Count missing inputs, time to gather them, unnecessary warnings, missed known changes and whether users can explain the result.
4. **Continue only with evidence.** Use the [current thresholds](requirements.md#business-decision) for comparable jobs, exact operation lists, review time and explicit paid commitments. These small numbers guide investment and cannot qualify a safety system.
5. **Stop or redirect** if the free check performs equally well, shops cannot provide comparable measurements, or failures mainly come from unrelated causes. Follow the repeated failure the shops actually demonstrate.

Keep the geometry checks local and inspectable. If pilots succeed, test whether a team will pay for shared revision history, links to the relevant operations and a review record. Open source can make inspection easier. The evidence for a business would be repeat use and paid adoption.
