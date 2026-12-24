# Open engineering files in QCAM

Choose **Open…** on [Home](start.md) or the folder button above the part. Open [assembly-review.json](../examples/assembly-review.json) first. This invented export lists three tool rows with identical Ø6 cutters and 18 mm projections. Their modeled holders are 16, 18 and 24 mm wide. Setup 1 uses all three across different operations. Operation 30 has an invalid path. None of these records identifies a tool on a physical machine.

Choose **Back to part** or press **Esc** to restore the current inspection. A reference opened without a part returns to Home. From a library preview, **Compare tools** explicitly uses the reviewed rows on the selected feature. In the motion viewer **Compare on path** tries them against the existing job. Check the job and source before comparing. Opening a reference never registers its coordinates to the part or associates it with the active job.

## What opens

| File | What QCAM reads | What stays unknown |
| --- | --- | --- |
| STEP / STP | [Single solid](step-inspection.md) with selectable faces, supported feature checks and limited slot plans | Machining operations, assembly placement and physical setup |
| Fusion JSON / TOOLS | Tool rows, dimensions and available holder segment summaries. The [Fusion script](../fusion/QCAMExport) adds setup and operation IDs. | Actual installed tool, revision identity and path geometry |
| F3D / F3Z | File type counts for readable ZIP containers, with instructions for opening the project in Fusion | Native features, linked designs and CAM records inside the archive |
| STL | Orbit and zoom a binary or single-solid ASCII triangle mesh. Try [OpenPocket](../examples/openpocket/openpocket-shell.stl). | Source units, exact surfaces, closed volume and manufacturing features |
| DXF | XY projection of model-space LINE, ARC and CIRCLE entities in textual DXF. Try [the sample plate](../examples/camera-nest-mm.dxf). | Other entities, blocks, annotations, 3D geometry and depth. Units are reported only for supported explicit INSUNITS values. |
| NC / GCODE | Plain UTF-8 text with review line numbers | Controller dialect, offsets, executed positions and collisions. Nothing is sent to a machine. |
| PDF | Extracted text grouped by page, including setup sheets | Scans, drawings, table layout and authoritative measurements. Verify the original. |
| QIMPACT | [Saved assembly review](alpha.md#repeat-job) shown as historical text | Any change since it was saved |
| QSWEEP | [Straight-motion simulation](motion.md) with explicit stock, fixtures and a matching STEP file | Machine behavior and production approval |

Use the **folder** button to inspect a plain JSON library. Dragging plain JSON onto a selected feature or motion still runs the quick comparison. Dropping a version 2 operation snapshot opens its reference view. The workshop importer remains JSON only. Use the main file picker for compressed libraries.

## Local setup

On a fresh installation, use a supported CPython 3.9–3.12 and run the following from the extracted folder. Initial setup downloads binary packages. The worker runs offline afterwards.

```sh
python3 scripts/setup_geometry.py --pdf
```

On Windows use `py -3.11 scripts/setup_geometry.py --pdf`. Omit `--pdf` if PDF text is unnecessary. The [setup script](../scripts/setup_geometry.py) reuses the geometry environment and adds [pypdf](https://pypi.org/project/pypdf/6.21.4/) for text extraction. The offline examples and direct JSON feature checks still run without Python.

Run the same command with `--check` to verify imports without a download. If the download failed, repeat the installation command without `--check`. Allow room for the wheel and its expanded contents. The arm64 test environment used about 650 MiB on disk. Home checks for installed files. The command checks whether the library actually loads.

## From Fusion to QCAM

1. For a standalone library, use [Fusion's library export](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-REF-LIBRARY-EXP-IMP.htm). Choose JSON or zipped TOOLS. A library by itself does not list the operations in a job.
2. For a [Fusion project or linked archive](https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/The-differences-between-an-f3z-and-f3d-file-in-Fusion.html), open the intended revision in Fusion using the shop’s approved workflow. QCAM never uploads or extracts that archive. Export an individual solid as STEP for the 3D inspector.
3. With the machining document active, add [QCAMExport](../fusion/QCAMExport) via [Fusion Scripts and Add-Ins](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/WritingDebugging_UM.htm) and run it. Save a **new** local JSON file. Choose the **folder** button in QCAM and select that JSON. Compare the setup and operation list with Fusion.
4. The script enumerates each document tool with [Tool.toJson](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_Tool_toJson.htm), queries [operationsByTool](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_DocumentToolLibrary_operationsByTool.htm), then walks [allOperations](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/cam_CAM_allOperations.htm). A missing or ambiguous link stays unresolved. Row numbers begin at 1. IDs are document-local. A present path means Fusion reported a generated valid path at export time. No path coordinates, approval or live synchronization are implied.

The script is tested against a mock host only. Confirm its behavior on a real saved Fusion file before relying on its output. Version 2 exports selected numeric fields, holder segment dimensions, tool numbers, setup and operation IDs, row links and path states. It omits project names, paths, vendor metadata and recipes. Keep exports private. Older minimal copies still open without operation links.

## Boundaries and recovery

- Holder summaries use the holder's own unit field, maximum segment diameter and summed segment heights. The sum differs conceptually from [gauge length](https://help.autodesk.com/cloudhelp/ENU/Fusion-CAM/files/MFG-TL-MILL-HOLDER-GAUGE-LINE.htm). A supplied holder must be one supported cylinder matching the simulated dimensions to participate in a sweep. Multi-segment, tapered, malformed and inconsistent holders require review. Without any holder field the job still supplies an assumed cylinder. Workshop fixture measurements remain separate.
- Rejected inspector imports retain the previous rows for reference and block new slot generation until the library is selected again. Choose **Compare tools → Reset** to explicitly restore the built-in tools. A reference preview alone never activates its rows.
- Inputs are limited to 16 MiB each, 32 MiB of worker output and 90 seconds. TOOLS requires one identifiable JSON member up to 16 MiB uncompressed. Archive previews accept up to 4,096 files. No archive member is written to disk. The library reader handles up to 5,000 rows and 10,000 operation records. Text previews stop at 160,000 characters, 5,000 program lines or the first 20 PDF pages. STL is limited to 80,000 triangles. DXF arc display uses chords of at most four degrees and a 100,000 line-segment limit.
- The worker runs separately as the current user. Temporary result files may contain job information and are removed on normal completion or cancellation. A crash can leave temporary data. Use trusted inputs. The worker is not a security sandbox.
- The packaged tests use the public mesh, the supplied drawing, synthetic programs, test PDFs and mock archive containers. Compatibility with arbitrary vendor files, live Fusion, scanned setup sheets and Windows is unverified.
